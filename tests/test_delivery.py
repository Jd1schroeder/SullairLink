from contextlib import contextmanager
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import threading
import time
import unittest
import uuid
from datetime import datetime, timezone

from sullairlink.delivery import DeliveryConfig, DeliveryWorker
from sullairlink.storage.database import RegisterObservation, SullairDatabase, utc_now


class DeliveryTests(unittest.TestCase):
    @contextmanager
    def database_fixture(self):
        root = Path('.tmp')
        root.mkdir(exist_ok=True)
        directory = root / f'delivery-test-{uuid.uuid4().hex}'
        directory.mkdir()
        try:
            yield directory
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def prepared_database(self, directory):
        database = SullairDatabase(directory / 'sullairlink.sqlite3')
        database.initialize()
        database.sync_catalog()
        compressor_id = database.ensure_compressor()
        return database, compressor_id

    def sample_observation(self):
        return RegisterObservation(
            register_key='package_discharge_pressure',
            raw_words=(1607,),
            decoded_numeric=100.4375,
            unit='PSIG',
            captured_at_utc='2026-11-05T20:00:00.000Z',
        )

    def test_disabled_delivery_does_not_queue(self):
        with self.database_fixture() as directory:
            database, compressor_id = self.prepared_database(directory)
            worker = DeliveryWorker(database, config=DeliveryConfig())
            self.assertIsNone(worker.enqueue_poll(
                compressor_id=compressor_id,
                poll_group='fast',
                connection_state='connected',
                observations=[self.sample_observation()],
                started_at_utc='2026-11-05T20:00:00.000Z',
                finished_at_utc='2026-11-05T20:00:01.000Z',
            ))
            self.assertEqual(database.export_summary()['total'], 0)

    def test_enabled_delivery_queues_versioned_envelope(self):
        with self.database_fixture() as directory:
            database, compressor_id = self.prepared_database(directory)
            worker = DeliveryWorker(database, config=DeliveryConfig(
                enabled=True,
                url='https://example.invalid/telemetry',
            ))
            event_id = worker.enqueue_poll(
                compressor_id=compressor_id,
                poll_group='fast',
                connection_state='connected',
                observations=[self.sample_observation()],
                started_at_utc='2026-11-05T20:00:00.000Z',
                finished_at_utc='2026-11-05T20:00:01.000Z',
            )
            self.assertIsNotNone(event_id)
            row = database.pending_exports()[0]
            payload = json.loads(row['payload_json'])
            self.assertEqual(payload['schema'], 'sullairlink.telemetry.v1')
            self.assertEqual(payload['event_id'], event_id)
            self.assertEqual(payload['measurements'][0]['register_key'], 'package_discharge_pressure')

    # The receiver must see provenance and invalid quality without losing the decoded observation.
    def test_invalid_observation_payload_keeps_raw_value_and_quality(self):
        with self.database_fixture() as directory:
            database, compressor_id = self.prepared_database(directory)
            worker = DeliveryWorker(database, config=DeliveryConfig(
                enabled=True,
                url='https://example.invalid/telemetry',
            ))
            observation = RegisterObservation(
                register_key='network_pressure',
                raw_words=(0xFFFF,),
                decoded_numeric=4095.9375,
                unit='PSIG',
                status='invalid',
                error_code='raw_register_sentinel',
                error_text='Network pressure raw word is 0xFFFF; scaled value is not a valid pressure sample',
            )
            worker.enqueue_poll(
                compressor_id=compressor_id,
                poll_group='fast',
                connection_state='connected',
                observations=[observation],
                started_at_utc='2026-12-12T04:02:58.000Z',
                finished_at_utc='2026-12-12T04:02:58.000Z',
            )

            payload = json.loads(database.pending_exports()[0]['payload_json'])
            measurement = payload['measurements'][0]
            self.assertEqual(measurement['raw_words'], [0xFFFF])
            self.assertEqual(measurement['decoded_numeric'], 4095.9375)
            self.assertEqual(measurement['status'], 'invalid')
            self.assertEqual(measurement['error_code'], 'raw_register_sentinel')

    # Transition-only events must be deliverable even though they contain no measurements.
    def test_availability_transition_payload_can_be_empty(self):
        with self.database_fixture() as directory:
            database, compressor_id = self.prepared_database(directory)
            worker = DeliveryWorker(database, config=DeliveryConfig(
                enabled=True,
                url='https://example.invalid/telemetry',
            ))
            worker.enqueue_poll(
                compressor_id=compressor_id,
                poll_group='fast',
                connection_state='connected',
                observations=[],
                started_at_utc='2026-12-12T04:02:58.000Z',
                finished_at_utc='2026-12-12T04:02:58.000Z',
                availability_transition='resumed',
                availability_reason='network_pressure',
            )

            payload = json.loads(database.pending_exports()[0]['payload_json'])
            self.assertEqual(payload['poll']['availability_transition'], 'resumed')
            self.assertEqual(payload['poll']['availability_reason'], 'network_pressure')
            self.assertEqual(payload['measurements'], [])

    def test_failed_events_back_off_and_return_when_due(self):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.send_response(503)
                self.end_headers()

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with self.database_fixture() as directory:
                database, compressor_id = self.prepared_database(directory)
                worker = DeliveryWorker(database, config=DeliveryConfig(
                    enabled=True,
                    url=f'http://127.0.0.1:{server.server_port}/telemetry',
                    interval_seconds=5,
                ))
                event_id = database.enqueue_export(
                    event_id='retry-event', compressor_id=compressor_id,
                    payload={'event_id': 'retry-event'},
                    captured_at_utc='2026-11-05T20:00:00.000Z',
                )
                worker._deliver_batch()
                with database._connect() as connection:
                    retry = connection.execute(
                        'SELECT attempt_count, next_attempt_at_utc FROM telemetry_outbox WHERE id=?',
                        (event_id,),
                    ).fetchone()
                self.assertEqual(retry['attempt_count'], 1)
                self.assertGreater(retry['next_attempt_at_utc'], utc_now())
                self.assertEqual(database.pending_exports(), [])

                with database._connect() as connection:
                    connection.execute(
                        'UPDATE telemetry_outbox SET attempt_count=20, next_attempt_at_utc=? WHERE id=?',
                        ('2000-01-01T00:00:00.000Z', event_id),
                    )
                    connection.commit()
                worker._deliver_batch()
                with database._connect() as connection:
                    capped = connection.execute(
                        'SELECT attempt_count, next_attempt_at_utc FROM telemetry_outbox WHERE id=?',
                        (event_id,),
                    ).fetchone()
                next_try = datetime.fromisoformat(capped['next_attempt_at_utc'].replace('Z', '+00:00'))
                delay = (next_try - datetime.now(timezone.utc)).total_seconds()
                self.assertEqual(capped['attempt_count'], 21)
                self.assertGreater(delay, 3500)
                self.assertLessEqual(delay, 3600)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_backlog_warning_has_a_recovery_band(self):
        with self.database_fixture() as directory:
            database, compressor_id = self.prepared_database(directory)
            worker = DeliveryWorker(database, config=DeliveryConfig(enabled=True, url='https://example.invalid'))
            event_ids = []
            for index in range(100):
                event_id = f'queue-event-{index}'
                event_ids.append(event_id)
                database.enqueue_export(
                    event_id=event_id, compressor_id=compressor_id,
                    payload={'event_id': event_id},
                    captured_at_utc='2026-11-05T20:00:00.000Z',
                )
            self.assertEqual(worker.status()['backlog_state'], 'growing')
            for event_id in event_ids[:10]:
                database.update_export_delivery(event_id=event_id, status='acknowledged')
            self.assertEqual(worker.status()['backlog_state'], 'recovering')
            for event_id in event_ids[10:50]:
                database.update_export_delivery(event_id=event_id, status='acknowledged')
            self.assertEqual(worker.status()['backlog_state'], 'normal')

    def test_dashboard_settings_persist_without_exposing_secrets(self):
        with self.database_fixture() as directory:
            database, _compressor_id = self.prepared_database(directory)
            worker = DeliveryWorker(database, config=DeliveryConfig())
            worker.configure(
                {
                    'enabled': True,
                    'url': 'https://example.invalid/telemetry',
                    'http_method': 'PATCH',
                    'auth_mode': 'bearer',
                    'api_key_header': 'X-API-Key',
                    'timeout_seconds': 12,
                    'interval_seconds': 45,
                    'batch_size': 25,
                    'verify_tls': True,
                },
                {'bearer_token': 'secret-token', 'api_key': ''},
            )
            self.assertEqual(database.delivery_settings()['url'], 'https://example.invalid/telemetry')
            self.assertEqual(database.delivery_settings()['http_method'], 'PATCH')
            self.assertNotIn('bearer_token', database.delivery_settings())
            self.assertNotIn('secret-token', json.dumps(worker.status()))

            reloaded = DeliveryWorker(database, config=DeliveryConfig())
            reloaded.load_persisted()
            self.assertTrue(reloaded.config.enabled)
            self.assertEqual(reloaded.config.auth_mode, 'bearer')
            self.assertEqual(reloaded.config.http_method, 'PATCH')
            self.assertEqual(reloaded.config.bearer_token, 'secret-token')
            self.assertEqual(reloaded.status()['configuration_source'], 'local settings')

    def test_invalid_enabled_url_is_rejected_before_settings_or_secrets_are_saved(self):
        with self.database_fixture() as directory:
            database, _compressor_id = self.prepared_database(directory)
            worker = DeliveryWorker(database, config=DeliveryConfig())

            with self.assertRaisesRegex(ValueError, 'must not include credentials'):
                worker.configure(
                    {
                        'enabled': True,
                        'url': 'https://user:password@example.invalid/telemetry',
                        'http_method': 'POST',
                        'auth_mode': 'none',
                        'api_key_header': 'X-API-Key',
                        'timeout_seconds': 10,
                        'interval_seconds': 30,
                        'batch_size': 20,
                        'verify_tls': True,
                    },
                    {'bearer_token': '', 'api_key': ''},
                )

            self.assertEqual(database.delivery_settings(), {})
            self.assertFalse(worker._secret_path.exists())

    def test_worker_posts_batch_and_acknowledges_queue(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length', '0'))
                received.append(json.loads(self.rfile.read(length)))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with self.database_fixture() as directory:
                database, compressor_id = self.prepared_database(directory)
                worker = DeliveryWorker(database, config=DeliveryConfig(
                    enabled=True,
                    url=f'http://127.0.0.1:{server.server_port}/telemetry',
                    interval_seconds=0.05,
                    timeout_seconds=1,
                ))
                worker.enqueue_poll(
                    compressor_id=compressor_id,
                    poll_group='fast',
                    connection_state='connected',
                    observations=[self.sample_observation()],
                    started_at_utc='2026-11-05T20:00:00.000Z',
                    finished_at_utc='2026-11-05T20:00:01.000Z',
                )
                worker.start()
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline and not received:
                    time.sleep(0.02)
                worker.stop()
                self.assertTrue(received)
                self.assertEqual(received[0]['schema'], 'sullairlink.export.v1')
                self.assertEqual(database.export_summary()['acknowledged'], 1)
                self.assertIsNone(worker.status()['last_error'])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == '__main__':
    unittest.main()
