"""Authoritative SQLite schema and additive migration path.

The caller supplies the configured connection, so schema upgrades use the same
SQLite functions and pragmas as the rest of storage. DDL, compatibility
migrations, and their version marker stay together for review and recovery.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any


# This key records the application schema revision in ``schema_metadata``.
# Existing databases are still inspected for individual columns so interrupted
# or older upgrades can be resumed safely.
SCHEMA_VERSION = 9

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

CREATE TABLE IF NOT EXISTS collection_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS register_collection_settings (
    register_key TEXT PRIMARY KEY,
    settings_json TEXT NOT NULL,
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

def initialize_schema(connection: sqlite3.Connection) -> None:
    """Create current tables and apply idempotent upgrades on one connection.

    The connection must come from ``SullairDatabase._connect`` because the
    discrete-history backfill orders old timestamp formats with its registered
    UTC function. The caller configures WAL/synchronous mode before this runs.
    """

    connection.executescript(SCHEMA_SQL)

    # Add columns only when absent; this also makes a partially applied upgrade
    # safe to retry after the process exits before recording the schema version.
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
    _backfill_discrete_history(connection)
    connection.commit()


def _backfill_discrete_history(connection: sqlite3.Connection) -> None:
    """Backfill retained discrete readings once, then persist a completion marker.

    The marker is written only after the complete scan. If the transaction is
    interrupted, it rolls back the inserted events and the next startup retries.
    """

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
        WHERE d.decoder IN (
            'bitfield', 'mode_code', 'language', 'pressure_units',
            'temperature_units', 'mode_set', 'state_code', 'sts_state_code',
            'fault_code', 'packed_ymd', 'ascii_text', 'sullair_part_number'
        )
        ORDER BY utc_timestamp_us(o.captured_at_utc), o.id
        """
    )
    # Keep the latest event state across fetch batches so transitions at a
    # 5,000-row boundary are detected just like adjacent rows in one batch.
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
    # Mark completion last; INSERT OR IGNORE also protects the source-observation
    # uniqueness invariant if a database was partially upgraded by older code.
    connection.execute(
        "INSERT INTO schema_metadata(key, value) VALUES ('discrete_history_backfill_v1', 'complete')"
    )
