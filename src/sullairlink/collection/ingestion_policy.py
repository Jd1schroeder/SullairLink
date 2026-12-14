"""Configurable rules for pausing ordinary telemetry ingestion."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from sullairlink.storage.database import RegisterObservation


VALID_OPERATORS = {"invalid", "above", "at_or_above", "below", "at_or_below", "equals", "raw_equals"}


@dataclass(frozen=True, slots=True)
class IngestionCondition:
    register_key: str
    operator: str
    value: float | None = None

    def matches(self, observation: RegisterObservation) -> bool:
        """Compare one collected observation with this configured rule."""
        if self.operator == "invalid":
            return observation.status != "ok"
        if self.operator == "raw_equals":
            return bool(observation.raw_words) and observation.raw_words[0] == self.value
        numeric = observation.decoded_numeric
        if numeric is None or not math.isfinite(float(numeric)):
            return False
        actual = float(numeric)
        target = float(self.value or 0.0)
        if self.operator == "above":
            return actual > target
        if self.operator == "at_or_above":
            return actual >= target
        if self.operator == "below":
            return actual < target
        if self.operator == "at_or_below":
            return actual <= target
        return actual == target


@dataclass(frozen=True, slots=True)
class IngestionPausePolicy:
    enabled: bool = True
    conditions: tuple[IngestionCondition, ...] = (
        IngestionCondition("network_pressure", "invalid"),
        IngestionCondition("network_pressure", "above", 175.0),
    )
    combine: str = "any"
    pause_on_controller_unreachable: bool = True
    pause_after_samples: int = 1
    resume_after_samples: int = 2

    @classmethod
    def from_value(cls, value: Any) -> "IngestionPausePolicy":
        """Parse persisted or submitted policy data without trusting its shape."""
        if not isinstance(value, dict):
            return cls()
        raw_conditions = value.get("conditions", [])
        if not isinstance(raw_conditions, list):
            raise ValueError("conditions must be a list")
        if not raw_conditions:
            raise ValueError("at least one register condition is required")
        conditions: list[IngestionCondition] = []
        for item in raw_conditions:
            if not isinstance(item, dict):
                raise ValueError("each condition must be an object")
            key = item.get("register_key")
            operator = item.get("operator")
            if not isinstance(key, str) or not key:
                raise ValueError("condition register_key is required")
            if not isinstance(operator, str) or operator not in VALID_OPERATORS:
                raise ValueError(f"operator must be one of: {', '.join(sorted(VALID_OPERATORS))}")
            raw_value = item.get("value")
            if operator != "invalid":
                if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)) or not math.isfinite(float(raw_value)):
                    raise ValueError("numeric conditions require a finite value")
                raw_value = float(raw_value)
            else:
                raw_value = None
            conditions.append(IngestionCondition(key, operator, raw_value))
        combine = value.get("combine", "any")
        if not isinstance(combine, str) or combine not in {"any", "all"}:
            raise ValueError("combine must be any or all")
        enabled = value.get("enabled", True)
        pause_on_unreachable = value.get("pause_on_controller_unreachable", True)
        if not isinstance(enabled, bool) or not isinstance(pause_on_unreachable, bool):
            raise ValueError("enabled and pause_on_controller_unreachable must be boolean")
        pause_after = value.get("pause_after_samples", 1)
        resume_after = value.get("resume_after_samples", 2)
        for name, count in (("pause_after_samples", pause_after), ("resume_after_samples", resume_after)):
            if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 100:
                raise ValueError(f"{name} must be an integer from 1 to 100")
        return cls(enabled, tuple(conditions), combine, pause_on_unreachable, pause_after, resume_after)

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "conditions": [
                {"register_key": item.register_key, "operator": item.operator, "value": item.value}
                for item in self.conditions
            ],
            "combine": self.combine,
            "pause_on_controller_unreachable": self.pause_on_controller_unreachable,
            "pause_after_samples": self.pause_after_samples,
            "resume_after_samples": self.resume_after_samples,
        }


@dataclass(frozen=True, slots=True)
class IngestionPauseDecision:
    paused: bool
    transition: str | None = None
    reason: str | None = None


class IngestionPauseGuard:
    """Track pause/resume transitions using configured condition samples."""

    def __init__(self, policy: IngestionPausePolicy | None = None) -> None:
        self.policy = policy or IngestionPausePolicy()
        self.paused = False
        self.reason: str | None = None
        self._bad_samples = 0
        self._good_samples = 0

    def update_policy(self, policy: IngestionPausePolicy) -> None:
        self.policy = policy
        self._bad_samples = 0
        self._good_samples = 0

    def evaluate(
        self,
        *,
        connected: bool,
        observations: tuple[RegisterObservation, ...] | list[RegisterObservation],
    ) -> IngestionPauseDecision:
        if not self.policy.enabled:
            self.paused = False
            self.reason = None
            self._bad_samples = 0
            self._good_samples = 0
            return IngestionPauseDecision(False)

        if not connected:
            self._good_samples = 0
            if self.policy.pause_on_controller_unreachable:
                self._bad_samples += 1
                if self._bad_samples >= self.policy.pause_after_samples:
                    return self._set_paused("controller_unreachable")
            return IngestionPauseDecision(self.paused, reason=self.reason)

        observations_by_key = {item.register_key: item for item in observations}
        condition_results = [
            condition.matches(observations_by_key[condition.register_key])
            for condition in self.policy.conditions
            if condition.register_key in observations_by_key
        ]
        # Do not infer recovery (or a normal state) from a poll that omitted
        # every monitored point. Missing data is unknown, not a good sample.
        if not condition_results and self.policy.conditions:
            return IngestionPauseDecision(self.paused, reason=self.reason)
        conditions_complete = len(condition_results) == len(self.policy.conditions)
        if self.paused and not conditions_complete:
            # Partial observations cannot satisfy the clear-sample requirement.
            return IngestionPauseDecision(True, reason=self.reason)
        condition_triggered = bool(condition_results) and (
            any(condition_results) if self.policy.combine == "any"
            else len(condition_results) == len(self.policy.conditions) and all(condition_results)
        )
        if condition_triggered:
            self._good_samples = 0
            self._bad_samples += 1
            if self._bad_samples >= self.policy.pause_after_samples:
                matched = [
                    condition.register_key
                    for condition in self.policy.conditions
                    if condition.register_key in observations_by_key
                    and condition.matches(observations_by_key[condition.register_key])
                ]
                return self._set_paused("condition:" + ",".join(dict.fromkeys(matched)))
            return IngestionPauseDecision(self.paused, reason=self.reason)

        self._bad_samples = 0
        if not self.paused:
            return IngestionPauseDecision(False)
        self._good_samples += 1
        if self._good_samples >= self.policy.resume_after_samples:
            self.paused = False
            self.reason = None
            self._good_samples = 0
            return IngestionPauseDecision(False, transition="resumed")
        return IngestionPauseDecision(True, reason=self.reason)

    def _set_paused(self, reason: str) -> IngestionPauseDecision:
        self._bad_samples = 0
        self._good_samples = 0
        if self.paused:
            return IngestionPauseDecision(True, reason=self.reason)
        self.paused = True
        self.reason = reason
        return IngestionPauseDecision(True, transition="paused", reason=reason)


__all__ = [
    "IngestionCondition", "IngestionPauseDecision", "IngestionPauseGuard",
    "IngestionPausePolicy", "VALID_OPERATORS",
]
