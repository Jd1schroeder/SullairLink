"""SQLite persistence for the remote-delivery outbox and settings."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
import json
import sqlite3
from typing import Any


class DeliveryRepository:
    """Own persistence for the remote-delivery lifecycle.

    ``SullairDatabase`` supplies the connection factory so every operation
    uses the database's time functions, pragmas, and timeout policy. This
    repository owns outbox/settings SQL; the database facade retains the
    caller-facing API. Each mutation commits its work on one connection.
    """

    def __init__(
        self,
        connect: Callable[[], AbstractContextManager[sqlite3.Connection]],
        *,
        normalize_timestamp: Callable[..., str],
        now: Callable[[], str],
    ) -> None:
        self._connect = connect
        self._normalize_timestamp = normalize_timestamp
        self._now = now

    def enqueue_export(
        self,
        *,
        event_id: str,
        compressor_id: int,
        payload: Any,
        captured_at_utc: str,
        observation_id: int | None = None,
        stored_at_utc: str | None = None,
    ) -> int:
        """Queue one record without replacing an event already in the outbox.

        ``event_id`` is the idempotency key. An enqueue retry therefore returns
        the original row id and payload rather than duplicating or rewriting it.
        Capture, local storage, and queue times remain separate lifecycle facts.
        """

        stored = self._normalize_timestamp(stored_at_utc, field_name="stored_at_utc")
        captured = self._normalize_timestamp(
            captured_at_utc, field_name="captured_at_utc"
        )
        queued = self._now()
        payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO telemetry_outbox (
                    event_id, compressor_id, observation_id, payload_json,
                    captured_at_utc, stored_at_utc, queued_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO NOTHING
                """,
                (event_id, compressor_id, observation_id, payload_json,
                 captured, stored, queued),
            )
            row = connection.execute(
                "SELECT id FROM telemetry_outbox WHERE event_id=?", (event_id,)
            ).fetchone()
            connection.commit()
        if row is None:
            raise RuntimeError("SQLite did not return the queued export row")
        return int(row["id"])

    def update_export_delivery(
        self,
        *,
        event_id: str,
        status: str,
        sent_at_utc: str | None = None,
        acknowledged_at_utc: str | None = None,
        remote_record_id: str | None = None,
        error: str | None = None,
        next_attempt_at_utc: str | None = None,
    ) -> None:
        """Record one delivery attempt and its outcome.

        A missing optional timestamp leaves its existing sent/acknowledged
        value intact. Retry time is retained only for failed events; attempt
        count and last-attempt time advance for every accepted status update.
        """

        if status not in {"pending", "sent", "acknowledged", "failed"}:
            raise ValueError(f"Unsupported export status: {status}")
        sent_at = (
            self._normalize_timestamp(sent_at_utc, field_name="sent_at_utc")
            if sent_at_utc is not None else None
        )
        acknowledged_at = (
            self._normalize_timestamp(
                acknowledged_at_utc, field_name="acknowledged_at_utc"
            ) if acknowledged_at_utc is not None else None
        )
        next_attempt_at = (
            self._normalize_timestamp(
                next_attempt_at_utc, field_name="next_attempt_at_utc"
            ) if next_attempt_at_utc is not None else None
        )
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE telemetry_outbox
                SET status=?,
                    sent_at_utc=COALESCE(?, sent_at_utc),
                    acknowledged_at_utc=COALESCE(?, acknowledged_at_utc),
                    attempt_count=attempt_count + 1,
                    last_attempt_at_utc=?,
                    last_error=?,
                    next_attempt_at_utc=?,
                    remote_record_id=COALESCE(?, remote_record_id)
                WHERE event_id=?
                """,
                (status, sent_at, acknowledged_at, self._now(), error,
                 next_attempt_at if status == "failed" else None,
                 remote_record_id, event_id),
            )
            changes = connection.execute("SELECT changes()").fetchone()
            if changes is None:
                raise RuntimeError("SQLite did not return the export update count")
            if changes[0] != 1:
                raise KeyError(f"Unknown export event: {event_id}")
            connection.commit()

    def pending_exports(self, *, limit: int = 20) -> list[dict[str, Any]]:
        """Return queued events and failed events that are due for retry.

        The hard cap keeps one delivery pass bounded even if a caller supplies
        an unexpectedly large batch size. UTC microsecond ordering handles
        older rows that may contain explicit offsets.
        """

        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, event_id, compressor_id, payload_json,
                       captured_at_utc, attempt_count, last_error, next_attempt_at_utc
                FROM telemetry_outbox
                WHERE status='pending'
                   OR (status='failed' AND (next_attempt_at_utc IS NULL OR
                       utc_timestamp_us(next_attempt_at_utc) <= utc_timestamp_us(?)))
                ORDER BY utc_timestamp_us(queued_at_utc), id
                LIMIT ?
                """,
                (self._now(), max(1, min(int(limit), 500))),
            ).fetchall()
        return [dict(row) for row in rows]

    def export_summary(self) -> dict[str, int]:
        """Return delivery queue counts without exposing payloads or secrets."""

        with self._connect() as connection:
            rows = connection.execute(
                "SELECT status, COUNT(*) AS count FROM telemetry_outbox GROUP BY status"
            ).fetchall()
        summary = {
            "total": 0,
            "pending": 0,
            "failed": 0,
            "sent": 0,
            "acknowledged": 0,
        }
        for row in rows:
            status = str(row["status"])
            count = int(row["count"])
            if status in summary:
                summary[status] = count
            summary["total"] += count
        return summary

    def purge_acknowledged_exports_before(
        self,
        *,
        compressor_id: int,
        before_utc: str,
        limit: int = 10_000,
    ) -> int:
        """Delete a bounded batch of expired acknowledged payloads.

        Pending, failed, and sent-but-unacknowledged rows are deliberately
        outside this retention path so a remote outage cannot erase work.
        """

        before = self._normalize_timestamp(before_utc, field_name="before_utc")
        limit = max(1, min(int(limit), 50_000))
        with self._connect() as connection:
            cursor = connection.execute(
                """
                DELETE FROM telemetry_outbox
                WHERE id IN (
                    SELECT id
                    FROM telemetry_outbox
                    WHERE compressor_id=?
                      AND status='acknowledged'
                      AND utc_timestamp_us(acknowledged_at_utc) < utc_timestamp_us(?)
                    ORDER BY utc_timestamp_us(acknowledged_at_utc), id
                    LIMIT ?
                )
                """,
                (compressor_id, before, limit),
            )
            connection.commit()
            return max(0, int(cursor.rowcount))

    def delivery_settings(self) -> dict[str, str]:
        """Return persisted non-secret remote-delivery settings."""

        with self._connect() as connection:
            rows = connection.execute(
                "SELECT key, value FROM delivery_settings ORDER BY key"
            ).fetchall()
        return {str(row["key"]): str(row["value"]) for row in rows}

    def save_delivery_settings(self, settings: dict[str, Any]) -> None:
        """Persist non-secret settings with one update time for the batch."""

        now = self._now()
        with self._connect() as connection:
            for key, value in settings.items():
                connection.execute(
                    """
                    INSERT INTO delivery_settings(key, value, updated_at_utc)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value=excluded.value,
                        updated_at_utc=excluded.updated_at_utc
                    """,
                    (str(key), str(value), now),
                )
            connection.commit()
