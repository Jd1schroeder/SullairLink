from contextlib import contextmanager
import shutil
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
import uuid

from sullairlink.collection.collector import COUNTER_FIELDS, LIVE_FIELDS, CollectorConfig, PollingCollector
from sullairlink.registers.catalog import get_register
from sullairlink.storage.database import RegisterObservation, SullairDatabase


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
                (50005, 8, 1),
            ])

    # Preserve the observed word and conversion while exposing bad quality.
    def test_network_pressure_ffff_is_retained_and_marked_invalid(self):
        collector = PollingCollector(SullairDatabase(Path('.tmp') / 'unused.sqlite3'))
        definition = get_register('network_pressure')

        result, observation = collector._decode_live(definition, [0xFFFF], 1)

        self.assertEqual(result['raw'], 0xFFFF)
        self.assertEqual(result['value'], 4095.9375)
        self.assertEqual(result['status'], 'invalid')
        self.assertEqual(observation.raw_words, (0xFFFF,))
        self.assertEqual(observation.decoded_numeric, 4095.9375)
        self.assertEqual(observation.status, 'invalid')
        self.assertEqual(observation.error_code, 'raw_register_sentinel')
        self.assertEqual(observation.error_text,
                         'Network pressure raw word is 0xFFFF; scaled value is not a valid pressure sample')

    def test_invalid_network_pressure_is_saved_on_each_poll(self):
        collector = PollingCollector(SullairDatabase(Path('.tmp') / 'unused.sqlite3'))
        _result, observation = collector._decode_live(get_register('network_pressure'), [0xFFFF], 1)

        self.assertEqual(collector._recordable_observations([observation]), [observation])
        self.assertEqual(collector._recordable_observations([observation]), [observation])

    # Paused telemetry should emit entry and recovery only, with no in-between batches.
    def test_ingestion_pause_exports_only_pause_and_resume_transitions(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(directory / 'sullairlink.sqlite3')
            exported: list[dict[str, object]] = []
            collector = PollingCollector(database, export_enqueue=lambda **event: exported.append(event))
            collector.prepare_storage()
            collector.set_recording_enabled(False)
            invalid = RegisterObservation(
                register_key='network_pressure', raw_words=(0xFFFF,),
                decoded_numeric=4095.9375, unit='PSIG', status='invalid',
                error_code='raw_register_sentinel',
            )
            good = RegisterObservation(
                register_key='network_pressure', raw_words=(1600,),
                decoded_numeric=100.0, unit='PSIG',
            )
            other = RegisterObservation(
                register_key='package_current', raw_words=(5,), decoded_numeric=5.0, unit='A',
            )

            collector._record_and_update(
                poll_group='fast', started='2026-12-12T04:00:00Z', connected=True,
                poll_error=None, observations=[invalid, other],
            )
            collector._record_and_update(
                poll_group='fast', started='2026-12-12T04:00:30Z', connected=True,
                poll_error=None, observations=[good, other],
            )
            collector._record_and_update(
                poll_group='fast', started='2026-12-12T04:01:00Z', connected=True,
                poll_error=None, observations=[good, other],
            )

            self.assertEqual(len(exported), 2)
            self.assertEqual(exported[0]['availability_transition'], 'paused')
            self.assertEqual([item.register_key for item in exported[0]['observations']], ['network_pressure'])
            self.assertEqual(exported[1]['availability_transition'], 'resumed')
            self.assertTrue(collector.snapshot()['ingestion']['paused'] is False)

    # Verify edits in Settings survive a Pi service restart through SQLite settings.
    def test_ingestion_pause_policy_persists_and_selects_registers(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(directory / 'sullairlink.sqlite3')
            collector = PollingCollector(database)
            collector.prepare_storage()
            saved = collector.set_ingestion_pause_policy({
                'enabled': True,
                'conditions': [{
                    'register_key': 'package_current',
                    'operator': 'above',
                    'value': 140,
                }],
                'combine': 'all',
                'pause_on_controller_unreachable': False,
                'pause_after_samples': 2,
                'resume_after_samples': 3,
            })

            restarted = PollingCollector(database)
            restarted.prepare_storage()

            self.assertEqual(saved['conditions'][0]['register_key'], 'package_current')
            self.assertEqual(restarted.ingestion_pause_policy(), saved)

    # A sustained outage produces one loss marker, and recovery produces one resume marker.
    def test_unreachable_controller_emits_only_transition_events(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(directory / 'sullairlink.sqlite3')
            exported: list[dict[str, object]] = []
            collector = PollingCollector(database, export_enqueue=lambda **event: exported.append(event))
            collector.prepare_storage()
            collector.set_recording_enabled(False)
            good = RegisterObservation(
                register_key='network_pressure', raw_words=(1600,),
                decoded_numeric=100.0, unit='PSIG',
            )

            for second in (0, 30, 60):
                captured = (datetime(2026, 12, 12, 4, 0, tzinfo=timezone.utc)
                            + timedelta(seconds=second)).isoformat().replace('+00:00', 'Z')
                collector._record_and_update(
                    poll_group='fast', started=captured,
                    connected=False, poll_error='TCP connection failed', observations=[],
                )
            for second in (90, 120):
                captured = (datetime(2026, 12, 12, 4, 0, tzinfo=timezone.utc)
                            + timedelta(seconds=second)).isoformat().replace('+00:00', 'Z')
                collector._record_and_update(
                    poll_group='fast', started=captured,
                    connected=True, poll_error=None, observations=[good],
                )

            self.assertEqual(len(exported), 2)
            self.assertEqual(exported[0]['availability_transition'], 'paused')
            self.assertEqual(exported[0]['availability_reason'], 'controller_unreachable')
            self.assertEqual(exported[1]['availability_transition'], 'resumed')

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

    def test_history_retention_runs_while_local_recording_is_disabled(self):
        with self.database_fixture() as directory:
            database = SullairDatabase(directory / 'sullairlink.sqlite3')
            collector = PollingCollector(
                database,
                config=CollectorConfig(
                    history_interval_seconds=0,
                    history_raw_days=1,
                    history_retention_days=30,
                ),
            )
            collector.prepare_storage()
            now = datetime.now(timezone.utc)
            for age_days in (10, 40):
                captured = (now - timedelta(days=age_days)).isoformat().replace('+00:00', 'Z')
                database.record_poll(
                    compressor_id=collector.compressor_id,
                    catalog_version=collector.catalog_version,
                    poll_group='fast',
                    source='test',
                    connection_state='connected',
                    observations=(
                        RegisterObservation(
                            register_key='package_discharge_pressure',
                            decoded_numeric=100.0 + age_days,
                            captured_at_utc=captured,
                        ),
                        RegisterObservation(
                            register_key='state',
                            decoded_json={'raw': age_days, 'label': f'state-{age_days}'},
                            captured_at_utc=captured,
                        ),
                    ),
                    started_at_utc=captured,
                    finished_at_utc=captured,
                )
            collector.set_recording_enabled(False)
            self.assertEqual(database.table_counts()['register_observations'], 4)
            with database._connect() as connection:
                protected_observation_id = int(connection.execute(
                    "SELECT id FROM register_observations WHERE decoded_numeric=?",
                    (140.0,),
                ).fetchone()[0])
            database.enqueue_export(
                event_id='pending-old-observation',
                compressor_id=collector.compressor_id,
                observation_id=protected_observation_id,
                payload={'value': 140.0},
                captured_at_utc=(now - timedelta(days=40)).isoformat().replace('+00:00', 'Z'),
            )

            with patch('sullairlink.collection.collector.time.monotonic',
                       side_effect=[7200.0, 7200.0, 7200.0, 10801.0, 10801.0, 10801.0]):
                for _ in range(2):
                    collector._record_and_update(
                        poll_group='fast',
                        started=now.isoformat().replace('+00:00', 'Z'),
                        connected=True,
                        poll_error=None,
                        observations=(RegisterObservation(
                            register_key='package_discharge_pressure',
                            decoded_numeric=123.0,
                        ),),
                    )

            counts = database.table_counts()
            self.assertEqual(counts['register_observations'], 1)
            self.assertEqual(counts['metric_rollups'], 1)
            self.assertEqual(counts['discrete_state_events'], 1)
            self.assertEqual(database.history_counts(
                compressor_id=collector.compressor_id,
            )['package_discharge_pressure'], 2)
            self.assertEqual(database.export_summary()['pending'], 1)
            events = database.discrete_history_events(
                compressor_id=collector.compressor_id,
                start_utc=(now - timedelta(days=30)).isoformat().replace('+00:00', 'Z'),
                end_utc=(now + timedelta(days=1)).isoformat().replace('+00:00', 'Z'),
            )
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]['new_value']['raw'], 10)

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
