import unittest
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen

from sullairlink.web.dashboard import APP_HTML, FRONTEND_DIST, Handler, frontend_asset


class DashboardUiTests(unittest.TestCase):
    def test_server_requires_the_built_pilot_dashboard(self):
        self.assertIn('/assets/', APP_HTML)
        self.assertNotIn('dashboard_html', APP_HTML)

    def test_built_vue_assets_are_available_to_python_server(self):
        self.assertIn('/assets/', APP_HTML)
        asset = next(FRONTEND_DIST.glob('assets/*.js'))
        self.assertIsNotNone(frontend_asset(f'/assets/{asset.name}'))
        self.assertIsNone(frontend_asset('/assets/../index.html'))
        built_js = '\n'.join(path.read_text(encoding='utf-8') for path in FRONTEND_DIST.glob('assets/*.js'))
        self.assertIn('Data delivery', built_js)
        self.assertIn('Configure remote delivery', built_js)
        self.assertIn('HTTP method', built_js)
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


if __name__ == '__main__':
    unittest.main()
