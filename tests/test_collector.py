from contextlib import contextmanager
import shutil
import unittest
from pathlib import Path
import uuid

from sullairlink.collection.collector import COUNTER_FIELDS, LIVE_FIELDS, CollectorConfig, PollingCollector
from sullairlink.registers.catalog import get_register
from sullairlink.storage.database import SullairDatabase


class FakeResponse:
    def __init__(self, registers):
        self.registers = registers

    def isError(self):
        return False


class FakeModbusClient:
    calls = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def connect(self):
        return True

    def read_input_registers(self, address, count, device_id):
        self.calls.append((address, count, device_id))
        if address == get_register("oil_pressure").wire_address:
            return FakeResponse([1607])
        if count == 2:
            return FakeResponse([0, 120])
        return FakeResponse([1])

    def close(self):
        pass


class FullBatchModbusClient(FakeModbusClient):
    calls = []
    connected = True

    def read_input_registers(self, address, count, device_id):
        self.calls.append((address, count, device_id))
        return FakeResponse([0] * count)


class CollectorTests(unittest.TestCase):
    @contextmanager
    def database_fixture(self):
        root = Path('.tmp')
        root.mkdir(exist_ok=True)
        directory = root / f'collector-test-{uuid.uuid4().hex}'
        directory.mkdir()
        try:
            yield directory
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_scheduled_polls_update_snapshot_and_sqlite(self):
        with self.database_fixture() as directory:
            FakeModbusClient.calls = []
            database = SullairDatabase(directory / 'sullairlink.sqlite3')
            collector = PollingCollector(
                database,
                config=CollectorConfig(
                    fast_interval_seconds=999,
                    counter_interval_seconds=999,
                    history_interval_seconds=0,
                ),
                client_factory=FakeModbusClient,
            )

            collector.prepare_storage()
            collector._collect_fast()
            collector._collect_counters()

            snapshot = collector.snapshot()
            self.assertEqual(len(LIVE_FIELDS), 12)
            self.assertEqual(len(COUNTER_FIELDS), 7)
            self.assertTrue(snapshot['connected'])
            self.assertEqual(snapshot['values']['oil']['value'], 100.4375)
            self.assertEqual(snapshot['counters']['machine_hours']['raw'], 120)
            self.assertEqual(snapshot['counters']['machine_hours']['value'], '2:00')

            counts = database.table_counts()
            self.assertEqual(counts['poll_runs'], 2)
            self.assertEqual(counts['register_observations'], 19)
            self.assertIn((53002, 1, 1), FakeModbusClient.calls)
            self.assertIn((50003, 2, 1), FakeModbusClient.calls)

            collector.set_recording_enabled(False)
            before = database.table_counts()
            collector._collect_fast()
            after = database.table_counts()
            self.assertFalse(collector.snapshot()['collector']['recording_enabled'])
            self.assertEqual(after['poll_runs'], before['poll_runs'])
            self.assertEqual(after['register_observations'], before['register_observations'])

            collector.set_recording_enabled(True)
            collector._collect_fast()
            self.assertEqual(database.table_counts()['poll_runs'], before['poll_runs'] + 1)

    def test_fast_poll_batches_contiguous_input_ranges(self):
        with self.database_fixture() as directory:
            FullBatchModbusClient.calls = []
            database = SullairDatabase(directory / 'sullairlink.sqlite3')
            collector = PollingCollector(
                database,
                config=CollectorConfig(history_interval_seconds=0),
                client_factory=FullBatchModbusClient,
            )
            collector.prepare_storage()
            collector._collect_fast()

            self.assertEqual(FullBatchModbusClient.calls, [
                (53002, 48, 1),
            ])

    def test_counter_poll_does_not_replace_process_status_health(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(directory / 'sullairlink.sqlite3')
            collector = PollingCollector(database)
            collector.prepare_storage()
            collector.set_recording_enabled(False)

            collector._record_and_update(
                poll_group='fast', started='2026-12-01T00:00:00Z',
                connected=False, poll_error='TCP connection failed', observations=[],
            )
            collector._record_and_update(
                poll_group='counters', started='2026-12-01T00:05:00Z',
                connected=True, poll_error=None, observations=[],
            )

            snapshot = collector.snapshot()
            self.assertFalse(snapshot['connected'])
            self.assertEqual(snapshot['error'], 'TCP connection failed')
            self.assertFalse(snapshot['polls']['process_status']['connected'])
            self.assertTrue(snapshot['polls']['counters']['connected'])
            self.assertEqual(snapshot['time'], snapshot['polls']['process_status']['time'])

    def test_acknowledged_exports_are_pruned_when_history_recording_is_disabled(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(directory / 'sullairlink.sqlite3')
            collector = PollingCollector(database)
            collector.prepare_storage()
            collector.set_recording_enabled(False)
            database.enqueue_export(
                event_id='old-ack',
                compressor_id=collector.compressor_id,
                payload={'id': 'old-ack'},
                captured_at_utc='2020-01-01T00:00:00.000Z',
            )
            database.update_export_delivery(
                event_id='old-ack', status='acknowledged',
                acknowledged_at_utc='2020-01-01T00:00:00.000Z',
            )
            collector._record_and_update(
                poll_group='fast', started='2026-12-08T00:00:00Z',
                connected=True, poll_error=None, observations=[],
            )

            self.assertEqual(database.export_summary()['total'], 0)

    def test_collector_failure_is_recorded_and_later_cycle_clears_it(self):
        collector = PollingCollector(SullairDatabase(Path('.tmp') / 'unused.sqlite3'))

        def fail_once():
            raise OSError('temporary storage failure')

        collector._collect_safely('process_status', fail_once)
        self.assertIn('temporary storage failure', collector.snapshot()['collector']['errors']['process_status'])

        collector._collect_safely('process_status', lambda: None)
        self.assertNotIn('process_status', collector.snapshot()['collector']['errors'])


if __name__ == '__main__':
    unittest.main()
