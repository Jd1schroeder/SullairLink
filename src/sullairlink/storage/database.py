"""SQLite storage for SullairLink register observations.

This module stores local monitoring data only.  It never performs Modbus I/O
and exposes no write-command path.  A collector can record a completed poll
through :meth:`SullairDatabase.record_poll` without coupling database writes
to the HTTP request handler.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Any, Generator, Iterable

from sullairlink.registers.catalog import (
    ALL_REGISTERS,
    SPECIFICATION,
    SPECIFICATION_URL,
    RegisterDefinition,
    VALUE_LABELS,
)


DEFAULT_DATABASE_PATH = Path("data") / "sullairlink.sqlite3"
SCHEMA_VERSION = 8


def utc_now() -> str:
    """Return an ISO-8601 UTC timestamp suitable for SQLite text storage."""

    return _format_utc_timestamp(datetime.now(timezone.utc))


def _format_utc_timestamp(value: datetime) -> str:
    """Serialize an aware datetime as fixed-width UTC ISO-8601 text."""

    return value.astimezone(timezone.utc).isoformat(
        timespec="microseconds"
    ).replace("+00:00", "Z")


def _timestamp(value: datetime | str | None) -> str:
    if value is None:
        return utc_now()
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp datetime must include a UTC offset")
        parsed = value
    elif isinstance(value, str):
        parsed = _parse_utc_timestamp(value, field_name="timestamp")
    else:
        raise ValueError("timestamp must be an offset-aware datetime or ISO-8601 string")
    return _format_utc_timestamp(parsed)


def normalize_utc_timestamp(
    value: datetime | str | None, *, field_name: str = "timestamp"
) -> str:
    """Validate an input timestamp and return canonical UTC ISO-8601 text."""

    try:
        return _timestamp(value)
    except ValueError as exc:
        if field_name == "timestamp":
            raise
        raise ValueError(str(exc).replace("timestamp", field_name, 1)) from exc


def _parse_utc_timestamp(value: str, *, field_name: str) -> datetime:
    """Parse an offset-aware ISO timestamp and normalize it to UTC.

    Naive strings are rejected rather than assumed to be local time or UTC.
    Precision beyond Python's microsecond resolution is rejected, not rounded.
    """

    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty ISO-8601 timestamp")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = f"{text[:-1]}+00:00"
    time_text = text.split("T", 1)[1] if "T" in text else text.split("t", 1)[-1]
    fraction = re.search(r"[.,](\d+)", time_text)
    if fraction is not None and len(fraction.group(1)) > 6:
        raise ValueError(f"{field_name} supports at most six fractional digits")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field_name} must include a UTC offset")
    return parsed.astimezone(timezone.utc)


def _timestamp_microseconds(value: str | None) -> int | None:
    """Return a precise UTC sort key for SQLite, including legacy offsets."""

    if value is None:
        return None
    try:
        parsed = _parse_utc_timestamp(value, field_name="stored timestamp")
    except (TypeError, ValueError):
        return None
    delta = parsed - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def _require_lastrowid(row_id: int | None, *, entity: str) -> int:
    """Return an inserted row id or fail with the operation that lacked one."""

    if row_id is None:
        raise RuntimeError(f"SQLite did not return the inserted {entity} row id")
    return row_id


def _counter_sample_value(
    observation: "RegisterObservation", *, width: int
) -> tuple[int | None, str | None]:
    """Validate one unsigned Modbus counter against its raw words."""

    if observation.status != "ok":
        return None, "read_status_not_ok"
    if observation.decoded_numeric is None:
        return None, "missing_numeric_value"
    try:
        numeric = float(observation.decoded_numeric)
    except (TypeError, ValueError, OverflowError):
        return None, "counter_value_not_numeric"
    if not math.isfinite(numeric) or not numeric.is_integer():
        return None, "counter_value_not_an_integer"
    if len(observation.raw_words) != width:
        return None, "raw_word_count_mismatch"
    if any(
        isinstance(word, bool) or not isinstance(word, int) or not 0 <= word <= 0xFFFF
        for word in observation.raw_words
    ):
        return None, "raw_word_out_of_range"
    raw_value = 0
    for word in observation.raw_words:
        raw_value = (raw_value << 16) | word
    if int(numeric) != raw_value:
        return None, "decoded_value_does_not_match_raw_words"
    return raw_value, None


@dataclass(frozen=True, slots=True)
class RegisterObservation:
    """One read result from a documented register definition."""

    register_key: str
    raw_words: tuple[int, ...] = ()
    captured_at_utc: str | None = None
    source: str = "scheduled"
    decoded_numeric: float | None = None
    decoded_text: str | None = None
    decoded_json: Any | None = None
    unit: str | None = None
    status: str = "ok"
    error_code: str | None = None
    error_text: str | None = None
    response_ms: int | None = None


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS operator_labels (
    register_key TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS compressors (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    host TEXT NOT NULL,
    port INTEGER NOT NULL DEFAULT 502,
    device_id INTEGER NOT NULL DEFAULT 1,
    model TEXT,
    serial_number TEXT,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    UNIQUE(host, port, device_id)
);

CREATE TABLE IF NOT EXISTS catalog_versions (
    id INTEGER PRIMARY KEY,
    version_key TEXT NOT NULL UNIQUE,
    specification TEXT NOT NULL,
    specification_url TEXT,
    catalog_hash TEXT NOT NULL,
    definition_count INTEGER NOT NULL,
    physical_address_count INTEGER NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS register_definitions (
    id INTEGER PRIMARY KEY,
    catalog_version_id INTEGER NOT NULL,
    register_key TEXT NOT NULL,
    tag TEXT NOT NULL,
    documented_address INTEGER NOT NULL,
    documented_address_end INTEGER NOT NULL,
    wire_address INTEGER NOT NULL,
    width INTEGER NOT NULL,
    function_code INTEGER,
    access_class TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL,
    metric TEXT,
    unit TEXT,
    scale REAL NOT NULL,
    raw_type TEXT NOT NULL,
    decoder TEXT,
    minimum_value REAL,
    default_value REAL,
    maximum_value REAL,
    implementation_status TEXT NOT NULL,
    documented_write_capable INTEGER NOT NULL CHECK (documented_write_capable IN (0, 1)),
    application_read_only INTEGER NOT NULL CHECK (application_read_only IN (0, 1)),
    notes TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (catalog_version_id) REFERENCES catalog_versions(id),
    UNIQUE(catalog_version_id, register_key)
);

CREATE INDEX IF NOT EXISTS idx_register_definitions_address
    ON register_definitions(catalog_version_id, documented_address);

CREATE TABLE IF NOT EXISTS register_value_labels (
    id INTEGER PRIMARY KEY,
    catalog_version_id INTEGER NOT NULL,
    register_definition_id INTEGER NOT NULL,
    register_key TEXT NOT NULL,
    raw_value INTEGER NOT NULL,
    label TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    model_scope TEXT NOT NULL DEFAULT '',
    source_document TEXT NOT NULL,
    source_page TEXT NOT NULL DEFAULT '',
    verified INTEGER NOT NULL DEFAULT 0 CHECK (verified IN (0, 1)),
    FOREIGN KEY (catalog_version_id) REFERENCES catalog_versions(id),
    FOREIGN KEY (register_definition_id) REFERENCES register_definitions(id),
    UNIQUE(catalog_version_id, register_key, raw_value)
);

-- The UNIQUE constraint already provides the lookup index for this key.
-- Remove the older explicit duplicate when upgrading an existing database.
DROP INDEX IF EXISTS idx_register_value_labels_lookup;

CREATE TABLE IF NOT EXISTS poll_runs (
    id INTEGER PRIMARY KEY,
    compressor_id INTEGER NOT NULL,
    catalog_version_id INTEGER NOT NULL,
    started_at_utc TEXT NOT NULL,
    finished_at_utc TEXT NOT NULL,
    poll_group TEXT NOT NULL,
    source TEXT NOT NULL,
    connection_state TEXT NOT NULL,
    request_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    error_text TEXT,
    FOREIGN KEY (compressor_id) REFERENCES compressors(id),
    FOREIGN KEY (catalog_version_id) REFERENCES catalog_versions(id)
);

CREATE INDEX IF NOT EXISTS idx_poll_runs_compressor_time
    ON poll_runs(compressor_id, started_at_utc);

CREATE INDEX IF NOT EXISTS idx_poll_runs_compressor_finished
    ON poll_runs(compressor_id, finished_at_utc);

CREATE TABLE IF NOT EXISTS register_observations (
    id INTEGER PRIMARY KEY,
    poll_run_id INTEGER NOT NULL,
    compressor_id INTEGER NOT NULL,
    register_definition_id INTEGER NOT NULL,
    captured_at_utc TEXT NOT NULL,
    source TEXT NOT NULL,
    raw_word_0 INTEGER,
    raw_word_1 INTEGER,
    raw_words_json TEXT,
    decoded_numeric REAL,
    decoded_text TEXT,
    decoded_json TEXT,
    unit TEXT,
    status TEXT NOT NULL,
    error_code TEXT,
    error_text TEXT,
    response_ms INTEGER,
    rollup_complete INTEGER NOT NULL DEFAULT 0 CHECK (rollup_complete IN (0, 1)),
    FOREIGN KEY (poll_run_id) REFERENCES poll_runs(id),
    FOREIGN KEY (compressor_id) REFERENCES compressors(id),
    FOREIGN KEY (register_definition_id) REFERENCES register_definitions(id)
);

CREATE INDEX IF NOT EXISTS idx_observations_register_time
    ON register_observations(compressor_id, register_definition_id, captured_at_utc);

CREATE INDEX IF NOT EXISTS idx_observations_numeric_register
    ON register_observations(compressor_id, register_definition_id, captured_at_utc)
    WHERE decoded_numeric IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_observations_poll
    ON register_observations(poll_run_id);

CREATE INDEX IF NOT EXISTS idx_observations_compressor_time
    ON register_observations(compressor_id, captured_at_utc);

-- Export-ready envelope for selected local records. Collection does not depend
-- on a remote database; an exporter can retry these rows independently.
CREATE TABLE IF NOT EXISTS telemetry_outbox (
    id INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL UNIQUE,
    compressor_id INTEGER NOT NULL,
    observation_id INTEGER,
    payload_json TEXT NOT NULL,
    captured_at_utc TEXT NOT NULL,
    stored_at_utc TEXT NOT NULL,
    queued_at_utc TEXT NOT NULL,
    sent_at_utc TEXT,
    acknowledged_at_utc TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'sent', 'acknowledged', 'failed')),
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_attempt_at_utc TEXT,
    next_attempt_at_utc TEXT,
    last_error TEXT,
    remote_record_id TEXT,
    FOREIGN KEY (compressor_id) REFERENCES compressors(id),
    FOREIGN KEY (observation_id) REFERENCES register_observations(id)
);

CREATE INDEX IF NOT EXISTS idx_telemetry_outbox_status
    ON telemetry_outbox(status, queued_at_utc);

CREATE INDEX IF NOT EXISTS idx_telemetry_outbox_compressor_time
    ON telemetry_outbox(compressor_id, captured_at_utc);

CREATE INDEX IF NOT EXISTS idx_telemetry_outbox_observation
ON telemetry_outbox(observation_id);

CREATE INDEX IF NOT EXISTS idx_telemetry_outbox_acknowledged
    ON telemetry_outbox(compressor_id, acknowledged_at_utc, id)
    WHERE status='acknowledged';

CREATE TABLE IF NOT EXISTS delivery_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alarm_events (
    id INTEGER PRIMARY KEY,
    compressor_id INTEGER NOT NULL,
    register_definition_id INTEGER NOT NULL,
    alarm_type TEXT NOT NULL,
    code_or_bit INTEGER,
    label TEXT,
    first_seen_at_utc TEXT NOT NULL,
    last_seen_at_utc TEXT NOT NULL,
    cleared_at_utc TEXT,
    occurrence_count INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (compressor_id) REFERENCES compressors(id),
    FOREIGN KEY (register_definition_id) REFERENCES register_definitions(id)
);

CREATE INDEX IF NOT EXISTS idx_alarm_events_current
    ON alarm_events(compressor_id, cleared_at_utc, last_seen_at_utc);

CREATE TABLE IF NOT EXISTS metric_rollups (
    id INTEGER PRIMARY KEY,
    compressor_id INTEGER NOT NULL,
    register_definition_id INTEGER NOT NULL,
    bucket_start_utc TEXT NOT NULL,
    bucket_seconds INTEGER NOT NULL,
    sample_count INTEGER NOT NULL,
    first_numeric REAL,
    minimum_numeric REAL,
    average_numeric REAL,
    maximum_numeric REAL,
    last_numeric REAL,
    FOREIGN KEY (compressor_id) REFERENCES compressors(id),
    FOREIGN KEY (register_definition_id) REFERENCES register_definitions(id),
    UNIQUE(compressor_id, register_definition_id, bucket_start_utc, bucket_seconds)
);

CREATE INDEX IF NOT EXISTS idx_rollups_compressor_time
    ON metric_rollups(compressor_id, bucket_start_utc);

CREATE TABLE IF NOT EXISTS discrete_state_events (
    id INTEGER PRIMARY KEY,
    source_observation_id INTEGER UNIQUE,
    compressor_id INTEGER NOT NULL,
    poll_run_id INTEGER NOT NULL,
    register_definition_id INTEGER NOT NULL,
    catalog_version_id INTEGER NOT NULL,
    decoder TEXT NOT NULL,
    captured_at_utc TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('initial', 'value_change', 'quality_change')),
    previous_value_json TEXT,
    new_value_json TEXT,
    previous_status TEXT,
    previous_error_code TEXT,
    status TEXT NOT NULL,
    error_code TEXT,
    error_text TEXT,
    raw_words_json TEXT NOT NULL,
    FOREIGN KEY (compressor_id) REFERENCES compressors(id),
    FOREIGN KEY (register_definition_id) REFERENCES register_definitions(id),
    FOREIGN KEY (catalog_version_id) REFERENCES catalog_versions(id)
);

CREATE INDEX IF NOT EXISTS idx_discrete_events_compressor_time
    ON discrete_state_events(compressor_id, captured_at_utc, id);
CREATE INDEX IF NOT EXISTS idx_discrete_events_register_time
    ON discrete_state_events(compressor_id, register_definition_id, captured_at_utc, id);

-- Counter anomalies are separate from sampled values so cumulative raw values
-- remain untouched and anomalies can outlive the shorter raw retention window.
CREATE TABLE IF NOT EXISTS counter_events (
    id INTEGER PRIMARY KEY,
    source_observation_id INTEGER NOT NULL,
    compressor_id INTEGER NOT NULL,
    poll_run_id INTEGER NOT NULL,
    register_definition_id INTEGER NOT NULL,
    captured_at_utc TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN (
        'counter_reset', 'counter_rollover', 'invalid_read',
        'read_recovered', 'possible_controller_replacement'
    )),
    previous_value REAL,
    current_value REAL,
    delta_value REAL,
    details_json TEXT NOT NULL,
    FOREIGN KEY (compressor_id) REFERENCES compressors(id),
    FOREIGN KEY (register_definition_id) REFERENCES register_definitions(id)
);

CREATE INDEX IF NOT EXISTS idx_counter_events_compressor_time
    ON counter_events(compressor_id, captured_at_utc, id);
CREATE INDEX IF NOT EXISTS idx_counter_events_register_time
    ON counter_events(compressor_id, register_definition_id, captured_at_utc, id);
"""


class SullairDatabase:
    """Small SQLite repository for local, offline monitoring data."""

    def __init__(self, path: str | Path = DEFAULT_DATABASE_PATH):
        self.path = Path(path)
        self._definition_id_cache: dict[str, dict[str, int]] = {}
        self._definition_decoder_cache: dict[str, dict[str, str | None]] = {}

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            connection.create_function("utc_timestamp_us", 1, _timestamp_microseconds, deterministic=True)
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 10000")
            yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        """Create the schema and configure SQLite for a local writer."""

        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.executescript(SCHEMA_SQL)
            outbox_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(telemetry_outbox)")
            }
            if "next_attempt_at_utc" not in outbox_columns:
                connection.execute(
                    "ALTER TABLE telemetry_outbox ADD COLUMN next_attempt_at_utc TEXT"
                )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_telemetry_outbox_retry "
                "ON telemetry_outbox(status, next_attempt_at_utc, queued_at_utc)"
            )
            observation_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(register_observations)")
            }
            if "rollup_complete" not in observation_columns:
                connection.execute(
                    "ALTER TABLE register_observations ADD COLUMN "
                    "rollup_complete INTEGER NOT NULL DEFAULT 0 CHECK (rollup_complete IN (0, 1))"
                )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_observations_rollup_pending "
                "ON register_observations(compressor_id, captured_at_utc, id) "
                "WHERE decoded_numeric IS NOT NULL AND rollup_complete=0"
            )
            connection.execute(
                "INSERT INTO schema_metadata(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("schema_version", str(SCHEMA_VERSION)),
            )
            self._backfill_discrete_history(connection)
            connection.commit()

    def _backfill_discrete_history(self, connection: sqlite3.Connection) -> None:
        """Convert retained raw discrete readings into durable transitions once."""

        marker = connection.execute(
            "SELECT value FROM schema_metadata WHERE key='discrete_history_backfill_v1'"
        ).fetchone()
        if marker is not None:
            return

        query = connection.execute(
            """
            SELECT o.id AS source_observation_id, o.compressor_id, o.poll_run_id,
                   o.register_definition_id, p.catalog_version_id, d.register_key,
                   d.decoder, o.captured_at_utc, o.decoded_json, o.raw_words_json,
                   o.status, o.error_code, o.error_text
            FROM register_observations o
            JOIN poll_runs p ON p.id=o.poll_run_id
            JOIN register_definitions d ON d.id=o.register_definition_id
            WHERE d.decoder IN ('mode_code', 'state_code', 'sts_state_code', 'fault_code')
            ORDER BY utc_timestamp_us(o.captured_at_utc), o.id
            """
        )
        previous_by_register: dict[tuple[int, str], dict[str, Any]] = {}
        while rows := query.fetchmany(5_000):
            for row in rows:
                key = (int(row["compressor_id"]), str(row["register_key"]))
                decoded = json.loads(row["decoded_json"]) if row["decoded_json"] else None
                value_json = (
                    json.dumps(decoded, sort_keys=True, separators=(",", ":"))
                    if decoded is not None else None
                )
                previous = previous_by_register.get(key)
                unchanged = previous is not None and (
                    previous["new_value_json"] == value_json
                    and previous["status"] == row["status"]
                    and previous["error_code"] == row["error_code"]
                    and previous["decoder"] == row["decoder"]
                )
                if not unchanged:
                    event_type = "initial" if previous is None else (
                        "quality_change"
                        if value_json is None and (
                            previous["status"] != row["status"]
                            or previous["error_code"] != row["error_code"]
                        )
                        else "value_change"
                        if previous["new_value_json"] != value_json
                        or previous["decoder"] != row["decoder"]
                        else "quality_change"
                    )
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO discrete_state_events (
                            source_observation_id, compressor_id, poll_run_id,
                            register_definition_id, catalog_version_id, decoder,
                            captured_at_utc, event_type, previous_value_json,
                            new_value_json, previous_status, previous_error_code,
                            status, error_code, error_text, raw_words_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            int(row["source_observation_id"]),
                            int(row["compressor_id"]),
                            int(row["poll_run_id"]),
                            int(row["register_definition_id"]),
                            int(row["catalog_version_id"]),
                            str(row["decoder"]),
                            str(row["captured_at_utc"]),
                            event_type,
                            previous["new_value_json"] if previous else None,
                            value_json,
                            previous["status"] if previous else None,
                            previous["error_code"] if previous else None,
                            str(row["status"]),
                            row["error_code"],
                            row["error_text"],
                            str(row["raw_words_json"] or "[]"),
                        ),
                    )
                previous_by_register[key] = {
                    "new_value_json": value_json,
                    "status": str(row["status"]),
                    "error_code": row["error_code"],
                    "decoder": str(row["decoder"]),
                }
        connection.execute(
            "INSERT INTO schema_metadata(key, value) VALUES ('discrete_history_backfill_v1', 'complete')"
        )

    def ensure_compressor(
        self,
        *,
        name: str = "Sullair STS",
        host: str = "169.254.1.3",
        port: int = 502,
        device_id: int = 1,
        model: str | None = None,
        serial_number: str | None = None,
    ) -> int:
        """Create or return a compressor identity without contacting hardware."""

        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO compressors
                    (name, host, port, device_id, model, serial_number,
                     created_at_utc, updated_at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(host, port, device_id) DO UPDATE SET
                    updated_at_utc=excluded.updated_at_utc
                """,
                (name, host, port, device_id, model, serial_number, now, now),
            )
            row = connection.execute(
                "SELECT id FROM compressors WHERE host=? AND port=? AND device_id=?",
                (host, port, device_id),
            ).fetchone()
            connection.commit()
        assert row is not None
        return int(row["id"])

    def compressor_identity(self, compressor_id: int) -> dict[str, Any]:
        """Return the configured asset identity for a telemetry event."""

        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, name, model, serial_number
                FROM compressors WHERE id=?
                """,
                (compressor_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Unknown compressor id: {compressor_id}")
        return {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "model": row["model"],
            "serial_number": row["serial_number"],
        }

    def update_compressor_identity(
        self,
        compressor_id: int,
        *,
        name: str,
        model: str | None,
        serial_number: str | None,
    ) -> dict[str, Any]:
        """Persist user-entered compressor identity without contacting hardware."""

        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE compressors
                SET name=?, model=?, serial_number=?, updated_at_utc=?
                WHERE id=?
                """,
                (name, model, serial_number, utc_now(), compressor_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(f"Unknown compressor id: {compressor_id}")
            connection.commit()
        return self.compressor_identity(compressor_id)

    def operator_labels(self) -> dict[str, str]:
        """Return database-backed operator terminology overrides."""

        with self._connect() as connection:
            rows = connection.execute(
                "SELECT register_key, label FROM operator_labels ORDER BY register_key"
            ).fetchall()
        return {str(row["register_key"]): str(row["label"]) for row in rows}

    def save_operator_labels(self, labels: dict[str, str]) -> dict[str, str]:
        """Persist non-empty operator terminology overrides."""

        now = utc_now()
        with self._connect() as connection:
            for register_key, label in labels.items():
                normalized = str(label).strip()
                if not normalized:
                    connection.execute(
                        "DELETE FROM operator_labels WHERE register_key=?",
                        (register_key,),
                    )
                else:
                    connection.execute(
                        """
                        INSERT INTO operator_labels(register_key, label, updated_at_utc)
                        VALUES (?, ?, ?)
                        ON CONFLICT(register_key) DO UPDATE SET
                            label=excluded.label,
                            updated_at_utc=excluded.updated_at_utc
                        """,
                        (register_key, normalized, now),
                    )
            connection.commit()
        return self.operator_labels()

    def sync_catalog(
        self,
        *,
        definitions: Iterable[RegisterDefinition] = ALL_REGISTERS,
        version_key: str | None = None,
    ) -> str:
        """Persist the Python register catalog as a versioned metadata snapshot."""

        definitions = tuple(definitions)
        serialized = [definition.to_dict() for definition in definitions]
        catalog_blob = json.dumps(serialized, sort_keys=True, separators=(",", ":"))
        catalog_hash = hashlib.sha256(catalog_blob.encode("utf-8")).hexdigest()
        version_key = version_key or f"{SCHEMA_VERSION}-{catalog_hash[:16]}"
        physical_addresses = sum(len(definition.addresses) for definition in definitions)
        now = utc_now()

        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO catalog_versions
                    (version_key, specification, specification_url, catalog_hash,
                     definition_count, physical_address_count, created_at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(version_key) DO UPDATE SET
                    specification=excluded.specification,
                    specification_url=excluded.specification_url,
                    catalog_hash=excluded.catalog_hash,
                    definition_count=excluded.definition_count,
                    physical_address_count=excluded.physical_address_count
                """,
                (
                    version_key,
                    SPECIFICATION,
                    SPECIFICATION_URL,
                    catalog_hash,
                    len(definitions),
                    physical_addresses,
                    now,
                ),
            )
            catalog_row = connection.execute(
                "SELECT id FROM catalog_versions WHERE version_key=?",
                (version_key,),
            ).fetchone()
            assert catalog_row is not None
            catalog_id = int(catalog_row["id"])

            for definition in definitions:
                data = definition.to_dict()
                connection.execute(
                    """
                    INSERT INTO register_definitions (
                        catalog_version_id, register_key, tag,
                        documented_address, documented_address_end, wire_address,
                        width, function_code, access_class, description, category,
                        metric, unit, scale, raw_type, decoder,
                        minimum_value, default_value, maximum_value,
                        implementation_status, documented_write_capable,
                        application_read_only, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(catalog_version_id, register_key) DO UPDATE SET
                        tag=excluded.tag,
                        documented_address=excluded.documented_address,
                        documented_address_end=excluded.documented_address_end,
                        wire_address=excluded.wire_address,
                        width=excluded.width,
                        function_code=excluded.function_code,
                        access_class=excluded.access_class,
                        description=excluded.description,
                        category=excluded.category,
                        metric=excluded.metric,
                        unit=excluded.unit,
                        scale=excluded.scale,
                        raw_type=excluded.raw_type,
                        decoder=excluded.decoder,
                        minimum_value=excluded.minimum_value,
                        default_value=excluded.default_value,
                        maximum_value=excluded.maximum_value,
                        implementation_status=excluded.implementation_status,
                        documented_write_capable=excluded.documented_write_capable,
                        application_read_only=excluded.application_read_only,
                        notes=excluded.notes
                    """,
                    (
                        catalog_id,
                        data["key"],
                        data["tag"],
                        data["documented_address"],
                        data["documented_address_end"],
                        data["wire_address"],
                        data["width"],
                        data["function_code"],
                        data["access"],
                        data["description"],
                        data["category"],
                        data["metric"],
                        data["unit"],
                        data["scale"],
                        data["raw_type"],
                        data["decoder"],
                        data["minimum"],
                        data["default"],
                        data["maximum"],
                        data["implementation_status"],
                        int(bool(data["documented_write_capable"])),
                        int(bool(data["application_read_only"])),
                        data["notes"],
                    ),
                )

            for value_label in VALUE_LABELS:
                definition_row = connection.execute(
                    """
                    SELECT id FROM register_definitions
                    WHERE catalog_version_id=? AND register_key=?
                    """,
                    (catalog_id, value_label.register_key),
                ).fetchone()
                if definition_row is None:
                    continue
                label = value_label.to_dict()
                connection.execute(
                    """
                    INSERT INTO register_value_labels (
                        catalog_version_id, register_definition_id, register_key,
                        raw_value, label, description, model_scope,
                        source_document, source_page, verified
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(catalog_version_id, register_key, raw_value) DO UPDATE SET
                        register_definition_id=excluded.register_definition_id,
                        label=excluded.label,
                        description=excluded.description,
                        model_scope=excluded.model_scope,
                        source_document=excluded.source_document,
                        source_page=excluded.source_page,
                        verified=excluded.verified
                    """,
                    (
                        catalog_id,
                        int(definition_row["id"]),
                        label["register_key"],
                        label["raw_value"],
                        label["label"],
                        label["description"],
                        label["model_scope"],
                        label["source_document"],
                        label["source_page"],
                        int(bool(label["verified"])),
                    ),
                )
            connection.commit()
        self._definition_id_cache.pop(version_key, None)
        self._definition_decoder_cache.pop(version_key, None)
        return version_key

    def record_poll(
        self,
        *,
        compressor_id: int,
        catalog_version: str,
        poll_group: str,
        source: str,
        connection_state: str,
        observations: Iterable[RegisterObservation],
        started_at_utc: str | None = None,
        finished_at_utc: str | None = None,
        error_text: str | None = None,
    ) -> int:
        """Store one completed poll and its register observations atomically."""

        observations = tuple(observations)
        started = _timestamp(started_at_utc)
        finished = _timestamp(finished_at_utc)

        with self._connect() as connection:
            catalog_row = connection.execute(
                "SELECT id FROM catalog_versions WHERE version_key=?",
                (catalog_version,),
            ).fetchone()
            if catalog_row is None:
                raise KeyError(f"Unknown catalog version: {catalog_version}")
            catalog_id = int(catalog_row["id"])

            definition_ids = self._definition_id_cache.get(catalog_version)
            definition_decoders = self._definition_decoder_cache.get(catalog_version)
            if definition_ids is None or definition_decoders is None:
                rows = connection.execute(
                    """
                    SELECT register_key, id, decoder FROM register_definitions
                    WHERE catalog_version_id=?
                    """,
                    (catalog_id,),
                ).fetchall()
                definition_ids = {
                    str(row["register_key"]): int(row["id"])
                    for row in rows
                }
                definition_decoders = {
                    str(row["register_key"]): (
                        str(row["decoder"]) if row["decoder"] is not None else None
                    )
                    for row in rows
                }
                self._definition_id_cache[catalog_version] = definition_ids
                self._definition_decoder_cache[catalog_version] = definition_decoders
            for observation in observations:
                if observation.register_key not in definition_ids:
                    raise KeyError(
                        f"Register {observation.register_key!r} is not in catalog {catalog_version}"
                    )

            counter_metadata = {
                str(row["register_key"]): row
                for row in connection.execute(
                    """SELECT id, register_key, width, unit, raw_type
                        FROM register_definitions
                        WHERE catalog_version_id=?
                          AND category='minute_meters_and_counters'""",
                    (catalog_id,),
                )
            }
            counter_analysis: dict[int, dict[str, Any]] = {}
            valid_counter_values: list[tuple[int, int, sqlite3.Row | None]] = []
            for index, observation in enumerate(observations):
                metadata = counter_metadata.get(observation.register_key)
                if metadata is None:
                    continue
                current_value, invalid_reason = _counter_sample_value(
                    observation, width=int(metadata["width"])
                )
                previous = connection.execute(
                    """SELECT captured_at_utc, decoded_numeric,raw_words_json
                        FROM register_observations
                        WHERE compressor_id=? AND register_definition_id=?
                          AND status='ok' AND decoded_numeric IS NOT NULL
                          AND utc_timestamp_us(captured_at_utc)<=utc_timestamp_us(?)
                        ORDER BY utc_timestamp_us(captured_at_utc) DESC,id DESC LIMIT 1""",
                    (
                        compressor_id,
                        int(metadata["id"]),
                        _timestamp(observation.captured_at_utc or finished),
                    ),
                ).fetchone()
                if current_value is not None:
                    valid_counter_values.append((index, current_value, previous))
                counter_analysis[index] = {
                    "metadata": metadata,
                    "value": current_value,
                    "invalid_reason": invalid_reason,
                    "previous": previous,
                }
            negative_counter_count = sum(
                previous is not None and value < int(previous["decoded_numeric"])
                for _index, value, previous in valid_counter_values
            )
            likely_replacement = (
                poll_group == "counters"
                and len(valid_counter_values) >= 5
                and negative_counter_count >= math.ceil(len(valid_counter_values) * 0.75)
            )

            success_count = sum(observation.status == "ok" for observation in observations)
            error_count = len(observations) - success_count
            poll_cursor = connection.execute(
                """
                INSERT INTO poll_runs (
                    compressor_id, catalog_version_id, started_at_utc,
                    finished_at_utc, poll_group, source, connection_state,
                    request_count, success_count, error_count, error_text
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    compressor_id,
                    catalog_id,
                    started,
                    finished,
                    poll_group,
                    source,
                    connection_state,
                    len(observations),
                    success_count,
                    error_count,
                    error_text,
                ),
            )
            poll_run_id = _require_lastrowid(poll_cursor.lastrowid, entity="poll run")

            for observation_index, observation in enumerate(observations):
                raw_words = list(observation.raw_words)
                register_definition_id = definition_ids[observation.register_key]
                captured_at = _timestamp(observation.captured_at_utc or finished)
                observation_cursor = connection.execute(
                    """
                    INSERT INTO register_observations (
                        poll_run_id, compressor_id, register_definition_id,
                        captured_at_utc, source, raw_word_0, raw_word_1,
                        raw_words_json, decoded_numeric, decoded_text,
                        decoded_json, unit, status, error_code, error_text,
                        response_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        poll_run_id,
                        compressor_id,
                        register_definition_id,
                        captured_at,
                        observation.source or source,
                        raw_words[0] if len(raw_words) > 0 else None,
                        raw_words[1] if len(raw_words) > 1 else None,
                        json.dumps(raw_words),
                        observation.decoded_numeric,
                        observation.decoded_text,
                        json.dumps(observation.decoded_json)
                        if observation.decoded_json is not None
                        else None,
                        observation.unit,
                        observation.status,
                        observation.error_code,
                        observation.error_text,
                        observation.response_ms,
                    ),
                )
                observation_id = _require_lastrowid(
                    observation_cursor.lastrowid, entity="register observation"
                )
                counter = counter_analysis.get(observation_index)
                if counter is not None:
                    self._record_counter_events(
                        connection,
                        compressor_id=compressor_id,
                        poll_run_id=poll_run_id,
                        register_definition_id=int(counter["metadata"]["id"]),
                        source_observation_id=observation_id,
                        captured_at_utc=captured_at,
                        observation=observation,
                        counter=counter,
                        possible_controller_replacement=likely_replacement,
                    )
                decoder = (definition_decoders or {}).get(observation.register_key)
                if decoder not in {"mode_code", "state_code", "sts_state_code", "fault_code"}:
                    continue

                new_value = (
                    json.dumps(observation.decoded_json, sort_keys=True, separators=(",", ":"))
                    if observation.decoded_json is not None else None
                )
                previous = connection.execute(
                    """
                    SELECT e.new_value_json, e.status, e.error_code, e.decoder
                    FROM discrete_state_events e
                    JOIN register_definitions d ON d.id=e.register_definition_id
                    WHERE e.compressor_id=? AND d.register_key=?
                    ORDER BY e.id DESC
                    LIMIT 1
                    """,
                    (compressor_id, observation.register_key),
                ).fetchone()
                if previous is not None and (
                    previous["new_value_json"] == new_value
                    and previous["status"] == observation.status
                    and previous["error_code"] == observation.error_code
                    and previous["decoder"] == decoder
                ):
                    continue

                if previous is None:
                    event_type = "initial"
                elif new_value is None and (
                    previous["status"] != observation.status
                    or previous["error_code"] != observation.error_code
                ):
                    event_type = "quality_change"
                elif previous["new_value_json"] != new_value or previous["decoder"] != decoder:
                    event_type = "value_change"
                else:
                    event_type = "quality_change"
                connection.execute(
                    """
                    INSERT INTO discrete_state_events (
                        source_observation_id, compressor_id, poll_run_id, register_definition_id,
                        catalog_version_id, decoder, captured_at_utc, event_type,
                        previous_value_json, new_value_json, previous_status,
                        previous_error_code, status, error_code, error_text,
                        raw_words_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        observation_id,
                        compressor_id,
                        poll_run_id,
                        register_definition_id,
                        catalog_id,
                        decoder,
                        captured_at,
                        event_type,
                        previous["new_value_json"] if previous is not None else None,
                        new_value,
                        previous["status"] if previous is not None else None,
                        previous["error_code"] if previous is not None else None,
                        observation.status,
                        observation.error_code,
                        observation.error_text,
                        json.dumps(raw_words),
                    ),
                )
            connection.commit()
        return poll_run_id

    @staticmethod
    def _record_counter_events(
        connection: sqlite3.Connection,
        *,
        compressor_id: int,
        poll_run_id: int,
        register_definition_id: int,
        source_observation_id: int,
        captured_at_utc: str,
        observation: RegisterObservation,
        counter: dict[str, Any],
        possible_controller_replacement: bool,
    ) -> None:
        """Persist counter quality and discontinuity events in the poll txn."""

        width = int(counter["metadata"]["width"])
        maximum = (1 << (width * 16)) - 1
        modulus = maximum + 1
        current = counter["value"]
        previous = counter["previous"]
        previous_value = (
            float(previous["decoded_numeric"]) if previous is not None else None
        )
        latest_event = connection.execute(
            """SELECT event_type FROM counter_events
                WHERE compressor_id=? AND register_definition_id=?
                  AND utc_timestamp_us(captured_at_utc)<=utc_timestamp_us(?)
                ORDER BY utc_timestamp_us(captured_at_utc) DESC,id DESC LIMIT 1""",
            (compressor_id, register_definition_id, captured_at_utc),
        ).fetchone()
        common_details: dict[str, Any] = {
            "counter_width_bits": width * 16,
            "range_minimum": 0,
            "range_maximum": maximum,
            "rollover_modulus": modulus,
            "previous_observation_utc": (
                str(previous["captured_at_utc"]) if previous is not None else None
            ),
            "previous_raw_words": (
                json.loads(previous["raw_words_json"])
                if previous is not None and previous["raw_words_json"] is not None
                else None
            ),
            "current_raw_words": list(observation.raw_words),
        }

        def add_event(
            event_type: str,
            *,
            details: dict[str, Any],
            previous_numeric: float | None = previous_value,
            current_numeric: float | None = (
                float(current) if current is not None else None
            ),
            delta_numeric: float | None = None,
        ) -> None:
            connection.execute(
                """INSERT INTO counter_events (
                    source_observation_id, compressor_id, poll_run_id,
                    register_definition_id, captured_at_utc, event_type,
                    previous_value, current_value, delta_value, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    source_observation_id,
                    compressor_id,
                    poll_run_id,
                    register_definition_id,
                    captured_at_utc,
                    event_type,
                    previous_numeric,
                    current_numeric,
                    delta_numeric,
                    json.dumps(details, sort_keys=True, separators=(",", ":")),
                ),
            )

        invalid_reason = counter["invalid_reason"]
        if invalid_reason is not None:
            if latest_event is None or latest_event["event_type"] != "invalid_read":
                add_event(
                    "invalid_read",
                    details={
                        **common_details,
                        "reason": invalid_reason,
                        "status": observation.status,
                        "error_code": observation.error_code,
                        "error_text": observation.error_text,
                        "raw_words": list(observation.raw_words),
                    },
                    current_numeric=None,
                )
            return

        current_value = int(current)
        if latest_event is not None and latest_event["event_type"] == "invalid_read":
            add_event(
                "read_recovered",
                details={**common_details, "recovered_after_invalid_read": True},
            )

        if previous_value is None or current_value >= previous_value:
            return

        delta = float(current_value) - previous_value
        near_rollover = (
            previous_value >= maximum * 0.90
            and current_value <= maximum * 0.10
        )
        if near_rollover:
            event_type = "counter_rollover"
            delta = float(modulus - int(previous_value) + current_value)
            details = {
                **common_details,
                "detection": "previous at or above 90% of range and current at or below 10%",
                "negative_raw_delta_is_not_consumption": True,
            }
        elif possible_controller_replacement:
            event_type = "possible_controller_replacement"
            details = {
                **common_details,
                "detection": "at least 75% of at least five valid tracked counters decreased in one poll",
                "identity_confirmation": "not available from these counter registers; reset and replacement cannot be distinguished",
                "negative_raw_delta_is_not_consumption": True,
            }
        else:
            event_type = "counter_reset"
            details = {
                **common_details,
                "detection": "counter decreased outside the rollover window",
                "negative_raw_delta_is_not_consumption": True,
            }
        add_event(event_type, details=details, delta_numeric=delta)

    def table_counts(self) -> dict[str, int]:
        """Return row counts for operational diagnostics and tests."""

        tables = (
            "schema_metadata",
            "operator_labels",
            "compressors",
            "catalog_versions",
            "register_definitions",
            "register_value_labels",
            "poll_runs",
            "register_observations",
            "telemetry_outbox",
            "delivery_settings",
            "alarm_events",
            "metric_rollups",
            "discrete_state_events",
            "counter_events",
        )
        with self._connect() as connection:
            query = " UNION ALL ".join(
                f"SELECT ? AS table_name, COUNT(*) AS row_count FROM {table}"
                for table in tables
            )
            rows = connection.execute(query, tables).fetchall()
        return {
            str(row["table_name"]): int(row["row_count"])
            for row in rows
        }

    def rollup_numeric_history_before(
        self,
        *,
        compressor_id: int,
        before_utc: str,
        bucket_seconds: int = 3600,
        limit: int = 100,
    ) -> int:
        """Roll up at most ``limit`` closed buckets, atomically with source markers.

        A bucket is marked complete in the same transaction as its aggregate, so
        a restart can safely resume without losing source data or double-counting.
        """

        before_utc = normalize_utc_timestamp(before_utc, field_name="before_utc")
        bucket_seconds = max(60, min(int(bucket_seconds), 86_400))
        limit = max(1, min(int(limit), 1000))
        candidate_scan_limit = min(100_000, max(limit * 500, limit))
        bucket_expr = "strftime('%Y-%m-%dT%H:%M:%SZ', datetime((CAST(strftime('%s', captured_at_utc) AS INTEGER) / ?) * ?, 'unixepoch'))"
        with self._connect() as connection:
            candidates = connection.execute(
                f"""WITH pending_candidates AS (
                    SELECT register_definition_id, {bucket_expr} AS bucket_start_utc
                    FROM register_observations
                    WHERE compressor_id=? AND decoded_numeric IS NOT NULL
                      AND rollup_complete=0 AND utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?)
                      AND register_definition_id NOT IN (
                        SELECT id FROM register_definitions
                        WHERE category='minute_meters_and_counters'
                      )
                      AND utc_timestamp_us({bucket_expr}) + (? * 1000000) <= utc_timestamp_us(?)
                      AND NOT EXISTS (
                        SELECT 1 FROM metric_rollups r
                        WHERE r.compressor_id=register_observations.compressor_id
                          AND r.register_definition_id=register_observations.register_definition_id
                          AND r.bucket_start_utc={bucket_expr}
                          AND r.bucket_seconds=?
                      )
                    ORDER BY utc_timestamp_us(captured_at_utc),id LIMIT ?
                )
                SELECT register_definition_id,bucket_start_utc
                FROM pending_candidates
                GROUP BY register_definition_id,bucket_start_utc
                ORDER BY bucket_start_utc,register_definition_id LIMIT ?""",
                (bucket_seconds, bucket_seconds, compressor_id, before_utc,
                 bucket_seconds, bucket_seconds, bucket_seconds, before_utc,
                 bucket_seconds, bucket_seconds, bucket_seconds,
                 candidate_scan_limit, limit),
            ).fetchall()
            for candidate in candidates:
                register_id = int(candidate["register_definition_id"])
                bucket_start = str(candidate["bucket_start_utc"])
                stats = connection.execute(
                    f"""SELECT COUNT(*) AS sample_count,
                               (SELECT decoded_numeric FROM register_observations
                                WHERE compressor_id=? AND register_definition_id=?
                                  AND rollup_complete=0 AND decoded_numeric IS NOT NULL
                                  AND {bucket_expr}=? ORDER BY utc_timestamp_us(captured_at_utc),id LIMIT 1) AS first_numeric,
                               MIN(decoded_numeric) AS minimum_numeric,
                               AVG(decoded_numeric) AS average_numeric,
                               MAX(decoded_numeric) AS maximum_numeric,
                               (SELECT decoded_numeric FROM register_observations
                                WHERE compressor_id=? AND register_definition_id=?
                                  AND rollup_complete=0 AND decoded_numeric IS NOT NULL
                                  AND {bucket_expr}=? ORDER BY utc_timestamp_us(captured_at_utc) DESC,id DESC LIMIT 1) AS last_numeric
                        FROM register_observations
                        WHERE compressor_id=? AND register_definition_id=?
                          AND rollup_complete=0 AND decoded_numeric IS NOT NULL
                          AND {bucket_expr}=? AND utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?)""",
                    (compressor_id, register_id, bucket_seconds, bucket_seconds, bucket_start,
                     compressor_id, register_id, bucket_seconds, bucket_seconds, bucket_start,
                     compressor_id, register_id, bucket_seconds, bucket_seconds, bucket_start, before_utc),
                ).fetchone()
                if stats is None or int(stats["sample_count"]) == 0:
                    continue
                connection.execute(
                    """INSERT INTO metric_rollups (
                        compressor_id, register_definition_id, bucket_start_utc,
                        bucket_seconds, sample_count, first_numeric, minimum_numeric,
                        average_numeric, maximum_numeric, last_numeric
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (compressor_id, register_id, bucket_start, bucket_seconds,
                     int(stats["sample_count"]), stats["first_numeric"], stats["minimum_numeric"],
                     stats["average_numeric"], stats["maximum_numeric"], stats["last_numeric"]),
                )
                connection.execute(
                    f"""UPDATE register_observations SET rollup_complete=1
                        WHERE compressor_id=? AND register_definition_id=?
                          AND rollup_complete=0 AND decoded_numeric IS NOT NULL
                          AND {bucket_expr}=? AND utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?)""",
                    (compressor_id, register_id, bucket_seconds, bucket_seconds,
                     bucket_start, before_utc),
                )
            connection.commit()
        return len(candidates)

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
        """Queue one selected record for reliable remote export.

        ``event_id`` is the idempotency key. Replaying the same event is safe
        and returns the existing outbox row instead of creating a duplicate.
        """

        stored = _timestamp(stored_at_utc)
        queued = utc_now()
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
                 _timestamp(captured_at_utc), stored, queued),
            )
            row = connection.execute(
                "SELECT id FROM telemetry_outbox WHERE event_id=?", (event_id,)
            ).fetchone()
            connection.commit()
        assert row is not None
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
        """Record send/acknowledgement timestamps for an outbox event."""

        if status not in {"pending", "sent", "acknowledged", "failed"}:
            raise ValueError(f"Unsupported export status: {status}")
        sent_at = normalize_utc_timestamp(sent_at_utc, field_name="sent_at_utc") if sent_at_utc is not None else None
        acknowledged_at = (
            normalize_utc_timestamp(acknowledged_at_utc, field_name="acknowledged_at_utc")
            if acknowledged_at_utc is not None else None
        )
        next_attempt_at = (
            normalize_utc_timestamp(next_attempt_at_utc, field_name="next_attempt_at_utc")
            if next_attempt_at_utc is not None else None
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
                (status, sent_at, acknowledged_at, utc_now(), error,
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
        """Return queued envelopes and failed rows whose retry time is due."""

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
                (utc_now(), max(1, min(int(limit), 500))),
            ).fetchall()
        return [dict(row) for row in rows]

    def export_summary(self) -> dict[str, int]:
        """Return delivery queue counts without exposing payloads or secrets."""

        with self._connect() as connection:
            rows = connection.execute(
                "SELECT status, COUNT(*) AS count FROM telemetry_outbox GROUP BY status"
            ).fetchall()
        summary = {"total": 0, "pending": 0, "failed": 0, "sent": 0, "acknowledged": 0}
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
        """Delete a bounded batch of old acknowledged outbox payloads only."""

        before_utc = normalize_utc_timestamp(before_utc, field_name="before_utc")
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
                (compressor_id, _timestamp(before_utc), limit),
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
        """Persist non-secret delivery settings in the local SQLite database."""

        now = utc_now()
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

    def latest_observations(
        self,
        *,
        compressor_id: int,
        register_key: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return recent observations for local dashboard/history consumers."""

        query = """
            SELECT o.*, d.register_key, d.tag, d.description, d.metric
            FROM register_observations o
            JOIN register_definitions d ON d.id=o.register_definition_id
            WHERE o.compressor_id=?
        """
        params: list[Any] = [compressor_id]
        if register_key is not None:
            query += " AND d.register_key=?"
            params.append(register_key)
        query += " ORDER BY utc_timestamp_us(o.captured_at_utc) DESC LIMIT ?"
        params.append(max(1, min(limit, 10_000)))
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        results = [dict(row) for row in rows]
        for row in results:
            row["captured_at_utc"] = normalize_utc_timestamp(
                row["captured_at_utc"], field_name="captured_at_utc"
            )
        return results

    def history_observations(
        self,
        *,
        compressor_id: int,
        register_key: str | None = None,
        limit: int = 500,
        start_utc: str | None = None,
        end_utc: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return recent samples or bounded, time-bucketed range history."""

        if (start_utc is None) != (end_utc is None):
            raise ValueError("Both start_utc and end_utc are required for range history")

        if start_utc is not None and end_utc is not None:
            start = _parse_utc_timestamp(start_utc, field_name="start_utc")
            end = _parse_utc_timestamp(end_utc, field_name="end_utc")
            if end <= start:
                raise ValueError("end_utc must be later than start_utc")

            limit = max(2, min(int(limit), 5_000))
            duration_seconds = (end - start).total_seconds()
            bucket_seconds = max(1, math.ceil((duration_seconds + 2) / limit))
            start_iso = _format_utc_timestamp(start)
            end_iso = _format_utc_timestamp(end)
            start_epoch = int(start.timestamp())
            indexed_start = datetime.fromtimestamp(
                start_epoch - 15 * 60 * 60, timezone.utc
            ).isoformat(timespec="seconds").replace("+00:00", "Z")
            indexed_end = datetime.fromtimestamp(
                int(end.timestamp()) + 15 * 60 * 60, timezone.utc
            ).isoformat(timespec="seconds").replace("+00:00", "Z")
            end_epoch = int(end.timestamp())

            if register_key:
                with self._connect() as connection:
                    is_counter = connection.execute(
                        """SELECT 1 FROM register_definitions
                            WHERE register_key=?
                              AND category='minute_meters_and_counters'
                            LIMIT 1""",
                        (register_key,),
                    ).fetchone() is not None
                    if is_counter:
                        counter_query = """WITH selected AS (
                            SELECT *,CAST((CAST(strftime('%s',captured_at_utc) AS INTEGER)-?)/?
                                         AS INTEGER) AS bucket_index
                            FROM (
                                SELECT o.id,o.captured_at_utc,o.decoded_numeric,
                                       1 AS represented_count,
                                       o.captured_at_utc AS source_start_utc,
                                       o.captured_at_utc AS source_end_utc,
                                       0 AS source_resolution_seconds,
                                       0 AS contains_rollup,
                                       'counter_last_sample' AS source,
                                       'last_sample' AS point_time_semantics
                                FROM register_observations o
                                JOIN register_definitions d ON d.id=o.register_definition_id
                                WHERE o.compressor_id=? AND d.register_key=?
                                  AND o.status='ok' AND o.decoded_numeric IS NOT NULL
                                  AND o.captured_at_utc>=? AND o.captured_at_utc<?
                                  AND utc_timestamp_us(o.captured_at_utc)>=utc_timestamp_us(?)
                                  AND utc_timestamp_us(o.captured_at_utc)<utc_timestamp_us(?)
                                  AND (o.rollup_complete=0 OR NOT EXISTS (
                                    SELECT 1 FROM metric_rollups existing
                                    WHERE existing.compressor_id=o.compressor_id
                                      AND existing.register_definition_id=o.register_definition_id
                                      AND existing.bucket_start_utc=strftime(
                                        '%Y-%m-%dT%H:%M:%SZ',datetime(
                                          (CAST(strftime('%s',o.captured_at_utc) AS INTEGER)/3600)*3600,
                                          'unixepoch'))
                                      AND existing.bucket_seconds=3600
                                  ))
                                UNION ALL
                                SELECT -r.id AS id,
                                       r.bucket_start_utc AS captured_at_utc,
                                       r.last_numeric AS decoded_numeric,
                                       r.sample_count AS represented_count,
                                       r.bucket_start_utc AS source_start_utc,
                                       strftime('%Y-%m-%dT%H:%M:%SZ',
                                         CAST(strftime('%s',r.bucket_start_utc) AS INTEGER)
                                         + r.bucket_seconds,'unixepoch') AS source_end_utc,
                                       r.bucket_seconds AS source_resolution_seconds,
                                       1 AS contains_rollup,
                                       'legacy_counter_rollup' AS source,
                                       'interval_last_sample' AS point_time_semantics
                                FROM metric_rollups r
                                JOIN register_definitions d ON d.id=r.register_definition_id
                                WHERE r.compressor_id=? AND d.register_key=?
                                  AND r.last_numeric IS NOT NULL
                                  AND r.bucket_start_utc<?
                                  AND strftime('%Y-%m-%dT%H:%M:%SZ',
                                    CAST(strftime('%s',r.bucket_start_utc) AS INTEGER)
                                    + r.bucket_seconds,'unixepoch')>?
                            ) source_points
                            WHERE captured_at_utc>=? AND captured_at_utc<?
                              AND utc_timestamp_us(captured_at_utc)>=utc_timestamp_us(?)
                              AND utc_timestamp_us(captured_at_utc)<utc_timestamp_us(?)
                        ), ranked AS (
                            SELECT *,SUM(represented_count) OVER (
                                       PARTITION BY bucket_index) AS sample_count,
                                   COUNT(*) OVER (
                                       PARTITION BY bucket_index) AS source_point_count,
                                   MIN(source_start_utc) OVER (
                                       PARTITION BY bucket_index) AS represented_start_utc,
                                   MAX(source_end_utc) OVER (
                                       PARTITION BY bucket_index) AS represented_end_utc,
                                   ROW_NUMBER() OVER (
                                       PARTITION BY bucket_index
                                       ORDER BY utc_timestamp_us(captured_at_utc) DESC,id DESC
                                   ) AS bucket_row
                            FROM selected
                        )
                        SELECT captured_at_utc,decoded_numeric,
                               decoded_numeric AS minimum_numeric,
                               decoded_numeric AS maximum_numeric,
                               sample_count,source_point_count,
                               ? AS bucket_seconds,
                               represented_start_utc AS source_start_utc,
                               represented_end_utc AS source_end_utc,
                               source_resolution_seconds,contains_rollup,source,
                               point_time_semantics AS time_semantics
                        FROM ranked WHERE bucket_row=1
                        ORDER BY utc_timestamp_us(captured_at_utc),id LIMIT ?"""
                        rows = connection.execute(
                            counter_query,
                            (
                                start_epoch, bucket_seconds, compressor_id, register_key,
                                indexed_start, indexed_end, start_iso, end_iso,
                                compressor_id, register_key, end_iso, start_iso,
                                indexed_start, indexed_end, start_iso, end_iso,
                                bucket_seconds, limit,
                            ),
                        ).fetchall()
                        return [dict(row) for row in rows]

            query = """
                WITH history_points AS (
                    SELECT
                        o.captured_at_utc,
                        o.decoded_numeric,
                        1 AS represented_count,
                        o.decoded_numeric AS minimum_numeric,
                        o.decoded_numeric AS maximum_numeric,
                        o.captured_at_utc AS source_start_utc,
                        o.captured_at_utc AS source_end_utc,
                        0 AS source_resolution_seconds,
                        0 AS contains_rollup,
                        o.compressor_id,
                        o.register_definition_id
                    FROM register_observations o
                    WHERE o.compressor_id=?
                      AND o.decoded_numeric IS NOT NULL
                      AND (o.rollup_complete=0 OR NOT EXISTS (
                        SELECT 1 FROM metric_rollups r
                        WHERE r.compressor_id=o.compressor_id
                          AND r.register_definition_id=o.register_definition_id
                          AND r.bucket_start_utc=strftime(
                            '%Y-%m-%dT%H:%M:%SZ', datetime(
                              (CAST(strftime('%s',o.captured_at_utc) AS INTEGER)/3600)*3600,
                              'unixepoch'))
                          AND r.bucket_seconds=3600
                      ))
                    UNION ALL
                    SELECT
                        r.bucket_start_utc AS captured_at_utc,
                        r.average_numeric AS decoded_numeric,
                        r.sample_count AS represented_count,
                        r.minimum_numeric,
                        r.maximum_numeric,
                        r.bucket_start_utc AS source_start_utc,
                        strftime(
                            '%Y-%m-%dT%H:%M:%SZ',
                            CAST(strftime('%s', r.bucket_start_utc) AS INTEGER) + r.bucket_seconds,
                            'unixepoch'
                        ) AS source_end_utc,
                        r.bucket_seconds AS source_resolution_seconds,
                        1 AS contains_rollup,
                        r.compressor_id,
                        r.register_definition_id
                    FROM metric_rollups r
                    WHERE r.compressor_id=?
                      AND r.average_numeric IS NOT NULL
                ), selected_points AS (
                    SELECT
                        h.captured_at_utc,
                        h.decoded_numeric,
                        h.represented_count,
                        h.minimum_numeric,
                        h.maximum_numeric,
                        h.source_start_utc,
                        h.source_end_utc,
                        h.source_resolution_seconds,
                        h.contains_rollup,
                        h.register_definition_id
                    FROM history_points h
                    JOIN register_definitions d ON d.id=h.register_definition_id
                    WHERE h.captured_at_utc >= ?
                      AND h.captured_at_utc < ?
                      AND utc_timestamp_us(h.captured_at_utc) >= utc_timestamp_us(?)
                      AND utc_timestamp_us(h.captured_at_utc) < utc_timestamp_us(?)
                      AND (? IS NULL OR d.register_key=?)
                ), bucketed AS (
                    SELECT
                        CAST(
                            (CAST(strftime('%s', captured_at_utc) AS INTEGER) - ?) / ?
                            AS INTEGER
                        ) AS bucket_index,
                        decoded_numeric,
                        represented_count,
                        minimum_numeric,
                        maximum_numeric,
                        source_start_utc,
                        source_end_utc,
                        source_resolution_seconds,
                        contains_rollup
                    FROM selected_points
                )
                SELECT
                    CASE WHEN bucket_index=0 THEN ? ELSE strftime(
                        '%Y-%m-%dT%H:%M:%SZ',
                        ? + bucket_index * ?,
                        'unixepoch'
                    ) END AS bucket_start_utc,
                    CASE WHEN (? + (bucket_index + 1) * ?) >= ? THEN ? ELSE
                        strftime(
                            '%Y-%m-%dT%H:%M:%SZ',
                            ? + (bucket_index + 1) * ?,
                            'unixepoch'
                        )
                    END AS bucket_end_utc,
                    SUM(decoded_numeric * represented_count)
                        / SUM(represented_count) AS decoded_numeric,
                    MIN(minimum_numeric) AS minimum_numeric,
                    MAX(maximum_numeric) AS maximum_numeric,
                    SUM(represented_count) AS sample_count,
                    COUNT(*) AS source_point_count,
                    ? AS bucket_seconds,
                    MIN(source_start_utc) AS source_start_utc,
                    MAX(source_end_utc) AS source_end_utc,
                    MAX(source_resolution_seconds) AS source_resolution_seconds,
                    MAX(contains_rollup) AS contains_rollup,
                    'range_bucket' AS source
                FROM bucketed
                GROUP BY bucket_index
                ORDER BY bucket_index
                LIMIT ?
            """
            params: list[Any] = [
                compressor_id,
                compressor_id,
                indexed_start,
                indexed_end,
                start_iso,
                end_iso,
                register_key,
                register_key,
                start_epoch,
                bucket_seconds,
                start_iso,
                start_epoch,
                bucket_seconds,
                start_epoch,
                bucket_seconds,
                end_epoch,
                end_iso,
                start_epoch,
                bucket_seconds,
                bucket_seconds,
                limit,
            ]
            with self._connect() as connection:
                rows = connection.execute(query, params).fetchall()
            results = [dict(row) for row in rows]
            for row in results:
                source_start = _parse_utc_timestamp(
                    str(row["source_start_utc"]), field_name="source_start_utc"
                )
                source_end = _parse_utc_timestamp(
                    str(row["source_end_utc"]), field_name="source_end_utc"
                )
                has_interval_average = (
                    bool(row["contains_rollup"])
                    or int(row["source_point_count"]) > 1
                )
                timestamp = (
                    source_start + (source_end - source_start) / 2
                    if has_interval_average else source_start
                )
                row["captured_at_utc"] = _format_utc_timestamp(timestamp)
                row["source_start_utc"] = _format_utc_timestamp(source_start)
                row["source_end_utc"] = _format_utc_timestamp(source_end)
                row["time_semantics"] = (
                    "interval_average" if has_interval_average else "sample"
                )
            return results

        query = """
            SELECT h.*, d.register_key, d.tag, d.description, d.metric
            FROM (
                SELECT
                    o.id, o.poll_run_id, o.compressor_id,
                    o.register_definition_id, o.captured_at_utc, o.source,
                    o.raw_word_0, o.raw_word_1, o.raw_words_json,
                    o.decoded_numeric, o.decoded_text, o.decoded_json,
                    o.unit, o.status, o.error_code, o.error_text,
                    o.response_ms
                FROM register_observations o
                WHERE o.compressor_id=? AND (o.rollup_complete=0 OR NOT EXISTS (
                    SELECT 1 FROM metric_rollups r
                    WHERE r.compressor_id=o.compressor_id
                      AND r.register_definition_id=o.register_definition_id
                      AND r.bucket_start_utc=strftime(
                        '%Y-%m-%dT%H:%M:%SZ', datetime(
                          (CAST(strftime('%s',o.captured_at_utc) AS INTEGER)/3600)*3600,
                          'unixepoch'))
                      AND r.bucket_seconds=3600
                ))
                UNION ALL
                SELECT
                    NULL AS id, NULL AS poll_run_id, r.compressor_id,
                    r.register_definition_id, r.bucket_start_utc,
                    'rollup' AS source, NULL AS raw_word_0,
                    NULL AS raw_word_1, NULL AS raw_words_json,
                    r.average_numeric AS decoded_numeric,
                    NULL AS decoded_text, NULL AS decoded_json,
                    NULL AS unit, 'ok' AS status, NULL AS error_code,
                    NULL AS error_text, NULL AS response_ms
                FROM metric_rollups r
                WHERE r.compressor_id=?
            ) h
            JOIN register_definitions d ON d.id=h.register_definition_id
            WHERE h.decoded_numeric IS NOT NULL
        """
        params: list[Any] = [compressor_id, compressor_id]
        if register_key is not None:
            query += " AND d.register_key=?"
            params.append(register_key)
        query += " ORDER BY utc_timestamp_us(h.captured_at_utc) DESC LIMIT ?"
        params.append(max(1, min(limit, 10_000)))
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        results = [dict(row) for row in rows]
        for row in results:
            row["captured_at_utc"] = normalize_utc_timestamp(
                row["captured_at_utc"], field_name="captured_at_utc"
            )
            if row.get("bucket_start_utc"):
                row["bucket_start_utc"] = normalize_utc_timestamp(
                    row["bucket_start_utc"], field_name="bucket_start_utc"
                )
        return results

    def history_offline_intervals(
        self,
        *,
        compressor_id: int,
        register_key: str,
        start_utc: str,
        end_utc: str,
    ) -> list[dict[str, str]]:
        """Return offline poll windows for poll groups that record this point."""

        start_utc = normalize_utc_timestamp(start_utc, field_name="start_utc")
        end_utc = normalize_utc_timestamp(end_utc, field_name="end_utc")
        if _parse_utc_timestamp(end_utc, field_name="end_utc") <= _parse_utc_timestamp(
            start_utc, field_name="start_utc"
        ):
            raise ValueError("end_utc must be later than start_utc")

        query = """
            SELECT p.started_at_utc, p.finished_at_utc, p.poll_group
            FROM poll_runs p
            WHERE p.compressor_id=?
              AND p.connection_state='offline'
              AND utc_timestamp_us(p.started_at_utc) < utc_timestamp_us(?)
              AND utc_timestamp_us(p.finished_at_utc) >= utc_timestamp_us(?)
              AND p.poll_group IN (
                  SELECT DISTINCT source_poll.poll_group
                  FROM register_observations o
                  JOIN poll_runs source_poll ON source_poll.id=o.poll_run_id
                  JOIN register_definitions d ON d.id=o.register_definition_id
                  WHERE o.compressor_id=? AND d.register_key=?
              )
            ORDER BY utc_timestamp_us(p.started_at_utc), utc_timestamp_us(p.finished_at_utc)
            LIMIT 5000
        """
        with self._connect() as connection:
            rows = connection.execute(
                query, (compressor_id, end_utc, start_utc, compressor_id, register_key)
            ).fetchall()
        results = [dict(row) for row in rows]
        for row in results:
            for key in ("started_at_utc", "finished_at_utc"):
                if row[key] is not None:
                    row[key] = normalize_utc_timestamp(row[key], field_name=key)
        return results

    def counter_history_events(
        self,
        *,
        compressor_id: int,
        start_utc: str,
        end_utc: str,
        register_key: str | None = None,
        limit: int = 5_000,
    ) -> list[dict[str, Any]]:
        """Return retained counter anomalies and invalid-read transitions."""

        start = _parse_utc_timestamp(start_utc, field_name="start_utc")
        end = _parse_utc_timestamp(end_utc, field_name="end_utc")
        if end <= start:
            raise ValueError("end_utc must be later than start_utc")
        start_iso = _format_utc_timestamp(start)
        end_iso = _format_utc_timestamp(end)
        limit = max(1, min(int(limit), 5_000))
        query = """SELECT e.id,e.source_observation_id,e.captured_at_utc,e.event_type,
                          e.previous_value,e.current_value,e.delta_value,e.details_json,
                          d.register_key,d.description,d.unit
                   FROM counter_events e
                   JOIN register_definitions d ON d.id=e.register_definition_id
                   WHERE e.compressor_id=?
                     AND utc_timestamp_us(e.captured_at_utc)>=utc_timestamp_us(?)
                     AND utc_timestamp_us(e.captured_at_utc)<utc_timestamp_us(?)"""
        params: list[Any] = [compressor_id, start_iso, end_iso]
        if register_key:
            query += " AND d.register_key=?"
            params.append(register_key)
        query += " ORDER BY utc_timestamp_us(e.captured_at_utc),e.id LIMIT ?"
        params.append(limit + 1)
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        events = [dict(row) for row in rows]
        for event in events:
            event["captured_at_utc"] = normalize_utc_timestamp(
                event["captured_at_utc"], field_name="captured_at_utc"
            )
            event["details"] = json.loads(event.pop("details_json"))
        return events

    def discrete_history_events(
        self,
        *,
        compressor_id: int,
        start_utc: str,
        end_utc: str,
        register_key: str | None = None,
        limit: int = 5_000,
    ) -> list[dict[str, Any]]:
        """Return retained state/mode/fault transitions with one overflow row."""

        start = _parse_utc_timestamp(start_utc, field_name="start_utc")
        end = _parse_utc_timestamp(end_utc, field_name="end_utc")
        if end <= start:
            raise ValueError("end_utc must be later than start_utc")
        start_iso = _format_utc_timestamp(start)
        end_iso = _format_utc_timestamp(end)
        limit = max(1, min(int(limit), 5_000))
        query = """
            SELECT e.id, e.captured_at_utc, e.event_type, e.decoder,
                   e.previous_value_json, e.new_value_json,
                   e.previous_status, e.previous_error_code,
                   e.status, e.error_code, e.error_text, e.raw_words_json,
                   d.register_key, d.tag, d.description, c.version_key AS catalog_version
            FROM discrete_state_events e
            JOIN register_definitions d ON d.id=e.register_definition_id
            JOIN catalog_versions c ON c.id=e.catalog_version_id
            WHERE e.compressor_id=?
              AND utc_timestamp_us(e.captured_at_utc) >= utc_timestamp_us(?)
              AND utc_timestamp_us(e.captured_at_utc) < utc_timestamp_us(?)
        """
        params: list[Any] = [compressor_id, start_iso, end_iso]
        if register_key:
            query += " AND d.register_key=?"
            params.append(register_key)
        query += " ORDER BY utc_timestamp_us(e.captured_at_utc) DESC, e.id DESC LIMIT ?"
        params.append(limit + 1)
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        events = [dict(row) for row in rows]
        for event in events:
            event["captured_at_utc"] = normalize_utc_timestamp(
                event["captured_at_utc"], field_name="captured_at_utc"
            )
            for column in ("previous_value_json", "new_value_json", "raw_words_json"):
                value_column = column.removesuffix("_json")
                event[value_column] = (
                    json.loads(event[column]) if event[column] is not None else None
                )
            del event["previous_value_json"]
            del event["new_value_json"]
            del event["raw_words_json"]
        return list(reversed(events))

    def history_counts(self, *, compressor_id: int) -> dict[str, int]:
        """Return numeric observation counts by register for trend selection."""

        query = """
            SELECT register_key, SUM(sample_count) AS sample_count
            FROM (
                SELECT d.register_key, COUNT(*) AS sample_count
                FROM register_observations o
                JOIN register_definitions d ON d.id=o.register_definition_id
                WHERE o.compressor_id=? AND o.decoded_numeric IS NOT NULL
                  AND (o.rollup_complete=0 OR NOT EXISTS (
                    SELECT 1 FROM metric_rollups r
                    WHERE r.compressor_id=o.compressor_id
                      AND r.register_definition_id=o.register_definition_id
                      AND r.bucket_start_utc=strftime(
                        '%Y-%m-%dT%H:%M:%SZ', datetime(
                          (CAST(strftime('%s',o.captured_at_utc) AS INTEGER)/3600)*3600,
                          'unixepoch'))
                      AND r.bucket_seconds=3600
                  ))
                GROUP BY d.register_key
                UNION ALL
                SELECT d.register_key, SUM(r.sample_count) AS sample_count
                FROM metric_rollups r
                JOIN register_definitions d ON d.id=r.register_definition_id
                WHERE r.compressor_id=?
                GROUP BY d.register_key
            )
            GROUP BY register_key
        """
        with self._connect() as connection:
            rows = connection.execute(query, (compressor_id, compressor_id)).fetchall()
        return {str(row["register_key"]): int(row["sample_count"]) for row in rows}

    def lookup_value_label(self, *, register_key: str, raw_value: int) -> dict[str, Any] | None:
        """Return the current catalog label for a raw enum/state value."""

        query = """
            SELECT l.register_key, l.raw_value, l.label, l.description,
                   l.model_scope, l.source_document, l.source_page, l.verified
            FROM register_value_labels l
            JOIN catalog_versions v ON v.id=l.catalog_version_id
            WHERE l.register_key=? AND l.raw_value=?
            ORDER BY v.id DESC
            LIMIT 1
        """
        with self._connect() as connection:
            row = connection.execute(query, (register_key, int(raw_value))).fetchone()
        return dict(row) if row is not None else None

    def value_labels_for_register(self, *, register_key: str) -> list[dict[str, Any]]:
        """Return all current catalog labels for a register."""

        query = """
            SELECT l.register_key, l.raw_value, l.label, l.description,
                   l.model_scope, l.source_document, l.source_page, l.verified
            FROM register_value_labels l
            JOIN catalog_versions v ON v.id=l.catalog_version_id
            WHERE l.register_key=?
              AND v.id=(SELECT MAX(id) FROM catalog_versions)
            ORDER BY l.raw_value
        """
        with self._connect() as connection:
            rows = connection.execute(query, (register_key,)).fetchall()
        return [dict(row) for row in rows]

    def purge_history_before(
        self,
        *,
        compressor_id: int,
        before_utc: str,
        raw_before_utc: str | None = None,
        limit: int = 5000,
    ) -> int:
        """Delete at most ``limit`` rows from each expired history table."""

        before_utc = normalize_utc_timestamp(before_utc, field_name="before_utc")
        raw_cutoff = normalize_utc_timestamp(
            raw_before_utc or before_utc, field_name="raw_before_utc"
        )
        limit = max(1, min(int(limit), 50_000))

        with self._connect() as connection:
            observation_cursor = connection.execute(
                """
                DELETE FROM register_observations
                WHERE id IN (SELECT id FROM register_observations
                WHERE compressor_id=? AND utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?)
                  AND (decoded_numeric IS NULL OR rollup_complete=1 OR utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?))
                  AND NOT EXISTS (
                      SELECT 1 FROM telemetry_outbox e
                      WHERE e.observation_id=register_observations.id
                  ) ORDER BY utc_timestamp_us(captured_at_utc),id LIMIT ?)
                """,
                (compressor_id, raw_cutoff, before_utc, limit),
            )
            rollup_cursor = connection.execute(
                """DELETE FROM metric_rollups WHERE id IN (
                    SELECT id FROM metric_rollups WHERE compressor_id=? AND utc_timestamp_us(bucket_start_utc) < utc_timestamp_us(?)
                    ORDER BY utc_timestamp_us(bucket_start_utc),id LIMIT ?)""",
                (compressor_id, before_utc, limit),
            )
            discrete_cursor = connection.execute(
                """DELETE FROM discrete_state_events WHERE id IN (
                    SELECT id FROM discrete_state_events WHERE compressor_id=? AND utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?)
                    ORDER BY utc_timestamp_us(captured_at_utc),id LIMIT ?)""",
                (compressor_id, before_utc, limit),
            )
            counter_event_cursor = connection.execute(
                """DELETE FROM counter_events WHERE id IN (
                    SELECT id FROM counter_events
                    WHERE compressor_id=? AND utc_timestamp_us(captured_at_utc) < utc_timestamp_us(?)
                    ORDER BY utc_timestamp_us(captured_at_utc),id LIMIT ?)""",
                (compressor_id, before_utc, limit),
            )
            poll_cursor = connection.execute(
                """
                DELETE FROM poll_runs
                WHERE id IN (SELECT p.id FROM poll_runs p WHERE p.compressor_id=? AND p.finished_at_utc < ?
                  AND NOT EXISTS (
                      SELECT 1 FROM register_observations o
                      WHERE o.poll_run_id=p.id
                  ) ORDER BY p.finished_at_utc,p.id LIMIT ?)
                """,
                (compressor_id, raw_cutoff, limit),
            )
            connection.commit()
            return sum(
                max(0, int(cursor.rowcount))
                for cursor in (
                    observation_cursor, rollup_cursor, discrete_cursor,
                    counter_event_cursor, poll_cursor,
                )
            )

    def purge_all_history(self, *, compressor_id: int) -> int:
        """Delete all local history and queued exports for one compressor."""

        with self._connect() as connection:
            cursors = [
                connection.execute(
                    "DELETE FROM telemetry_outbox WHERE compressor_id=?",
                    (compressor_id,),
                ),
                connection.execute(
                    "DELETE FROM metric_rollups WHERE compressor_id=?",
                    (compressor_id,),
                ),
                connection.execute(
                    "DELETE FROM discrete_state_events WHERE compressor_id=?",
                    (compressor_id,),
                ),
                connection.execute(
                    "DELETE FROM counter_events WHERE compressor_id=?",
                    (compressor_id,),
                ),
                connection.execute(
                    "DELETE FROM alarm_events WHERE compressor_id=?",
                    (compressor_id,),
                ),
                connection.execute(
                    "DELETE FROM register_observations WHERE compressor_id=?",
                    (compressor_id,),
                ),
                connection.execute(
                    "DELETE FROM poll_runs WHERE compressor_id=?",
                    (compressor_id,),
                ),
            ]
            connection.commit()
            return sum(max(0, int(cursor.rowcount)) for cursor in cursors)


__all__ = [
    "DEFAULT_DATABASE_PATH",
    "RegisterObservation",
    "SullairDatabase",
    "SCHEMA_VERSION",
    "utc_now",
]
