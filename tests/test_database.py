from contextlib import contextmanager
import sqlite3
import shutil
import time
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
import uuid

from sullairlink.registers.catalog import get_register
from sullairlink.storage.database import (
    RegisterObservation,
    SullairDatabase,
    _require_lastrowid,
    normalize_utc_timestamp,
)


class DatabaseTests(unittest.TestCase):
    def test_inserted_row_id_guard_handles_absent_and_present_ids(self):
        with self.assertRaisesRegex(RuntimeError, "inserted test row id"):
            _require_lastrowid(None, entity="test")
        self.assertEqual(_require_lastrowid(42, entity="test"), 42)

    def test_timestamp_normalization_requires_offset_and_preserves_microseconds(self):
        self.assertEqual(
            normalize_utc_timestamp("2026-12-01T01:30:00.123456+01:30"),
            "2026-12-01T00:00:00.123456Z",
        )
        self.assertEqual(
            normalize_utc_timestamp(datetime(
                2026, 12, 1, 1, 30, tzinfo=timezone(timedelta(hours=1, minutes=30))
            )),
            "2026-12-01T00:00:00.000000Z",
        )
        for value in (
            "2026-12-01T01:30:00",
            datetime(2026, 12, 1, 1, 30),
            "not-a-timestamp",
            "2026-12-01T01:30:00.1234567Z",
            "",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_utc_timestamp(value)

    def test_record_poll_normalizes_offset_timestamps_for_storage(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(Path(directory) / "sullairlink.sqlite3")
            database.initialize()
            version = database.sync_catalog()
            compressor_id = database.ensure_compressor()
            database.record_poll(
                compressor_id=compressor_id,
                catalog_version=version,
                poll_group="fast",
                source="scheduled",
                connection_state="connected",
                started_at_utc="2026-12-01T01:30:00.123456+01:30",
                finished_at_utc="2026-12-01T01:30:00.654321+01:30",
                observations=[RegisterObservation(
                    register_key="package_discharge_pressure",
                    raw_words=(100,), decoded_numeric=6.25, unit="PSIG",
                    captured_at_utc="2026-12-01T01:30:00.500001+01:30",
                )],
            )
            with database._connect() as connection:
                poll = connection.execute(
                    "SELECT started_at_utc,finished_at_utc FROM poll_runs"
                ).fetchone()
                observation = connection.execute(
                    "SELECT captured_at_utc FROM register_observations"
                ).fetchone()
            self.assertEqual(poll["started_at_utc"], "2026-12-01T00:00:00.123456Z")
            self.assertEqual(poll["finished_at_utc"], "2026-12-01T00:00:00.654321Z")
            self.assertEqual(observation["captured_at_utc"], "2026-12-01T00:00:00.500001Z")

    def test_retention_cutoff_compares_legacy_offset_timestamps_by_instant(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(Path(directory) / "sullairlink.sqlite3")
            database.initialize()
            version = database.sync_catalog()
            compressor_id = database.ensure_compressor()
            database.record_poll(
                compressor_id=compressor_id,
                catalog_version=version,
                poll_group="fast",
                source="scheduled",
                connection_state="connected",
                started_at_utc="2020-01-01T00:00:00Z",
                finished_at_utc="2020-01-01T00:00:01Z",
                observations=[RegisterObservation(
                    register_key="package_discharge_pressure",
                    raw_words=(101,), decoded_numeric=6.25, unit="PSIG",
                    captured_at_utc="2020-01-01T00:00:00Z",
                )],
            )
            with database._connect() as connection:
                connection.execute(
                    "UPDATE register_observations SET captured_at_utc=?",
                    ("2020-01-01T00:30:00-02:00",),
                )
                connection.commit()
            database.purge_history_before(
                compressor_id=compressor_id,
                before_utc="2020-01-01T02:30:00Z",
                raw_before_utc="2020-01-01T02:30:00Z",
            )
            self.assertEqual(database.table_counts()["register_observations"], 1)
            database.purge_history_before(
                compressor_id=compressor_id,
                before_utc="2020-01-01T02:30:01Z",
                raw_before_utc="2020-01-01T02:30:01Z",
            )
            self.assertEqual(database.table_counts()["register_observations"], 0)

    @contextmanager
    def database_fixture(self):
        root = Path('.tmp')
        root.mkdir(exist_ok=True)
        directory = root / f'database-test-{uuid.uuid4().hex}'
        directory.mkdir()
        try:
            yield directory
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_initialize_adds_counter_event_storage_to_existing_database(self):
        with self.database_fixture() as directory:
            database_path = Path(directory) / "sullairlink.sqlite3"
            database = SullairDatabase(database_path)
            database.initialize()
            with database._connect() as connection:
                connection.execute("DROP TABLE counter_events")
                connection.execute(
                    "UPDATE schema_metadata SET value='7' WHERE key='schema_version'"
                )
                connection.commit()

            migrated = SullairDatabase(database_path)
            migrated.initialize()
            self.assertEqual(migrated.table_counts()["counter_events"], 0)
            with migrated._connect() as connection:
                version = connection.execute(
                    "SELECT value FROM schema_metadata WHERE key='schema_version'"
                ).fetchone()[0]
            self.assertEqual(version, "8")

    def test_initialize_syncs_catalog_and_records_observations(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(Path(directory) / "sullairlink.sqlite3")
            database.initialize()
            version = database.sync_catalog()
            compressor_id = database.ensure_compressor()

            poll_id = database.record_poll(
                compressor_id=compressor_id,
                catalog_version=version,
                poll_group="fast",
                source="test",
                connection_state="connected",
                observations=(
                    RegisterObservation(
                        register_key="package_discharge_pressure",
                        raw_words=(1607,),
                        decoded_numeric=100.4375,
                        unit="PSIG",
                        response_ms=4,
                    ),
                    RegisterObservation(
                        register_key="warning_group_1",
                        raw_words=(2,),
                        decoded_json={"active_bits": [1]},
                        status="ok",
                    ),
                ),
            )

            counts = database.table_counts()
            self.assertEqual(poll_id, 1)
            self.assertEqual(counts["compressors"], 1)
            self.assertEqual(counts["catalog_versions"], 1)
            self.assertGreaterEqual(counts["register_definitions"], 2717)
            self.assertGreater(counts["register_value_labels"], 0)
            self.assertEqual(counts["poll_runs"], 1)
            self.assertEqual(counts["register_observations"], 2)
            self.assertEqual(counts["telemetry_outbox"], 0)
            self.assertEqual(counts["discrete_state_events"], 0)

            latest = database.latest_observations(
                compressor_id=compressor_id,
                register_key="package_discharge_pressure",
            )
            self.assertEqual(latest[0]["raw_word_0"], 1607)
            self.assertEqual(latest[0]["decoded_numeric"], 100.4375)

            label = database.lookup_value_label(register_key="ws_state", raw_value=5)
            self.assertIsNotNone(label)
            self.assertEqual(label["label"], "AUTOENABLED")

    def test_export_outbox_tracks_delivery_lifecycle(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(Path(directory) / "sullairlink.sqlite3")
            database.initialize()
            compressor_id = database.ensure_compressor()

            outbox_id = database.enqueue_export(
                event_id="test-event-1",
                compressor_id=compressor_id,
                payload={"register_key": "vfd_current", "value": 98.5},
                captured_at_utc="2026-11-02T20:42:01.120000Z",
            )
            self.assertEqual(outbox_id, 1)
            self.assertEqual(database.enqueue_export(
                event_id="test-event-1",
                compressor_id=compressor_id,
                payload={"duplicate": True},
                captured_at_utc="2026-11-02T20:42:01.120000Z",
            ), outbox_id)

            database.update_export_delivery(
                event_id="test-event-1",
                status="acknowledged",
                sent_at_utc="2026-11-02T20:42:03.410000Z",
                acknowledged_at_utc="2026-11-02T20:42:03.590000Z",
                remote_record_id="remote-42",
            )
            with database._connect() as connection:
                row = connection.execute(
                    "SELECT status, captured_at_utc, sent_at_utc, acknowledged_at_utc, attempt_count, remote_record_id FROM telemetry_outbox WHERE event_id=?",
                    ("test-event-1",),
                ).fetchone()
            self.assertEqual(dict(row), {
                "status": "acknowledged",
                "captured_at_utc": "2026-11-02T20:42:01.120000Z",
                "sent_at_utc": "2026-11-02T20:42:03.410000Z",
                "acknowledged_at_utc": "2026-11-02T20:42:03.590000Z",
                "attempt_count": 1,
                "remote_record_id": "remote-42",
            })

    def test_acknowledged_export_purge_preserves_recent_and_undelivered_events(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(Path(directory) / "sullairlink.sqlite3")
            database.initialize()
            compressor_id = database.ensure_compressor()
            for event_id, status, acknowledged_at in (
                ("old-ack", "acknowledged", "2020-01-01T00:00:00.000000Z"),
                ("recent-ack", "acknowledged", "2026-12-07T00:00:00.000Z"),
                ("pending", "pending", None),
                ("failed", "failed", None),
            ):
                database.enqueue_export(
                    event_id=event_id,
                    compressor_id=compressor_id,
                    payload={"id": event_id},
                    captured_at_utc="2020-01-01T00:00:00.000000Z",
                )
                if status != "pending":
                    database.update_export_delivery(
                        event_id=event_id,
                        status=status,
                        acknowledged_at_utc=acknowledged_at,
                    )

            deleted = database.purge_acknowledged_exports_before(
                compressor_id=compressor_id,
                before_utc="2026-11-08T00:00:00.000Z",
            )
            with database._connect() as connection:
                remaining = {
                    str(row[0]) for row in connection.execute(
                        "SELECT event_id FROM telemetry_outbox"
                    )
                }
            self.assertEqual(deleted, 1)
            self.assertEqual(remaining, {"recent-ack", "pending", "failed"})

    def test_initialize_adds_retry_time_to_existing_outbox(self):
        with self.database_fixture() as directory:
            path = Path(directory) / "sullairlink.sqlite3"
            connection = sqlite3.connect(path)
            try:
                connection.execute("""
                    CREATE TABLE telemetry_outbox (
                        id INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
                        compressor_id INTEGER NOT NULL, observation_id INTEGER,
                        payload_json TEXT NOT NULL, captured_at_utc TEXT NOT NULL,
                        stored_at_utc TEXT NOT NULL, queued_at_utc TEXT NOT NULL,
                        sent_at_utc TEXT, acknowledged_at_utc TEXT,
                        status TEXT NOT NULL DEFAULT 'pending',
                        attempt_count INTEGER NOT NULL DEFAULT 0,
                        last_attempt_at_utc TEXT, last_error TEXT, remote_record_id TEXT
                    )
                """)
            finally:
                connection.close()
            database = SullairDatabase(path)
            database.initialize()
            with database._connect() as connection:
                columns = {
                    row["name"] for row in connection.execute("PRAGMA table_info(telemetry_outbox)")
                }
                index = connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_telemetry_outbox_retry'"
                ).fetchone()
            self.assertIn("next_attempt_at_utc", columns)
            self.assertIsNotNone(index)

    def test_unknown_register_is_rejected_atomically(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(Path(directory) / "sullairlink.sqlite3")
            database.initialize()
            version = database.sync_catalog()
            compressor_id = database.ensure_compressor()

            with self.assertRaises(KeyError):
                database.record_poll(
                    compressor_id=compressor_id,
                    catalog_version=version,
                    poll_group="fast",
                    source="test",
                    connection_state="connected",
                    observations=(RegisterObservation(register_key="not_a_register"),),
                )

            self.assertEqual(database.table_counts()["poll_runs"], 0)

    def test_history_purge_preserves_observations_queued_for_export(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(Path(directory) / "sullairlink.sqlite3")
            database.initialize()
            version = database.sync_catalog()
            compressor_id = database.ensure_compressor()
            database.record_poll(
                compressor_id=compressor_id,
                catalog_version=version,
                poll_group="fast",
                source="test",
                connection_state="connected",
                observations=(RegisterObservation(
                    register_key="package_discharge_pressure",
                    raw_words=(1607,),
                    decoded_numeric=100.4375,
                    captured_at_utc="2020-01-01T00:00:00.000000Z",
                ),),
                started_at_utc="2020-01-01T00:00:00.000000Z",
                finished_at_utc="2020-01-01T00:00:01.000Z",
            )
            with database._connect() as connection:
                observation_id = int(connection.execute(
                    "SELECT id FROM register_observations LIMIT 1"
                ).fetchone()[0])
            database.enqueue_export(
                event_id="purge-protected-event",
                compressor_id=compressor_id,
                observation_id=observation_id,
                payload={"value": 100.4375},
                captured_at_utc="2020-01-01T00:00:00.000000Z",
            )

            self.assertEqual(database.purge_history_before(
                compressor_id=compressor_id,
                before_utc="2021-01-01T00:00:00.000Z",
            ), 0)
            self.assertEqual(database.table_counts()["register_observations"], 1)
            self.assertEqual(database.table_counts()["poll_runs"], 1)

    def test_old_numeric_history_rolls_up_before_raw_purge(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(Path(directory) / "sullairlink.sqlite3")
            database.initialize()
            version = database.sync_catalog()
            compressor_id = database.ensure_compressor()
            database.record_poll(
                compressor_id=compressor_id,
                catalog_version=version,
                poll_group="fast",
                source="test",
                connection_state="connected",
                observations=(
                    RegisterObservation(
                        register_key="package_discharge_pressure",
                        raw_words=(1600,),
                        decoded_numeric=100.0,
                        captured_at_utc="2020-01-01T00:05:00.000Z",
                    ),
                    RegisterObservation(
                        register_key="package_discharge_pressure",
                        raw_words=(1616,),
                        decoded_numeric=101.0,
                        captured_at_utc="2020-01-01T00:35:00.000Z",
                    ),
                ),
                started_at_utc="2020-01-01T00:35:00.000Z",
                finished_at_utc="2020-01-01T00:35:01.000Z",
            )

            changed = database.rollup_numeric_history_before(
                compressor_id=compressor_id,
                before_utc="2021-01-01T00:00:00.000Z",
                bucket_seconds=3600,
            )
            self.assertEqual(changed, 1)
            self.assertEqual(database.table_counts()["metric_rollups"], 1)

            database.purge_history_before(
                compressor_id=compressor_id,
                before_utc="2019-01-01T00:00:00.000Z",
                raw_before_utc="2021-01-01T00:00:00.000Z",
            )
            self.assertEqual(database.table_counts()["register_observations"], 0)
            history = database.history_observations(
                compressor_id=compressor_id,
                register_key="package_discharge_pressure",
            )
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["source"], "rollup")
            self.assertEqual(history[0]["decoded_numeric"], 100.5)
            self.assertEqual(database.history_counts(compressor_id=compressor_id)[
                "package_discharge_pressure"
            ], 2)

    def test_batched_rollups_resume_after_restart_and_purge_is_bounded(self):
        with self.database_fixture() as directory:
            database_path = Path(directory) / "sullairlink.sqlite3"
            database = SullairDatabase(database_path)
            database.initialize()
            version = database.sync_catalog()
            compressor_id = database.ensure_compressor()
            base = datetime(2020, 1, 1, tzinfo=timezone.utc)
            observations = tuple(
                RegisterObservation(
                    register_key="package_discharge_pressure",
                    raw_words=(index % 1000,),
                    decoded_numeric=float(index % 1000),
                    captured_at_utc=(base + timedelta(hours=index // 1000, seconds=index % 1000)).isoformat().replace("+00:00", "Z"),
                )
                for index in range(20 * 1000)
            )
            database.record_poll(
                compressor_id=compressor_id,
                catalog_version=version,
                poll_group="fast",
                source="test",
                connection_state="connected",
                observations=observations,
                started_at_utc="2020-01-01T00:00:00.000000Z",
                finished_at_utc="2020-01-01T20:00:00Z",
            )

            # Simulate failure during derived-data creation. The transaction
            # must leave both source rows and completion markers untouched.
            with database._connect() as connection:
                connection.execute("""CREATE TRIGGER fail_rollup_insert
                    BEFORE INSERT ON metric_rollups
                    BEGIN SELECT RAISE(ABORT, 'simulated interruption'); END""")
                connection.commit()
            with self.assertRaises(sqlite3.IntegrityError):
                database.rollup_numeric_history_before(
                    compressor_id=compressor_id,
                    before_utc="2020-01-01T19:30:00Z",
                    limit=3,
                )
            with database._connect() as connection:
                self.assertEqual(connection.execute(
                    "SELECT COUNT(*) FROM register_observations WHERE rollup_complete=1"
                ).fetchone()[0], 0)
                connection.execute("DROP TRIGGER fail_rollup_insert")
                connection.commit()

            # A fresh repository instance simulates a process restart.
            restarted = SullairDatabase(database_path)
            restarted.initialize()
            started = time.perf_counter()
            total_buckets = 0
            while True:
                changed = restarted.rollup_numeric_history_before(
                    compressor_id=compressor_id,
                    before_utc="2020-01-01T19:30:00Z",
                    limit=3,
                )
                self.assertLessEqual(changed, 3)
                if changed == 0:
                    break
                total_buckets += changed
            rollup_elapsed_seconds = time.perf_counter() - started
            self.assertEqual(total_buckets, 19)
            self.assertEqual(restarted.table_counts()["metric_rollups"], 19)
            self.assertEqual(restarted.history_counts(compressor_id=compressor_id)[
                "package_discharge_pressure"
            ], 20_000)
            self.assertEqual(restarted.rollup_numeric_history_before(
                compressor_id=compressor_id,
                before_utc="2020-01-01T19:30:00Z",
                limit=3,
            ), 0)
            with restarted._connect() as connection:
                rollup = connection.execute(
                    "SELECT sample_count, minimum_numeric, maximum_numeric "
                    "FROM metric_rollups ORDER BY bucket_start_utc LIMIT 1"
                ).fetchone()
            self.assertEqual(tuple(rollup), (1000, 0.0, 999.0))
            with restarted._connect() as connection:
                pending = connection.execute(
                    "SELECT COUNT(*) FROM register_observations WHERE rollup_complete=0"
                ).fetchone()[0]
            self.assertEqual(pending, 1000)

            first_purge = restarted.purge_history_before(
                compressor_id=compressor_id,
                before_utc="2019-01-01T00:00:00Z",
                raw_before_utc="2021-01-01T00:00:00Z",
                limit=10,
            )
            self.assertLessEqual(first_purge, 40)
            self.assertEqual(restarted.table_counts()["register_observations"], 19_990)
            self.assertEqual(restarted.table_counts()["metric_rollups"], 19)
            self.assertEqual(restarted.history_counts(compressor_id=compressor_id)[
                "package_discharge_pressure"
            ], 20_000)
            second_purge = restarted.purge_history_before(
                compressor_id=compressor_id,
                before_utc="2019-01-01T00:00:00Z",
                raw_before_utc="2021-01-01T00:00:00Z",
                limit=10,
            )
            self.assertLessEqual(second_purge, 40)
            self.assertEqual(restarted.table_counts()["register_observations"], 19_980)
            self.assertEqual(restarted.history_counts(compressor_id=compressor_id)[
                "package_discharge_pressure"
            ], 20_000)
            self.assertGreater(rollup_elapsed_seconds, 0)

    def test_counter_anomalies_survive_restart_and_counters_keep_last_samples(self):
        with self.database_fixture() as directory:
            database_path = Path(directory) / "sullairlink.sqlite3"
            database = SullairDatabase(database_path)
            database.initialize()
            version = database.sync_catalog()
            compressor_id = database.ensure_compressor()
            counter_keys = (
                "motor_starts", "load_cycles", "machine_powered_time",
                "compressor_enabled_time", "motor_running_time",
                "compressor_loaded_time", "full_load_time",
            )
            for key in counter_keys:
                self.assertEqual(get_register(key).width, 2)
                self.assertEqual(get_register(key).raw_type, "uint32")
            base = datetime(2026, 12, 1, tzinfo=timezone.utc)

            def record(values, minute, *, invalid_keys=()):
                captured = (base + timedelta(minutes=minute)).isoformat().replace("+00:00", "Z")
                observations = []
                for key, value in values.items():
                    if key in invalid_keys:
                        observations.append(RegisterObservation(
                            register_key=key,
                            status="error",
                            error_code="timeout",
                            error_text="counter read timed out",
                            unit="count" if key in ("motor_starts", "load_cycles") else "minutes",
                            captured_at_utc=captured,
                        ))
                    else:
                        observations.append(RegisterObservation(
                            register_key=key,
                            raw_words=((int(value) >> 16) & 0xFFFF, int(value) & 0xFFFF),
                            decoded_numeric=int(value),
                            unit="count" if key in ("motor_starts", "load_cycles") else "minutes",
                            captured_at_utc=captured,
                        ))
                database.record_poll(
                    compressor_id=compressor_id,
                    catalog_version=version,
                    poll_group="counters",
                    source="test",
                    connection_state="connected",
                    observations=observations,
                    started_at_utc=captured,
                    finished_at_utc=captured,
                )

            record({key: 1000 for key in counter_keys}, 0)
            record({key: 1010 for key in counter_keys}, 5)
            self.assertEqual(database.table_counts()["counter_events"], 0)

            record({"motor_starts": 900}, 10)
            record({"load_cycles": 0xFFFFFFFF - 100}, 15)
            record({"load_cycles": 5}, 20)
            record({"motor_starts": 900}, 25, invalid_keys=("motor_starts",))
            reopened = SullairDatabase(database_path)
            reopened.initialize()
            database = reopened
            record({"motor_starts": 900}, 30, invalid_keys=("motor_starts",))
            record({"motor_starts": 910}, 35)

            # Most counters decreasing together suggests a controller reset or
            # replacement, but the counter registers cannot prove the cause.
            record({key: 100 for key in counter_keys}, 40)
            captured = (base + timedelta(minutes=45)).isoformat().replace("+00:00", "Z")
            database.record_poll(
                compressor_id=compressor_id,
                catalog_version=version,
                poll_group="counters",
                source="test",
                connection_state="connected",
                observations=(RegisterObservation(
                    register_key="motor_starts",
                    raw_words=(0, 100),
                    decoded_numeric=99,
                    unit="count",
                    captured_at_utc=captured,
                ),),
                started_at_utc=captured,
                finished_at_utc=captured,
            )
            record({"motor_starts": 101}, 50)
            events = database.counter_history_events(
                compressor_id=compressor_id,
                start_utc="2026-12-01T00:00:00Z",
                end_utc="2026-12-02T00:00:00Z",
            )
            event_types = [event["event_type"] for event in events]
            self.assertEqual(event_types.count("counter_reset"), 1)
            self.assertEqual(event_types.count("counter_rollover"), 1)
            self.assertEqual(event_types.count("invalid_read"), 2)
            self.assertEqual(event_types.count("read_recovered"), 2)
            self.assertEqual(event_types.count("possible_controller_replacement"), 6)
            rollover = next(event for event in events if event["event_type"] == "counter_rollover")
            self.assertEqual(rollover["delta_value"], 106.0)
            self.assertTrue(rollover["details"]["negative_raw_delta_is_not_consumption"])

            self.assertEqual(database.rollup_numeric_history_before(
                compressor_id=compressor_id,
                before_utc="2027-01-01T00:00:00Z",
            ), 0)
            self.assertEqual(database.table_counts()["metric_rollups"], 0)
            trend = database.history_observations(
                compressor_id=compressor_id,
                register_key="motor_starts",
                start_utc="2026-12-01T00:00:00Z",
                end_utc="2026-12-01T01:00:00Z",
                limit=2,
            )
            self.assertEqual(len(trend), 2)
            self.assertTrue(all(row["time_semantics"] == "last_sample" for row in trend))
            self.assertEqual(trend[-1]["decoded_numeric"], 101)
            event_count_before_purge = database.table_counts()["counter_events"]
            deleted = database.purge_history_before(
                compressor_id=compressor_id,
                before_utc="2026-12-02T00:00:00Z",
                raw_before_utc="2026-12-02T00:00:00Z",
                limit=1,
            )
            self.assertLessEqual(deleted, 5)
            self.assertEqual(
                database.table_counts()["counter_events"],
                event_count_before_purge - 1,
            )

    def test_discrete_state_transitions_persist_and_expire_at_total_retention(self):
        with self.database_fixture() as directory:
            database_path = Path(directory) / "sullairlink.sqlite3"
            database = SullairDatabase(database_path)
            database.initialize()
            version = database.sync_catalog()
            compressor_id = database.ensure_compressor()

            def record_state(captured_at, raw, label, *, status="ok", error_code=None):
                decoded = {"raw": raw, "label": label} if status == "ok" else None
                database.record_poll(
                    compressor_id=compressor_id,
                    catalog_version=version,
                    poll_group="fast",
                    source="test",
                    connection_state="connected",
                    observations=(RegisterObservation(
                        register_key="state",
                        raw_words=(raw,) if raw is not None else (),
                        decoded_json=decoded,
                        decoded_text=label if status == "ok" else None,
                        status=status,
                        error_code=error_code,
                        error_text="bad response" if status != "ok" else None,
                        captured_at_utc=captured_at,
                    ),),
                    started_at_utc=captured_at,
                    finished_at_utc=captured_at,
                )

            record_state("2020-01-01T00:00:00.000000Z", 5, "Standby")
            record_state("2020-01-01T00:00:30Z", 5, "Standby")
            record_state("2020-01-01T00:01:00.000000Z", 6, "Starting")
            record_state(
                "2020-01-01T00:02:00Z", None, "",
                status="error", error_code="timeout",
            )

            events = database.discrete_history_events(
                compressor_id=compressor_id,
                start_utc="2020-01-01T00:00:00.000000Z",
                end_utc="2020-01-02T00:00:00Z",
            )
            self.assertEqual([event["event_type"] for event in events], [
                "initial", "value_change", "quality_change",
            ])
            self.assertEqual(events[1]["previous_value"]["raw"], 5)
            self.assertEqual(events[1]["new_value"]["raw"], 6)
            self.assertEqual(events[1]["register_key"], "state")
            self.assertEqual(events[1]["decoder"], "sts_state_code")
            self.assertEqual(events[1]["catalog_version"], version)
            self.assertEqual(events[2]["previous_status"], "ok")
            self.assertEqual(events[2]["status"], "error")

            reopened = SullairDatabase(database_path)
            reopened.initialize()
            persisted = reopened.discrete_history_events(
                compressor_id=compressor_id,
                start_utc="2020-01-01T00:00:00.000000Z",
                end_utc="2020-01-02T00:00:00Z",
            )
            self.assertEqual(len(persisted), 3)
            self.assertEqual(persisted[-1]["error_code"], "timeout")

            with reopened._connect() as connection:
                connection.execute("DELETE FROM discrete_state_events")
                connection.execute(
                    "DELETE FROM schema_metadata WHERE key='discrete_history_backfill_v1'"
                )
                connection.commit()
            migrated = SullairDatabase(database_path)
            migrated.initialize()
            backfilled = migrated.discrete_history_events(
                compressor_id=compressor_id,
                start_utc="2020-01-01T00:00:00.000000Z",
                end_utc="2020-01-02T00:00:00Z",
            )
            self.assertEqual(len(backfilled), 3)
            self.assertEqual([event["event_type"] for event in backfilled], [
                "initial", "value_change", "quality_change",
            ])

            migrated.purge_history_before(
                compressor_id=compressor_id,
                before_utc="2020-01-01T00:00:30Z",
                raw_before_utc="2020-01-01T00:00:30Z",
            )
            remaining = migrated.discrete_history_events(
                compressor_id=compressor_id,
                start_utc="2020-01-01T00:00:30Z",
                end_utc="2020-01-02T00:00:00Z",
            )
            self.assertEqual(len(remaining), 2)
            self.assertEqual(remaining[0]["captured_at_utc"], "2020-01-01T00:01:00.000000Z")
            migrated.purge_history_before(
                compressor_id=compressor_id,
                before_utc="2020-01-01T00:00:30Z",
                raw_before_utc="2020-01-01T00:00:30Z",
            )
            self.assertEqual(migrated.table_counts()["discrete_state_events"], 2)

    def test_fault_mode_and_both_state_decoders_are_captured_as_discrete_events(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(Path(directory) / "sullairlink.sqlite3")
            database.initialize()
            version = database.sync_catalog()
            compressor_id = database.ensure_compressor()
            register_keys = ("fault", "mode", "state", "ws_state")
            database.record_poll(
                compressor_id=compressor_id,
                catalog_version=version,
                poll_group="fast",
                source="test",
                connection_state="connected",
                observations=tuple(
                    RegisterObservation(
                        register_key=key,
                        raw_words=(1,),
                        decoded_json={"raw": 1, "label": f"value-{key}"},
                    )
                    for key in register_keys
                ),
                started_at_utc="2020-01-01T00:00:00.000000Z",
                finished_at_utc="2020-01-01T00:00:01Z",
            )
            events = database.discrete_history_events(
                compressor_id=compressor_id,
                start_utc="2020-01-01T00:00:00.000000Z",
                end_utc="2020-01-02T00:00:00Z",
            )
            self.assertEqual({event["register_key"] for event in events}, set(register_keys))
            self.assertEqual(
                {event["decoder"] for event in events},
                {"fault_code", "mode_code", "sts_state_code", "state_code"},
            )

    def test_range_history_covers_more_than_500_samples_with_bounded_time_buckets(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(Path(directory) / "sullairlink.sqlite3")
            database.initialize()
            version = database.sync_catalog()
            compressor_id = database.ensure_compressor()
            start = datetime(2020, 1, 1, tzinfo=timezone.utc)
            observations: list[RegisterObservation] = []
            for index in range(-1, 1202):
                captured = start + timedelta(minutes=index)
                observations.append(RegisterObservation(
                    register_key="package_discharge_pressure",
                    raw_words=(index + 2,),
                    decoded_numeric=float(index + 2),
                    captured_at_utc=captured.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                ))
            database.record_poll(
                compressor_id=compressor_id,
                catalog_version=version,
                poll_group="fast",
                source="test",
                connection_state="connected",
                observations=observations,
                started_at_utc=start.isoformat(),
                finished_at_utc=(start + timedelta(minutes=1202)).isoformat(),
            )

            history = database.history_observations(
                compressor_id=compressor_id,
                register_key="package_discharge_pressure",
                start_utc=start.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                end_utc=(start + timedelta(minutes=1201)).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                limit=100,
            )

            self.assertGreater(len(observations) - 2, 500)
            self.assertLessEqual(len(history), 100)
            self.assertEqual(sum(row["sample_count"] for row in history), 1201)
            self.assertEqual(sum(row["source_point_count"] for row in history), 1201)
            self.assertEqual(history[0]["source_start_utc"], "2020-01-01T00:00:00.000000Z")
            self.assertEqual(history[0]["bucket_start_utc"], "2020-01-01T00:00:00.000000Z")
            self.assertEqual(history[0]["time_semantics"], "interval_average")
            self.assertGreater(history[-1]["captured_at_utc"], "2020-01-01T00:00:00.000000Z")
            self.assertTrue(all(row["source"] == "range_bucket" for row in history))
            self.assertTrue(all(row["bucket_seconds"] > 0 for row in history))

    def test_range_history_preserves_rollup_extrema_and_time_interval(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(Path(directory) / "sullairlink.sqlite3")
            database.initialize()
            version = database.sync_catalog()
            compressor_id = database.ensure_compressor()
            database.record_poll(
                compressor_id=compressor_id,
                catalog_version=version,
                poll_group="fast",
                source="test",
                connection_state="connected",
                observations=(
                    RegisterObservation(
                        register_key="package_discharge_pressure",
                        decoded_numeric=10.0,
                        captured_at_utc="2020-01-01T00:05:00Z",
                    ),
                    RegisterObservation(
                        register_key="package_discharge_pressure",
                        decoded_numeric=100.0,
                        captured_at_utc="2020-01-01T00:35:00Z",
                    ),
                ),
                started_at_utc="2020-01-01T00:35:00Z",
                finished_at_utc="2020-01-01T00:35:01Z",
            )
            database.rollup_numeric_history_before(
                compressor_id=compressor_id,
                before_utc="2021-01-01T00:00:00Z",
                bucket_seconds=3600,
            )
            database.purge_history_before(
                compressor_id=compressor_id,
                before_utc="2019-01-01T00:00:00Z",
                raw_before_utc="2021-01-01T00:00:00Z",
            )

            history = database.history_observations(
                compressor_id=compressor_id,
                register_key="package_discharge_pressure",
                start_utc="2020-01-01T00:00:00.000000Z",
                end_utc="2020-01-01T01:00:00.000000Z",
                limit=2_000,
            )

            self.assertEqual(len(history), 1)
            point = history[0]
            self.assertEqual(point["decoded_numeric"], 55.0)
            self.assertEqual(point["minimum_numeric"], 10.0)
            self.assertEqual(point["maximum_numeric"], 100.0)
            self.assertTrue(point["contains_rollup"])
            self.assertEqual(point["source_resolution_seconds"], 3600)
            self.assertEqual(point["source_start_utc"], "2020-01-01T00:00:00.000000Z")
            self.assertEqual(point["source_end_utc"], "2020-01-01T01:00:00.000000Z")
            self.assertEqual(point["captured_at_utc"], "2020-01-01T00:30:00.000000Z")
            self.assertEqual(point["time_semantics"], "interval_average")

    def test_range_history_requires_valid_ordered_offset_aware_bounds(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(Path(directory) / "sullairlink.sqlite3")
            database.initialize()
            compressor_id = database.ensure_compressor()
            with self.assertRaisesRegex(ValueError, "Both start_utc and end_utc"):
                database.history_observations(compressor_id=compressor_id, start_utc="2020-01-01T00:00:00.000000Z")
            with self.assertRaisesRegex(ValueError, "UTC offset"):
                database.history_observations(
                    compressor_id=compressor_id,
                    start_utc="2020-01-01T00:00:00",
                    end_utc="2020-01-02T00:00:00Z",
                )
            with self.assertRaisesRegex(ValueError, "later than"):
                database.history_observations(
                    compressor_id=compressor_id,
                    start_utc="2020-01-02T00:00:00Z",
                    end_utc="2020-01-01T00:00:00.000000Z",
                )

    def test_offline_history_returns_only_poll_groups_used_by_the_register(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(Path(directory) / "sullairlink.sqlite3")
            database.initialize()
            version = database.sync_catalog()
            compressor_id = database.ensure_compressor()
            database.record_poll(
                compressor_id=compressor_id,
                catalog_version=version,
                poll_group="fast",
                source="test",
                connection_state="connected",
                observations=[RegisterObservation(
                    register_key="package_discharge_pressure",
                    decoded_numeric=100.0,
                    captured_at_utc="2020-01-01T00:00:00.000000Z",
                )],
                started_at_utc="2020-01-01T00:00:00.000000Z",
                finished_at_utc="2020-01-01T00:00:01Z",
            )
            for group in ("fast", "counters"):
                database.record_poll(
                    compressor_id=compressor_id,
                    catalog_version=version,
                    poll_group=group,
                    source="test",
                    connection_state="offline",
                    observations=[],
                    started_at_utc="2020-01-01T00:01:00.000000Z",
                    finished_at_utc="2020-01-01T00:01:01Z",
                )

            intervals = database.history_offline_intervals(
                compressor_id=compressor_id,
                register_key="package_discharge_pressure",
                start_utc="2020-01-01T00:00:30Z",
                end_utc="2020-01-01T00:02:00Z",
            )
            self.assertEqual(len(intervals), 1)
            self.assertEqual(intervals[0]["poll_group"], "fast")

    def test_schema_has_wal_and_foreign_keys(self):
        with self.database_fixture() as directory:
            path = Path(directory) / "sullairlink.sqlite3"
            database = SullairDatabase(path)
            database.initialize()
            with database._connect() as connection:
                self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                indexes = {
                    row[1]
                    for row in connection.execute("PRAGMA index_list(register_observations)")
                }
                self.assertIn("idx_observations_compressor_time", indexes)
                self.assertIn("idx_poll_runs_compressor_finished", {
                    row[1]
                    for row in connection.execute("PRAGMA index_list(poll_runs)")
                })
                self.assertNotIn("idx_register_value_labels_lookup", {
                    row[1]
                    for row in connection.execute("PRAGMA index_list(register_value_labels)")
                })


if __name__ == "__main__":
    unittest.main()
