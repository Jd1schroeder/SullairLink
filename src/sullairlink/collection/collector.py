"""Background, read-only Modbus collector for SullairLink."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import threading
import time
import math
from typing import Any, Callable, Literal

from pymodbus.client import ModbusTcpClient

from sullairlink.registers.catalog import RegisterDefinition, get_register
from sullairlink.collection.ingestion_policy import IngestionPauseGuard, IngestionPausePolicy
from sullairlink.storage.database import RegisterObservation, SullairDatabase, utc_now


# Shared with live register previews so only one Modbus transaction at a time
# reaches the controller from this process.
modbus_lock = threading.Lock()


Field = tuple[str, str]
DefinitionField = tuple[str, str, RegisterDefinition]
RegisterBatch = tuple[int, int, int, list[DefinitionField]]


@dataclass(frozen=True, slots=True)
class PilotTelemetryPoint:
    """One selected register and its dashboard presentation metadata."""

    dashboard_key: str
    register_key: str
    poll_group: Literal["process_status", "counter"]
    display_group: Literal["context", "metric", "counter"]
    display_label: str


# The single runtime selection for the one-compressor pilot. Polling, catalog
# annotations, and overview cards are all derived from this declaration.
PILOT_TELEMETRY: tuple[PilotTelemetryPoint, ...] = (
    PilotTelemetryPoint("fault", "fault", "process_status", "context", "Active fault"),
    PilotTelemetryPoint("mode", "mode", "process_status", "context", "Operating mode"),
    PilotTelemetryPoint("state", "state", "process_status", "context", "Operating state"),
    PilotTelemetryPoint("sump", "sump_pressure", "process_status", "metric", "Sump pressure"),
    PilotTelemetryPoint("discharge", "package_discharge_pressure", "process_status", "metric", "Package discharge pressure"),
    PilotTelemetryPoint("oil", "oil_pressure", "process_status", "metric", "Oil pressure"),
    PilotTelemetryPoint("network", "network_pressure", "process_status", "metric", "Network pressure"),
    PilotTelemetryPoint("temperature", "discharge_temperature", "process_status", "metric", "Discharge temperature"),
    PilotTelemetryPoint("power", "package_power", "process_status", "metric", "Package power"),
    PilotTelemetryPoint("current", "package_current", "process_status", "metric", "Package current"),
    PilotTelemetryPoint("delivery", "delivery_percentage", "process_status", "metric", "Delivery percentage"),
    PilotTelemetryPoint("airflow", "air_delivery", "process_status", "metric", "Air delivery"),
    PilotTelemetryPoint("machine_hours", "machine_powered_time", "counter", "counter", "Machine powered"),
    PilotTelemetryPoint("enabled_hours", "compressor_enabled_time", "counter", "counter", "Compressor enabled"),
    PilotTelemetryPoint("run_hours", "motor_running_time", "counter", "counter", "Motor running"),
    PilotTelemetryPoint("loaded_hours", "compressor_loaded_time", "counter", "counter", "Compressor loaded"),
    PilotTelemetryPoint("full_load_hours", "full_load_time", "counter", "counter", "Full load"),
    PilotTelemetryPoint("starts", "motor_starts", "counter", "counter", "Motor starts"),
    PilotTelemetryPoint("cycles", "load_cycles", "counter", "counter", "Load cycles"),
)

LIVE_FIELDS: list[Field] = [
    (point.dashboard_key, point.register_key)
    for point in PILOT_TELEMETRY
    if point.poll_group == "process_status"
]
COUNTER_FIELDS: list[Field] = [
    (point.dashboard_key, point.register_key)
    for point in PILOT_TELEMETRY
    if point.poll_group == "counter"
]
PILOT_FIELDS_BY_REGISTER = {
    register_key: dashboard_key
    for dashboard_key, register_key in LIVE_FIELDS + COUNTER_FIELDS
}
COUNTER_REGISTER_KEYS = {register_key for _, register_key in COUNTER_FIELDS}
COLLECTION_READ_FUNCTIONS = {
    (3, "holding_documented_read_write"),
    (4, "input_read_only"),
}


def is_collection_eligible(definition: RegisterDefinition) -> bool:
    """Whether a catalog definition has a supported, read-only Modbus read."""

    return (definition.function_code, definition.access) in COLLECTION_READ_FUNCTIONS

ACKNOWLEDGED_EXPORT_RETENTION_DAYS = 30
HISTORY_ROLLUP_BUCKETS_PER_CLEANUP = 100
HISTORY_PURGE_ROWS_PER_TABLE = 5000


@dataclass(frozen=True, slots=True)
class CollectorConfig:
    host: str = "169.254.1.3"
    port: int = 502
    device_id: int = 1
    compressor_name: str = "Sullair SN5509V"
    compressor_model: str = "SN5509V 75 AC"
    compressor_serial_number: str = "202202090013"
    fast_interval_seconds: float = 30.0
    counter_interval_seconds: float = 300.0
    timeout_seconds: float = 2.0
    history_interval_seconds: float = 30.0
    history_raw_days: int = 30
    history_retention_days: int = 365


class PollingCollector:
    """Collect live values in the background and persist completed batches."""

    def __init__(
        self,
        database: SullairDatabase,
        *,
        config: CollectorConfig | None = None,
        client_factory: Callable[..., Any] = ModbusTcpClient,
        export_enqueue: Callable[..., Any] | None = None,
    ):
        self.database = database
        self.config = config or CollectorConfig()
        self.client_factory = client_factory
        self.export_enqueue = export_enqueue
        self.compressor_id: int | None = None
        self.catalog_version: str | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._snapshot_lock = threading.RLock()
        self._runtime_settings: dict[str, float | int] = {
            "fast_interval_seconds": float(self.config.fast_interval_seconds),
            "counter_interval_seconds": float(self.config.counter_interval_seconds),
            "timeout_seconds": float(self.config.timeout_seconds),
            "history_interval_seconds": float(self.config.history_interval_seconds),
            "history_raw_days": int(self.config.history_raw_days),
            "history_retention_days": int(self.config.history_retention_days),
        }
        self._last_history_recorded_at: dict[str, float] = {}
        self._last_history_connection_state: dict[str, bool] = {}
        self._last_retention_purge_at = 0.0
        self._last_export_purge_at = 0.0
        self._ingestion_guard = IngestionPauseGuard()
        self._register_settings: dict[str, dict[str, Any]] = {}
        self._register_policy_resets: set[str] = set()
        self._next_register_poll_at: dict[str, float] = {}
        self._last_observation_state: dict[str, tuple[str, Any]] = {}
        self._last_saved_at: dict[str, float] = {}
        self._last_saved_value: dict[str, Any] = {}
        self._schedule_reset_event = threading.Event()
        self._policy_reset_event = threading.Event()
        self._snapshot: dict[str, Any] = {
            "connected": False,
            "time": None,
            "values": {},
            "counters": {},
            "warnings": {},
            "polls": {
                "process_status": {"connected": False, "time": None, "error": None},
                "counters": {"connected": False, "time": None, "error": None},
                "warnings": {"connected": False, "time": None, "error": None},
            },
            "collector": {
                "running": False,
                "recording_enabled": True,
                "errors": {},
                "fast_interval_seconds": self.config.fast_interval_seconds,
                "counter_interval_seconds": self.config.counter_interval_seconds,
                "history_interval_seconds": self.config.history_interval_seconds,
                "history_raw_days": self.config.history_raw_days,
            },
            "ingestion": {"paused": False, "reason": None},
        }

    def prepare_storage(self) -> None:
        self.database.initialize()
        saved_settings = self.database.collection_settings()
        # Load the adjustable pause policy with the other Pi-local collection settings.
        try:
            pause_policy = json.loads(saved_settings.get("ingestion_pause_policy", "{}"))
            self._ingestion_guard.update_policy(IngestionPausePolicy.from_value(pause_policy))
        except (TypeError, ValueError, json.JSONDecodeError):
            self._ingestion_guard.update_policy(IngestionPausePolicy())
        if saved_settings:
            self.set_collection_settings(
                fast_interval_seconds=float(saved_settings.get("fast_interval_seconds", self.config.fast_interval_seconds)),
                counter_interval_seconds=float(saved_settings.get("counter_interval_seconds", self.config.counter_interval_seconds)),
                timeout_seconds=float(saved_settings.get("timeout_seconds", self.config.timeout_seconds)),
                history_interval_seconds=float(saved_settings.get("history_interval_seconds", self.config.history_interval_seconds)),
                history_raw_days=int(saved_settings.get("history_raw_days", self.config.history_raw_days)),
                history_retention_days=int(saved_settings.get("history_retention_days", self.config.history_retention_days)),
            )
        with self._snapshot_lock:
            self._register_settings = self.database.register_collection_settings()
        self.catalog_version = self.database.sync_catalog()
        self.compressor_id = self.database.ensure_compressor(
            name=self.config.compressor_name,
            host=self.config.host,
            port=self.config.port,
            device_id=self.config.device_id,
            model=self.config.compressor_model,
            serial_number=self.config.compressor_serial_number,
        )

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self.prepare_storage()
        self._stop_event.clear()
        with self._snapshot_lock:
            self._snapshot["collector"]["running"] = True
        self._thread = threading.Thread(
            target=self._run,
            name="sullairlink-collector",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        with self._snapshot_lock:
            self._snapshot["collector"]["running"] = False

    def snapshot(self) -> dict[str, Any]:
        with self._snapshot_lock:
            return deepcopy(self._snapshot)

    def set_recording_enabled(self, enabled: bool) -> bool:
        """Enable or disable history writes while keeping live polling active."""

        enabled = bool(enabled)
        with self._snapshot_lock:
            was_enabled = bool(self._snapshot["collector"]["recording_enabled"])
            self._snapshot["collector"]["recording_enabled"] = enabled
        if enabled and not was_enabled:
            self._policy_reset_event.set()
        return enabled

    def collection_settings(self) -> dict[str, float | int | bool]:
        """Return safe runtime collection settings for the local dashboard."""

        with self._snapshot_lock:
            return {
                **self._runtime_settings,
                "recording_enabled": bool(self._snapshot["collector"]["recording_enabled"]),
            }

    def set_collection_settings(self, *, fast_interval_seconds: float | None = None,
                                counter_interval_seconds: float | None = None,
                                timeout_seconds: float | None = None,
                                history_interval_seconds: float | None = None,
                                history_raw_days: int | None = None,
                                history_retention_days: int | None = None) -> dict[str, float | int | bool]:
        """Update bounded runtime settings without changing controller configuration."""

        reschedule = False
        with self._snapshot_lock:
            if fast_interval_seconds is not None:
                value = min(60.0, max(1.0, float(fast_interval_seconds)))
                reschedule = reschedule or value != self._runtime_settings["fast_interval_seconds"]
                self._runtime_settings["fast_interval_seconds"] = value
            if counter_interval_seconds is not None:
                value = min(3600.0, max(10.0, float(counter_interval_seconds)))
                reschedule = reschedule or value != self._runtime_settings["counter_interval_seconds"]
                self._runtime_settings["counter_interval_seconds"] = value
            if timeout_seconds is not None:
                self._runtime_settings["timeout_seconds"] = min(10.0, max(0.5, float(timeout_seconds)))
            if history_interval_seconds is not None:
                self._runtime_settings["history_interval_seconds"] = min(
                    3600.0, max(10.0, float(history_interval_seconds))
                )
            if history_raw_days is not None:
                self._runtime_settings["history_raw_days"] = min(
                    3650, max(1, int(history_raw_days))
                )
            if history_retention_days is not None:
                self._runtime_settings["history_retention_days"] = min(
                    3650, max(1, int(history_retention_days))
                )
            self._snapshot["collector"].update(self._runtime_settings)
        if reschedule:
            self._schedule_reset_event.set()
        return self.collection_settings()

    def register_collection_settings(self) -> dict[str, dict[str, Any]]:
        """Return explicit policies for pilot points and saved catalog overrides."""
        result: dict[str, dict[str, Any]] = {}
        for point in PILOT_TELEMETRY:
            counter = point.register_key in COUNTER_REGISTER_KEYS
            result[point.register_key] = {
                "enabled": True,
                "use_baseline": not counter,
                "poll_interval_seconds": float(self.collection_settings()["counter_interval_seconds"]) if counter else None,
                "save_mode": "timer",
                "save_interval_seconds": None,
                "change_threshold": 0.0,
                "trigger_operator": "above",
                "trigger_value": 0.0,
            }
        with self._snapshot_lock:
            result.update({key: dict(value) for key, value in self._register_settings.items()})
        return result

    def ingestion_pause_policy(self) -> dict[str, Any]:
        """Return the active adjustable ingestion pause policy."""
        return self._ingestion_guard.policy.to_dict()

    def set_ingestion_pause_policy(self, submitted: dict[str, Any]) -> dict[str, Any]:
        """Validate, persist, and apply the configurable pause conditions."""
        policy = IngestionPausePolicy.from_value(submitted)
        for condition in policy.conditions:
            definition = get_register(condition.register_key)
            if (
                not is_collection_eligible(definition)
                or definition.function_code != 4
                or definition.category not in {"analog_input", "machine_status"}
            ):
                raise ValueError(
                    "Pause conditions require a readable analog or machine-status register"
                )
        self.database.save_collection_settings({
            "ingestion_pause_policy": json.dumps(policy.to_dict(), separators=(",", ":")),
        })
        self._ingestion_guard.update_policy(policy)
        with self._snapshot_lock:
            self._snapshot["ingestion"] = {
                "paused": self._ingestion_guard.paused,
                "reason": self._ingestion_guard.reason,
            }
        self._schedule_reset_event.set()
        return policy.to_dict()

    def set_register_collection_settings(
        self, register_key: str, submitted: dict[str, Any]
    ) -> dict[str, Any]:
        """Validate and persist a read-only input-register collection policy."""
        definition = get_register(register_key)
        if not is_collection_eligible(definition):
            raise ValueError("Only catalog registers with a supported read function can be scheduled")
        enabled = submitted.get("enabled", False)
        use_baseline = submitted.get("use_baseline", True)
        if not isinstance(enabled, bool) or not isinstance(use_baseline, bool):
            raise ValueError("enabled and use_baseline must be boolean")
        poll_interval = submitted.get("poll_interval_seconds")
        if use_baseline:
            poll_interval = None
        else:
            if poll_interval is None:
                poll_interval = float(self.collection_settings()[
                    "fast_interval_seconds"
                ])
            if isinstance(poll_interval, bool) or not isinstance(poll_interval, (int, float)):
                raise ValueError("poll_interval_seconds must be numeric when baseline is disabled")
            poll_interval = int(min(3600, max(1, poll_interval)))
        save_mode = submitted.get("save_mode", "timer")
        if save_mode not in {"timer", "change", "trigger"}:
            raise ValueError("save_mode must be timer, change, or trigger")
        save_interval = submitted.get("save_interval_seconds")
        if save_interval is not None:
            if isinstance(save_interval, bool) or not isinstance(save_interval, (int, float)):
                raise ValueError("save_interval_seconds must be numeric")
            save_interval = int(min(86400, max(1, save_interval)))
        threshold = submitted.get("change_threshold", 0.0)
        trigger_value = submitted.get("trigger_value", 0.0)
        for name, value in (("change_threshold", threshold), ("trigger_value", trigger_value)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                raise ValueError(f"{name} must be a finite number")
        if float(threshold) < 0:
            raise ValueError("change_threshold cannot be negative")
        trigger_operator = submitted.get("trigger_operator", "above")
        if trigger_operator not in {"above", "below", "equals"}:
            raise ValueError("trigger_operator must be above, below, or equals")
        if save_mode == "trigger":
            if definition.decoder in {"ascii_text", "sullair_part_number"}:
                raise ValueError("Trigger rules are not supported for text registers")
            if definition.decoder not in {None, "u32_hi_lo"} and trigger_operator != "equals":
                raise ValueError("Decoded state and bit registers support equals triggers only")
        policy = {
            "enabled": enabled,
            "use_baseline": use_baseline,
            "poll_interval_seconds": poll_interval,
            "save_mode": save_mode,
            "save_interval_seconds": save_interval,
            "change_threshold": float(threshold),
            "trigger_operator": trigger_operator,
            "trigger_value": float(trigger_value),
        }
        self.database.save_register_collection_settings(register_key, policy)
        with self._snapshot_lock:
            self._register_settings[register_key] = policy
            self._register_policy_resets.add(register_key)
        self._schedule_reset_event.set()
        return policy

    def effective_poll_interval(self, register_key: str) -> float:
        """Return the active interval for a scheduled register."""
        policy = self.register_collection_settings().get(register_key)
        if policy is None or not policy.get("enabled", False):
            return float(self.collection_settings()["fast_interval_seconds"])
        if not policy.get("use_baseline", True) and policy.get("poll_interval_seconds") is not None:
            return float(policy["poll_interval_seconds"])
        return float(self.collection_settings()["fast_interval_seconds"])

    def _run(self) -> None:
        while not self._stop_event.is_set():
            if self._schedule_reset_event.is_set():
                self._next_register_poll_at.clear()
                self._schedule_reset_event.clear()
            if self._policy_reset_event.is_set():
                self._last_observation_state.clear()
                self._last_saved_at.clear()
                self._last_saved_value.clear()
                self._policy_reset_event.clear()
            with self._snapshot_lock:
                reset_registers = tuple(self._register_policy_resets)
                self._register_policy_resets.clear()
            for register_key in reset_registers:
                self._last_observation_state.pop(register_key, None)
                self._last_saved_at.pop(register_key, None)
                self._last_saved_value.pop(register_key, None)
            now = time.monotonic()
            settings = self.collection_settings()
            configured = self.register_collection_settings()
            # Pause-condition registers remain scheduled so the guard can detect recovery.
            active_conditions = (
                self._ingestion_guard.policy.conditions
                if self._ingestion_guard.policy.enabled else ()
            )
            for condition in active_conditions:
                poll_policy = configured.setdefault(condition.register_key, {
                    "enabled": True,
                    "use_baseline": True,
                    "poll_interval_seconds": None,
                    "save_mode": "timer",
                    "save_interval_seconds": None,
                    "change_threshold": 0.0,
                    "trigger_operator": "above",
                    "trigger_value": 0.0,
                })
                poll_policy["enabled"] = True
                # Sample all condition inputs together at the same baseline cadence.
                poll_policy["use_baseline"] = True
                poll_policy["poll_interval_seconds"] = None
            due_by_group: dict[str, list[Field]] = {"fast": [], "counters": []}
            next_due = now + 60.0
            pause_monitor_keys = {
                condition.register_key for condition in self._ingestion_guard.policy.conditions
            }
            for register_key, policy in configured.items():
                if not policy["enabled"]:
                    continue
                if self._ingestion_guard.paused and register_key not in pause_monitor_keys:
                    continue
                try:
                    definition = get_register(register_key)
                except KeyError:
                    continue
                if not is_collection_eligible(definition):
                    continue
                group = "counters" if register_key in COUNTER_REGISTER_KEYS else "fast"
                baseline_key = "fast_interval_seconds"
                interval = (
                    float(policy["poll_interval_seconds"])
                    if not policy["use_baseline"] and policy["poll_interval_seconds"] is not None
                    else float(settings[baseline_key])
                )
                due_at = self._next_register_poll_at.get(register_key, 0.0)
                if now >= due_at:
                    dashboard_key = PILOT_FIELDS_BY_REGISTER.get(register_key, register_key)
                    due_by_group[group].append((dashboard_key, register_key))
                else:
                    next_due = min(next_due, due_at)
            for group, fields in due_by_group.items():
                if fields:
                    if group == "fast":
                        collect = lambda fields=fields: self._collect_fast(fields)
                    else:
                        collect = lambda fields=fields: self._collect_counters(fields)
                    self._collect_safely(group, collect)
                    finished = time.monotonic()
                    for _, register_key in fields:
                        policy = configured[register_key]
                        baseline_key = "fast_interval_seconds"
                        interval = (
                            float(policy["poll_interval_seconds"])
                            if not policy["use_baseline"] and policy["poll_interval_seconds"] is not None
                            else float(settings[baseline_key])
                        )
                        self._next_register_poll_at[register_key] = finished + interval
            next_due = min(next_due, min(self._next_register_poll_at.values(), default=now + 1.0))
            wait_seconds = max(0.05, min(1.0, next_due - time.monotonic()))
            self._stop_event.wait(wait_seconds)

    def _collect_safely(self, poll_group: str, collect: Callable[[], None]) -> None:
        """Keep one failed cycle from terminating the background collector."""

        try:
            collect()
        except Exception as exc:
            with self._snapshot_lock:
                errors = self._snapshot["collector"].setdefault("errors", {})
                errors[poll_group] = f"{type(exc).__name__}: {exc}"
                self._snapshot["collector"]["error_at"] = utc_now()
        else:
            with self._snapshot_lock:
                errors = self._snapshot["collector"].setdefault("errors", {})
                errors.pop(poll_group, None)

    def _client(self):
        # Create a fresh session for each poll. Some Sullair controllers or
        # inline Ethernet adapters do not reliably support a long-lived or
        # reused Modbus TCP session. This also matches the original working
        # laptop behavior and guarantees that every poll releases its socket.
        return self.client_factory(
            host=self.config.host,
            port=self.config.port,
            timeout=float(self.collection_settings()["timeout_seconds"]),
            retries=0,
        )

    def _collect_fast(self, fields: list[Field] | None = None) -> None:
        fields = LIVE_FIELDS if fields is None else fields
        results: dict[str, dict[str, Any]] = {}
        observations: list[RegisterObservation] = []
        connected = False
        poll_error: str | None = None
        warning_error: str | None = None
        warnings: dict[str, dict[str, Any]] | None = None
        started = utc_now()
        with modbus_lock:
            client = None
            try:
                client = self._client()
                if not client.connect():
                    poll_error = "TCP connection failed"
                    warning_error = poll_error
                else:
                    connected = True
                    results, observations = self._read_fields_batched(
                        client, fields, counter=False
                    )
                    try:
                        # Warning bits are live status, not numeric history or
                        # delivery telemetry. One contiguous read serves A-H.
                        warnings = self._read_warning_fields(client)
                    except Exception as exc:
                        warning_error = f"{type(exc).__name__}: {exc}"
            except Exception as exc:
                poll_error = f"{type(exc).__name__}: {exc}"
                warning_error = warning_error or poll_error
            finally:
                if client is not None:
                    client.close()
        self._record_and_update(
            poll_group="fast",
            started=started,
            connected=connected,
            poll_error=poll_error,
            observations=observations,
            values=results,
            warnings=warnings,
            warning_error=warning_error,
        )

    def _read_warning_fields(self, client: Any) -> dict[str, dict[str, Any]]:
        """Read the eight contiguous warning words without recording history."""

        definitions = [get_register(f"warning_group_{index}") for index in range(1, 9)]
        first_address = definitions[0].wire_address
        response = client.read_input_registers(
            address=first_address,
            count=len(definitions),
            device_id=self.config.device_id,
        )
        raw_words = list(response.registers) if not response.isError() else []
        if response.isError() or len(raw_words) != len(definitions):
            raise ValueError("warning block read returned an error or short response")
        return {
            definition.key: {
                "register": definition.address,
                "raw": raw,
                "decoded": definition.decode([raw]),
            }
            for definition, raw in zip(definitions, raw_words)
        }

    def _collect_counters(self, fields: list[Field] | None = None) -> None:
        fields = COUNTER_FIELDS if fields is None else fields
        results: dict[str, dict[str, Any]] = {}
        observations: list[RegisterObservation] = []
        connected = False
        poll_error: str | None = None
        started = utc_now()
        with modbus_lock:
            client = None
            try:
                client = self._client()
                if not client.connect():
                    poll_error = "TCP connection failed"
                else:
                    connected = True
                    results, observations = self._read_fields_batched(
                        client, fields, counter=True
                    )
            except Exception as exc:
                poll_error = f"{type(exc).__name__}: {exc}"
            finally:
                if client is not None:
                    client.close()

        run = results.get("run_hours", {}).get("raw")
        loaded = results.get("loaded_hours", {}).get("raw")
        if run and run > 0 and loaded is not None:
            results["loaded_ratio"] = {
                "value": round(loaded / run * 100, 1),
                "unit": "%",
                "note": "Historical loaded / running minutes",
            }
            if loaded <= run:
                unloaded = run - loaded
                results["unloaded_hours"] = {
                    "value": f"{unloaded // 60:,}:{unloaded % 60:02d}",
                    "unit": "",
                    "note": "Derived hours:minutes",
                }
        self._record_and_update(
            poll_group="counters",
            started=started,
            connected=connected,
            poll_error=poll_error,
            observations=observations,
            counters=results,
        )

    def _read_fields_batched(
        self,
        client: Any,
        fields: list[Field],
        *,
        counter: bool,
    ) -> tuple[dict[str, dict[str, Any]], list[RegisterObservation]]:
        """Read compatible input/holding-register fields in bounded batches.

        The controller is treated conservatively: a failed or short batch falls
        back to the existing one-register reads. This keeps the application
        read-only and compatible with controllers that reject sparse ranges.
        """

        definitions: list[DefinitionField] = [
            (dashboard_key, register_key, get_register(register_key))
            for dashboard_key, register_key in fields
        ]
        definitions.sort(key=lambda item: (item[2].function_code or 0, item[2].wire_address))
        batches: list[RegisterBatch] = []
        current: list[DefinitionField] = []
        function_code: int | None = None
        start: int | None = None
        end: int | None = None
        for item in definitions:
            definition = item[2]
            item_function_code = definition.function_code
            item_start = definition.wire_address
            item_end = item_start + definition.width - 1
            should_split = False
            if current:
                assert start is not None
                should_split = (
                    item_end - start + 1 > 120
                    or item_function_code != function_code
                )
            if should_split:
                assert start is not None and end is not None
                assert function_code is not None
                batches.append((function_code, start, end, current))
                current = []
                function_code = None
                start = end = None
            if not current:
                function_code = item_function_code
                start = item_start
            current.append(item)
            end = item_end if end is None else max(end, item_end)
        if current:
            assert start is not None and end is not None
            assert function_code is not None
            batches.append((function_code, start, end, current))

        results: dict[str, dict[str, Any]] = {}
        observations: list[RegisterObservation] = []
        for batch_function_code, batch_start, batch_end, batch in batches:
            count = batch_end - batch_start + 1
            started = time.perf_counter()
            try:
                read_registers = (
                    client.read_holding_registers
                    if batch_function_code == 3
                    else client.read_input_registers
                )
                response = read_registers(address=batch_start, count=count, device_id=self.config.device_id)
                raw_words = list(response.registers) if not response.isError() else []
                if response.isError() or len(raw_words) < count:
                    raise ValueError("batch read returned an error or short response")
                response_ms = int((time.perf_counter() - started) * 1000)
                for dashboard_key, register_key, definition in batch:
                    offset = definition.wire_address - batch_start
                    words = raw_words[offset:offset + definition.width]
                    if counter:
                        result, observation = self._decode_counter(
                            definition, words, response_ms
                        )
                    else:
                        result, observation = self._decode_live(
                            definition, words, response_ms
                        )
                    results[dashboard_key] = result
                    observations.append(observation)
            except Exception:
                for dashboard_key, register_key, _definition in batch:
                    if counter:
                        result, observation = self._read_counter(client, register_key)
                    else:
                        result, observation = self._read_one(client, register_key)
                    results[dashboard_key] = result
                    observations.append(observation)
        return results, observations

    def _read_one(
        self,
        client: Any,
        register_key: str,
    ) -> tuple[dict[str, Any], RegisterObservation]:
        definition = get_register(register_key)
        started = time.perf_counter()
        try:
            read_registers = (
                client.read_holding_registers
                if definition.function_code == 3
                else client.read_input_registers
            )
            response = read_registers(
                address=definition.wire_address,
                count=definition.width,
                device_id=self.config.device_id,
            )
            response_ms = int((time.perf_counter() - started) * 1000)
            if response.isError():
                error = str(response)
                return (
                    {"register": definition.address, "value": None, "unit": definition.unit or "", "verified": False, "error": error},
                    RegisterObservation(register_key=register_key, unit=definition.unit, status="error", error_text=error, response_ms=response_ms),
                )
            raw_words = list(response.registers)
            return self._decode_live(definition, raw_words, response_ms, register_key)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            return (
                {"register": definition.address, "value": None, "unit": definition.unit or "", "verified": False, "error": error},
                RegisterObservation(register_key=register_key, unit=definition.unit, status="error", error_text=error),
            )

    def _read_counter(
        self,
        client: Any,
        register_key: str,
    ) -> tuple[dict[str, Any], RegisterObservation]:
        definition = get_register(register_key)
        started = time.perf_counter()
        try:
            response = client.read_input_registers(
                address=definition.wire_address,
                count=definition.width,
                device_id=self.config.device_id,
            )
            response_ms = int((time.perf_counter() - started) * 1000)
            if response.isError():
                error = str(response)
                return (
                    {"register": definition.address, "value": None, "unit": "", "verified": True, "error": error},
                    RegisterObservation(register_key=register_key, unit=definition.unit, status="error", error_text=error, response_ms=response_ms),
                )
            raw_words = list(response.registers)
            return self._decode_counter(definition, raw_words, response_ms, register_key)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            return (
                {"register": definition.address, "value": None, "unit": "", "verified": True, "error": error},
                RegisterObservation(register_key=register_key, unit=definition.unit, status="error", error_text=error),
            )

    def _decode_live(
        self,
        definition: RegisterDefinition,
        raw_words: list[int],
        response_ms: int,
        register_key: str | None = None,
    ) -> tuple[dict[str, Any], RegisterObservation]:
        register_key = register_key or definition.key
        decoded = definition.decode(raw_words)
        value = raw_words[0] if isinstance(decoded, dict) else decoded
        status = "ok"
        error_code = None
        error_text = None
        # STS analog pressure words are scaled by 1/16. 0xFFFF therefore
        # decodes to 4095.9375 PSIG, outside any plausible instrument range;
        # retain both the word and scaled value, but make its quality explicit.
        if register_key == "network_pressure" and raw_words == [0xFFFF]:
            status = "invalid"
            error_code = "raw_register_sentinel"
            error_text = "Network pressure raw word is 0xFFFF; scaled value is not a valid pressure sample"
        result: dict[str, Any] = {
            "register": definition.address,
            "value": value,
            "unit": definition.unit or "",
            "verified": definition.scale != 1.0,
            "raw": raw_words[0] if definition.width == 1 else raw_words,
            "status": status,
        }
        if error_code is not None:
            result["error_code"] = error_code
            result["error"] = error_text
        if isinstance(decoded, dict):
            result["decoded"] = decoded
        decoded_text = decoded.get("label") if isinstance(decoded, dict) else None
        if not isinstance(decoded_text, str):
            decoded_text = None
        observation = RegisterObservation(
            register_key=register_key,
            raw_words=tuple(raw_words),
            decoded_numeric=decoded if isinstance(decoded, (int, float)) else None,
            decoded_text=decoded_text,
            decoded_json=decoded if isinstance(decoded, dict) else None,
            unit=definition.unit,
            status=status,
            error_code=error_code,
            error_text=error_text,
            response_ms=response_ms,
        )
        return result, observation

    def _decode_counter(
        self,
        definition: RegisterDefinition,
        raw_words: list[int],
        response_ms: int,
        register_key: str | None = None,
    ) -> tuple[dict[str, Any], RegisterObservation]:
        register_key = register_key or definition.key
        decoded = definition.decode(raw_words)
        if not isinstance(decoded, (int, float)):
            raise ValueError(f"{definition.key} decoded to a non-numeric value")
        total = int(decoded)
        if definition.unit == "minutes":
            display_value = f"{total // 60:,}:{total % 60:02d}"
            note = "Hours:minutes - controller counter"
        else:
            display_value = f"{total:,}"
            note = "Controller counter"
        result: dict[str, Any] = {
            "register": definition.address,
            "value": display_value,
            "unit": "",
            "verified": True,
            "raw": total,
            "raw_words": raw_words,
            "note": note,
        }
        return result, RegisterObservation(
            register_key=register_key,
            raw_words=tuple(raw_words),
            decoded_numeric=total,
            unit=definition.unit,
            response_ms=response_ms,
        )

    def _record_and_update(
        self,
        *,
        poll_group: str,
        started: str,
        connected: bool,
        poll_error: str | None,
        observations: list[RegisterObservation],
        values: dict[str, dict[str, Any]] | None = None,
        counters: dict[str, dict[str, Any]] | None = None,
        warnings: dict[str, dict[str, Any]] | None = None,
        warning_error: str | None = None,
    ) -> None:
        if self.compressor_id is None or self.catalog_version is None:
            raise RuntimeError("Collector storage has not been prepared")
        finished = utc_now()
        poll_key = "process_status" if poll_group == "fast" else "counters"
        with self._snapshot_lock:
            recording_enabled = self._snapshot["collector"]["recording_enabled"]
            if values:
                self._snapshot["values"].update({
                    key: {**value, "sampled_at_utc": finished,
                          "status": value.get("status", "error" if value.get("error") else "ok")}
                    for key, value in values.items()
                })
            if counters:
                self._snapshot["counters"].update({
                    key: {**value, "sampled_at_utc": finished,
                          "status": "error" if value.get("error") else "ok"}
                    for key, value in counters.items()
                })
            if warnings is not None:
                self._snapshot["warnings"] = warnings
            if poll_group == "fast":
                self._snapshot["polls"]["warnings"].update(
                    {
                        "connected": connected and warning_error is None,
                        "time": finished,
                        "error": warning_error,
                    }
                )
            self._snapshot["polls"][poll_key].update(
                {"connected": connected, "time": finished, "error": poll_error}
            )
            # Preserve the original top-level fields as process/status health
            # for clients that predate the per-group status object.
            if poll_key == "process_status":
                self._snapshot["connected"] = connected
                self._snapshot["time"] = finished
                self._snapshot["error"] = poll_error
            self._snapshot["last_poll_group"] = poll_group
        decision = None
        # Only the fast process poll carries the selected pause-condition registers.
        if poll_group == "fast":
            decision = self._ingestion_guard.evaluate(
                connected=connected,
                observations=observations,
            )
            with self._snapshot_lock:
                self._snapshot["ingestion"] = {
                    "paused": decision.paused,
                    "reason": decision.reason,
                }
        # Debounce failed controller polls without emitting repeated offline events.
        if (
            not connected
            and self._ingestion_guard.policy.enabled
            and self._ingestion_guard.policy.pause_on_controller_unreachable
            and not (decision and decision.transition == "paused")
        ):
            self._purge_history_if_due()
            self._purge_acknowledged_exports_if_due()
            return
        if self._ingestion_guard.paused and not (decision and decision.transition):
            # While paused, keep polling the monitor inputs but ingest no routine samples.
            self._purge_history_if_due()
            self._purge_acknowledged_exports_if_due()
            return

        if decision is not None and decision.transition == "paused":
            # Keep only the sample(s) that explain why ingestion paused.
            condition_keys = {item.register_key for item in self._ingestion_guard.policy.conditions}
            transition_observations = [
                item for item in observations if item.register_key in condition_keys
            ] if connected else []
            transition_error = poll_error
            record_error = poll_error or f"Ingestion paused: {decision.reason}"
        elif decision is not None and decision.transition == "resumed":
            # Send the first recovered batch with the resume transition.
            transition_observations = observations
            transition_error = None
            record_error = None
        else:
            transition_observations = self._recordable_observations(observations)
            transition_error = poll_error
            record_error = poll_error

        if transition_observations or not connected or (decision and decision.transition):
            if recording_enabled:
                self.database.record_poll(
                    compressor_id=self.compressor_id,
                    catalog_version=self.catalog_version,
                    poll_group=poll_group,
                    source="scheduled",
                    connection_state="connected" if connected else "offline",
                    observations=transition_observations,
                    started_at_utc=started,
                    finished_at_utc=finished,
                    error_text=record_error,
                )
            if self.export_enqueue and (
                (connected and transition_observations)
                or not connected
                or (decision and decision.transition)
            ):
                try:
                    self.export_enqueue(
                        compressor_id=self.compressor_id,
                        poll_group=poll_group,
                        connection_state="connected" if connected else "offline",
                        observations=transition_observations,
                        started_at_utc=started,
                        finished_at_utc=finished,
                        error_text=transition_error,
                        availability_transition=(
                            decision.transition if decision is not None else None
                        ),
                        availability_reason=(
                            decision.reason if decision is not None else None
                        ),
                    )
                except Exception as exc:
                    with self._snapshot_lock:
                        self._snapshot["delivery_error"] = f"{type(exc).__name__}: {exc}"
        self._purge_history_if_due()
        self._purge_acknowledged_exports_if_due()

    def _recordable_observations(
        self, observations: list[RegisterObservation]
    ) -> list[RegisterObservation]:
        """Apply each register's timer, change, or trigger save policy."""
        now = time.monotonic()
        configured = self.register_collection_settings()
        selected: list[RegisterObservation] = []
        for observation in observations:
            policy = configured.get(observation.register_key)
            if policy is None or not policy.get("enabled", False):
                continue
            previous = self._last_observation_state.get(observation.register_key)
            value: Any = observation.decoded_numeric
            if value is None and observation.decoded_json is not None:
                value = observation.decoded_json
            if value is None and observation.raw_words:
                value = observation.raw_words[0] if len(observation.raw_words) == 1 else observation.raw_words
            current = (observation.status, value)
            quality_changed = previous is None or previous[0] != observation.status
            # Preserve every non-ok observation with its raw words and quality
            # status so invalid samples remain diagnosable in history/export.
            should_save = quality_changed or observation.status != "ok"
            mode = policy["save_mode"]
            if observation.status == "ok" and not quality_changed:
                if mode == "timer":
                    interval = policy.get("save_interval_seconds")
                    if interval is None:
                        interval = self.effective_poll_interval(observation.register_key)
                    if float(self.collection_settings()["history_interval_seconds"]) <= 0:
                        interval = 0
                    last_saved = self._last_saved_at.get(observation.register_key)
                    should_save = last_saved is None or now - last_saved >= float(interval)
                elif mode == "change":
                    saved_value = self._last_saved_value.get(observation.register_key)
                    if saved_value is None:
                        should_save = True
                    elif isinstance(value, (int, float)) and isinstance(saved_value, (int, float)):
                        should_save = abs(float(value) - float(saved_value)) >= float(policy["change_threshold"])
                        if float(policy["change_threshold"]) == 0:
                            should_save = value != saved_value
                    else:
                        should_save = value != saved_value
                elif mode == "trigger":
                    numeric_value = value if isinstance(value, (int, float)) else (
                        value.get("raw") if isinstance(value, dict) else None
                    )
                    if numeric_value is not None:
                        target = float(policy["trigger_value"])
                        operator = policy["trigger_operator"]
                        triggered = (
                            numeric_value > target if operator == "above"
                            else numeric_value < target if operator == "below"
                            else numeric_value == target
                        )
                        previous_value = previous[1] if previous else None
                        previous_numeric = previous_value if isinstance(previous_value, (int, float)) else (
                            previous_value.get("raw") if isinstance(previous_value, dict) else None
                        )
                        previously_triggered = False
                        if isinstance(previous_numeric, (int, float)):
                            previously_triggered = (
                                previous_numeric > target if operator == "above"
                                else previous_numeric < target if operator == "below"
                                else previous_numeric == target
                            )
                        should_save = triggered != previously_triggered
            if should_save:
                selected.append(observation)
                self._last_saved_at[observation.register_key] = now
                self._last_saved_value[observation.register_key] = value
            self._last_observation_state[observation.register_key] = current
        return selected

    def _history_is_due(self, *, poll_group: str, connected: bool) -> bool:
        """Throttle durable history independently from live display polling."""

        interval = float(self.collection_settings()["history_interval_seconds"])
        now = time.monotonic()
        previous = self._last_history_recorded_at.get(poll_group)
        previous_connection = self._last_history_connection_state.get(poll_group)
        due = (
            interval <= 0
            or previous is None
            or now - previous >= interval
            or previous_connection is not None and previous_connection != connected
        )
        if due:
            self._last_history_recorded_at[poll_group] = now
            self._last_history_connection_state[poll_group] = connected
        return due

    def _purge_history_if_due(self) -> None:
        """Keep the local database within the configured retention window."""

        now = time.monotonic()
        if now - self._last_retention_purge_at < 3600.0:
            return
        retention_days = int(self.collection_settings()["history_retention_days"])
        raw_days = min(
            int(self.collection_settings()["history_raw_days"]),
            retention_days,
        )
        raw_cutoff = (
            datetime.now(timezone.utc) - timedelta(days=raw_days)
        ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=retention_days)
        ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        self.database.rollup_numeric_history_before(
            compressor_id=self.compressor_id or 0,
            before_utc=raw_cutoff,
            bucket_seconds=3600,
            limit=HISTORY_ROLLUP_BUCKETS_PER_CLEANUP,
        )
        self.database.purge_history_before(
            compressor_id=self.compressor_id or 0,
            before_utc=cutoff,
            raw_before_utc=raw_cutoff,
            limit=HISTORY_PURGE_ROWS_PER_TABLE,
        )
        self._last_retention_purge_at = now

    def _purge_acknowledged_exports_if_due(self) -> None:
        """Bound local outbox storage without discarding undelivered events."""

        now = time.monotonic()
        if now - self._last_export_purge_at < 3600.0:
            return
        if self.compressor_id is None:
            return
        cutoff = (
            datetime.now(timezone.utc)
            - timedelta(days=ACKNOWLEDGED_EXPORT_RETENTION_DAYS)
        ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        self.database.purge_acknowledged_exports_before(
            compressor_id=self.compressor_id,
            before_utc=cutoff,
        )
        self._last_export_purge_at = now


__all__ = [
    "COUNTER_FIELDS",
    "CollectorConfig",
    "LIVE_FIELDS",
    "PILOT_TELEMETRY",
    "PollingCollector",
    "is_collection_eligible",
    "modbus_lock",
]
