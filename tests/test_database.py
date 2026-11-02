from contextlib import contextmanager
import shutil
import unittest
from pathlib import Path
import uuid

from sullairlink.registers.catalog import get_register
from sullairlink.storage.database import RegisterObservation, SullairDatabase


class DatabaseTests(unittest.TestCase):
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

            latest = database.latest_observations(
                compressor_id=compressor_id,
                register_key="package_discharge_pressure",
            )
            self.assertEqual(latest[0]["raw_word_0"], 1607)
            self.assertEqual(latest[0]["decoded_numeric"], 100.4375)

            label = database.lookup_value_label(register_key="ws_state", raw_value=5)
            self.assertIsNotNone(label)
            self.assertEqual(label["label"], "AUTOENABLED")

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

    def test_schema_has_wal_and_foreign_keys(self):
        with self.database_fixture() as directory:
            path = Path(directory) / "sullairlink.sqlite3"
            database = SullairDatabase(path)
            database.initialize()
            with database._connect() as connection:
                self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
