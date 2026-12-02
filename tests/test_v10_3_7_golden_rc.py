import gc
import tempfile
import unittest
import warnings
from pathlib import Path

from analytics_log import AnalyticsJournal

ROOT = Path(__file__).resolve().parents[1]


class GoldenRcQualityTests(unittest.TestCase):
    def test_runtime_version_metadata_is_synchronized(self):
        self.assertIn('VERSION = "10.4.4"', (ROOT / 'app.py').read_text(encoding='utf-8'))
        self.assertIn('VERSION = "10.4.4"', (ROOT / 'pro_ui.py').read_text(encoding='utf-8'))
        self.assertIn('MARK 2 PRO v10.4.2', (ROOT / 'audit_engine.py').read_text(encoding='utf-8'))
        self.assertIn('MARK 2 PRO v10.4.4', (ROOT / 'headless_controller.py').read_text(encoding='utf-8'))

    def test_xapi_app_name_no_longer_identifies_v9(self):
        source = (ROOT / 'xapi_client.py').read_text(encoding='utf-8')
        self.assertNotIn('Mark 2 9.0.2', source)
        self.assertIn('Mark 2 Pro 10.4.4', source)

    def test_analytics_connections_do_not_emit_resource_warning(self):
        gc.collect()
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 'qa.sqlite3'
            with warnings.catch_warnings(record=True) as captured:
                warnings.simplefilter('always', ResourceWarning)
                j = AnalyticsJournal(db)
                j.record_event('QA', {'ok': True})
                self.assertEqual(len(j.recent_events()), 1)
                j = None
                gc.collect()
            leaks = [w for w in captured if issubclass(w.category, ResourceWarning)]
            self.assertEqual(leaks, [], [str(w.message) for w in leaks])


if __name__ == '__main__':
    unittest.main()
