import unittest

from sullairlink.web.templates import dashboard_html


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


if __name__ == '__main__':
    unittest.main()
