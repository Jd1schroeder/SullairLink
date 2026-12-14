import unittest
from http.server import ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

import sullairlink.web.dashboard as dashboard
from sullairlink.web.dashboard import (
    APP_HTML,
    FRONTEND_DIST,
    Handler,
    _add_history_gap_markers,
    frontend_asset,
)


class DashboardUiTests(unittest.TestCase):
    # Verify the sidebar reads the documented contiguous input clock block and decodes it.
    def test_controller_clock_uses_packed_input_registers(self):
        class ClockResponse:
            registers = [
                ((2026 - 1980) << 9) | (12 << 5) | 14,
                (14 << 6) | 30,
                (42 << 10) | 17,
            ]

            def isError(self):
                return False

        class ClockClient:
            def __init__(self, **_kwargs):
                self.read_args = None

            def connect(self):
                return True

            def read_input_registers(self, **kwargs):
                self.read_args = kwargs
                return ClockResponse()

            def close(self):
                pass

        client = ClockClient()
        with patch.object(dashboard, 'ModbusTcpClient', return_value=client):
            payload = dashboard.controller_clock_payload()

        self.assertTrue(payload['connected'])
        self.assertEqual(payload['controller_time'], '2026-12-14 14:30:42')
        self.assertEqual(client.read_args['address'], 53006)
        self.assertEqual(client.read_args['count'], 3)
        self.assertEqual(client.read_args['device_id'], dashboard.CONFIG.device_id)
        self.assertEqual(payload['raw_registers']['clock_sf'], (42 << 10) | 17)

    def test_discrete_history_payload_truncates_to_latest_events(self):
        collector = type("Collector", (), {"compressor_id": 7})()
        events = [
            {"id": 1, "captured_at_utc": "2026-12-01T00:00:00Z"},
            {"id": 2, "captured_at_utc": "2026-12-01T00:01:00Z"},
        ]
        with patch.object(dashboard, "COLLECTOR", collector), \
                patch.object(dashboard.DATABASE, "discrete_history_events", return_value=events) as query:
            payload = dashboard.discrete_history_payload(
                "2026-12-01T00:00:00Z", "2026-12-02T00:00:00Z", limit=1,
            )
        self.assertTrue(payload["truncated"])
        self.assertEqual(payload["events"], [events[1]])
        query.assert_called_once_with(
            compressor_id=7,
            start_utc="2026-12-01T00:00:00.000000Z",
            end_utc="2026-12-02T00:00:00.000000Z",
            limit=1,
        )

    def test_history_payload_exposes_rollup_extrema_and_interval_semantics(self):
        observation = {
            "captured_at_utc": "2026-12-01T00:30:00.000Z",
            "decoded_numeric": 55.0,
            "minimum_numeric": 10.0,
            "maximum_numeric": 100.0,
            "sample_count": 2,
            "source_point_count": 1,
            "source": "range_bucket",
            "bucket_seconds": 2,
            "bucket_start_utc": "2026-12-01T00:00:00.000Z",
            "bucket_end_utc": "2026-12-01T00:00:02Z",
            "source_start_utc": "2026-12-01T00:00:00Z",
            "source_end_utc": "2026-12-01T01:00:00Z",
            "source_resolution_seconds": 3600,
            "contains_rollup": 1,
            "time_semantics": "interval_average",
        }
        collector = type("Collector", (), {
            "compressor_id": 7,
            "collection_settings": lambda self: {
                "history_retention_days": 365,
                "history_interval_seconds": 30,
            },
        })()
        with patch.object(dashboard, "COLLECTOR", collector), \
                patch.object(dashboard.DATABASE, "history_observations", return_value=[observation]), \
                patch.object(dashboard.DATABASE, "history_offline_intervals", return_value=[]), \
                patch.object(dashboard.DATABASE, "counter_history_events", return_value=[]):
            payload = dashboard.history_payload(
                "package_discharge_pressure",
                "2026-12-01T00:00:00Z",
                "2026-12-02T00:00:00Z",
            )

        self.assertEqual(payload["observations"][0]["minimum_numeric"], 10.0)
        self.assertEqual(payload["observations"][0]["maximum_numeric"], 100.0)
        self.assertEqual(payload["observations"][0]["source_resolution_seconds"], 3600)
        self.assertEqual(payload["observations"][0]["time_semantics"], "interval_average")
        self.assertTrue(payload["downsampled"])

    def test_trend_gap_markers_keep_jitter_connected_and_break_long_gaps(self):
        readings = [
            {"captured_at_utc": "2026-12-01T00:00:00Z", "decoded_numeric": 1.0},
            {"captured_at_utc": "2026-12-01T00:00:35Z", "decoded_numeric": 2.0},
            {"captured_at_utc": "2026-12-01T00:05:00Z", "decoded_numeric": 3.0},
        ]
        result = _add_history_gap_markers(
            readings, [], gap_threshold_seconds=75,
        )
        markers = [row for row in result if row.get("status") == "gap"]
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]["gap_reason"], "sampling_gap")
        self.assertAlmostEqual(markers[0]["gap_seconds"], 265)

    def test_trend_gap_markers_identify_offline_poll_windows(self):
        readings = [
            {"captured_at_utc": "2026-12-01T00:00:00Z", "decoded_numeric": 1.0},
            {"captured_at_utc": "2026-12-01T00:00:35Z", "decoded_numeric": 2.0},
        ]
        intervals = [{
            "started_at_utc": "2026-12-01T00:00:10Z",
            "finished_at_utc": "2026-12-01T00:00:20Z",
        }]
        result = _add_history_gap_markers(
            readings, intervals, gap_threshold_seconds=75,
        )
        markers = [row for row in result if row.get("status") == "gap"]
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]["gap_reason"], "offline_poll")

    def test_counter_discontinuity_event_breaks_the_trend_line(self):
        readings = [
            {"captured_at_utc": "2026-12-01T00:00:00Z", "decoded_numeric": 500.0, "bucket_seconds": 1},
            {"captured_at_utc": "2026-12-01T00:05:00Z", "decoded_numeric": 5.0, "bucket_seconds": 1},
        ]
        counter_events = [{
            "captured_at_utc": "2026-12-01T00:05:00Z",
            "event_type": "counter_reset",
        }]
        result = _add_history_gap_markers(
            readings, [], gap_threshold_seconds=900,
            counter_events=counter_events,
        )
        markers = [row for row in result if row.get("status") == "gap"]
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]["gap_reason"], "counter_discontinuity")
        self.assertEqual(markers[0]["counter_event_type"], "counter_reset")

    def test_counter_history_uses_its_own_poll_interval_and_event_markers(self):
        observations = [
            {"captured_at_utc": "2026-12-01T00:00:00Z", "decoded_numeric": 500.0, "bucket_seconds": 1},
            {"captured_at_utc": "2026-12-01T00:05:00Z", "decoded_numeric": 5.0, "bucket_seconds": 1},
        ]
        event = {
            "id": 1,
            "captured_at_utc": "2026-12-01T00:05:00Z",
            "event_type": "counter_reset",
            "previous_value": 500.0,
            "current_value": 5.0,
            "delta_value": -495.0,
            "details": {},
            "register_key": "motor_starts",
            "description": "Motor starts",
            "unit": "count",
        }
        collector = type("Collector", (), {
            "compressor_id": 7,
            "collection_settings": lambda self: {
                "history_retention_days": 365,
                "history_interval_seconds": 30,
                "counter_interval_seconds": 300,
            },
        })()
        with patch.object(dashboard, "COLLECTOR", collector), \
                patch.object(dashboard.DATABASE, "history_observations", return_value=observations), \
                patch.object(dashboard.DATABASE, "history_offline_intervals", return_value=[]), \
                patch.object(dashboard.DATABASE, "counter_history_events", return_value=[event]):
            payload = dashboard.history_payload(
                "motor_starts",
                "2026-12-01T00:00:00Z",
                "2026-12-01T00:10:00Z",
            )

        self.assertEqual(payload["expected_interval_seconds"], 300)
        self.assertEqual(payload["counter_events"], [event])
        markers = [row for row in payload["observations"] if row.get("status") == "gap"]
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]["gap_reason"], "counter_discontinuity")

    def test_server_requires_the_built_pilot_dashboard(self):
        self.assertIn('/assets/', APP_HTML)
        self.assertNotIn('dashboard_html', APP_HTML)

    def test_built_vue_assets_are_available_to_python_server(self):
        self.assertIn('/assets/', APP_HTML)
        asset = next(FRONTEND_DIST.glob('assets/*.js'))
        self.assertIsNotNone(frontend_asset(f'/assets/{asset.name}'))
        self.assertIsNone(frontend_asset('/assets/../index.html'))
        built_js = '\n'.join(path.read_text(encoding='utf-8') for path in FRONTEND_DIST.glob('assets/*.js'))
        self.assertIn('Data export', built_js)
        self.assertIn('Configure data export', built_js)
        self.assertIn('HTTP method', built_js)
        self.assertIn('Minimum to maximum range', built_js)
        self.assertIn('Interval average', built_js)
        self.assertIn('State, mode, and fault transitions', built_js)
        self.assertIn('Counter events', built_js)
        self.assertIn('Likely 32-bit counter rollover', built_js)
        self.assertNotIn('/api/extended', built_js)
        self.assertNotIn('/api/vfd-scan', built_js)

    def test_legacy_scan_api_routes_are_retired(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for route in ('/api/extended', '/api/vfd-scan'):
                with self.subTest(route=route), self.assertRaises(HTTPError) as response:
                    urlopen(f'http://127.0.0.1:{server.server_port}{route}', timeout=2)
                self.assertEqual(response.exception.code, 404)
                response.exception.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_history_api_forwards_an_explicit_time_range(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        start = '2026-12-01T00:00:00.000Z'
        end = '2026-12-08T00:00:00.000Z'
        try:
            with patch.object(dashboard, 'history_payload', return_value={
                'range': {'start_utc': start, 'end_utc': end},
                'observations': [],
            }) as history_payload:
                with urlopen(
                    f'http://127.0.0.1:{server.server_port}/api/history'
                    f'?key=package_discharge_pressure&start={start}&end={end}',
                    timeout=2,
                ) as response:
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.headers.get_content_type(), 'application/json')
                    self.assertIn(start, response.read().decode('utf-8'))
                history_payload.assert_called_once_with(
                    'package_discharge_pressure', start, end,
                )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_discrete_history_api_forwards_time_range(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        start = '2026-12-01T00:00:00.000Z'
        end = '2026-12-08T00:00:00.000Z'
        try:
            with patch.object(dashboard, 'discrete_history_payload', return_value={
                'range': {'start_utc': start, 'end_utc': end},
                'events': [],
                'event_count': 0,
            }) as discrete_history:
                with urlopen(
                    f'http://127.0.0.1:{server.server_port}/api/discrete-history'
                    f'?start={start}&end={end}',
                    timeout=2,
                ) as response:
                    self.assertEqual(response.status, 200)
                    self.assertIn(start, response.read().decode('utf-8'))
                discrete_history.assert_called_once_with(start, end)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == '__main__':
    unittest.main()
