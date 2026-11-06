import unittest

from sullairlink.web.templates import dashboard_html
from sullairlink.web.dashboard import APP_HTML, FRONTEND_DIST, frontend_asset


class DashboardUiTests(unittest.TestCase):
    def test_dashboard_contains_structured_views_and_theme_tokens(self):
        html = dashboard_html()
        for view in ('overview', 'trends', 'registers', 'diagnostics', 'identity', 'settings'):
            self.assertIn(f'view-{view}', html)
        for token in ('--bg:#0b1118', '--panel:#151f2b', '--cyan:#35b9d4'):
            self.assertIn(token, html)
        self.assertIn('/api/history?key=', html)
        self.assertIn('/api/register-preview?key=', html)
        self.assertIn('registerPageSize:50', html)
        self.assertIn('All categories', html)
        self.assertIn("state.historyRequested", html)
        self.assertIn("package_discharge_pressure", html)
        self.assertIn('captured_at_utc', html)
        self.assertIn('toLocaleTimeString', html)

    def test_built_vue_assets_are_available_to_python_server(self):
        self.assertIn('/assets/', APP_HTML)
        asset = next(FRONTEND_DIST.glob('assets/*.js'))
        self.assertIsNotNone(frontend_asset(f'/assets/{asset.name}'))
        self.assertIsNone(frontend_asset('/assets/../index.html'))
        built_js = '\n'.join(path.read_text(encoding='utf-8') for path in FRONTEND_DIST.glob('assets/*.js'))
        self.assertIn('Data delivery', built_js)
        self.assertIn('Configure remote delivery', built_js)
        self.assertIn('HTTP method', built_js)


if __name__ == '__main__':
    unittest.main()
