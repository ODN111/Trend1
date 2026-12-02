import copy
import json
import tempfile
import unittest
from pathlib import Path
from analytics_log import AnalyticsJournal
from audit_engine import ForensicAudit


class SplitCloseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.journal = AnalyticsJournal(Path(self.tmp.name) / 'audit.sqlite3')
        self.audit = ForensicAudit(self.journal)
        self.fixture = json.loads((Path(__file__).parent / 'fixtures/split_close_20260917.json').read_text())
        self.history = copy.deepcopy(self.fixture['history'])
        self.open_rows = []
        with self.journal.connection() as con:
            for table, data in [('order_intents', self.fixture['intent']), ('trade_episodes', self.fixture['episode'])]:
                cols = {r[1] for r in con.execute('PRAGMA table_info(' + table + ')')}
                row = {k: v for k,v in data.items() if k in cols}
                row.update(settings_json='{}', algorithms_json='[]')
                if table == 'trade_episodes': row.update(signal_json='{}')
                con.execute('INSERT INTO '+table+' ('+','.join(row)+') VALUES ('+','.join('?' for _ in row)+')',list(row.values()))
            con.commit()

    def tearDown(self):
        self.tmp.cleanup()

    def get_trades(self, opened): return self.open_rows
    def get_trades_history(self, start, end): return self.history

    def run_reconcile(self):
        result = self.audit.reconcile(self, grace_sec=0)
        issues = [r for r in self.audit.reconciliation_issues(100) if r['run_id']==result['run_id']]
        return result, {r['issue_type'] for r in issues}

    def test_report_position_heals_and_sums_all_fills(self):
        for _ in range(2):
            result, issues = self.run_reconcile()
            self.assertEqual(result['critical'], 0)
            self.assertEqual(result['matched'], 1)
            self.assertEqual(issues, set())
            with self.journal.connection() as con:
                intent = con.execute('SELECT * FROM order_intents').fetchone()
                episode = con.execute('SELECT * FROM trade_episodes').fetchone()
                self.assertEqual(intent['state'], 'CLOSED')
                self.assertEqual(episode['real_status'], 'CLOSED')
                self.assertAlmostEqual(episode['real_profit'], 56.46)
                self.assertEqual(episode['real_position'], 461926984)
                self.assertEqual(con.execute('SELECT COUNT(*) FROM broker_trades').fetchone()[0], 5)
                self.assertAlmostEqual(episode['real_close_price'], sum(r['close_price'] for r in self.history)/5)

    def assert_blocked(self):
        result, issues = self.run_reconcile()
        self.assertGreater(result['critical'], 0)
        with self.journal.connection() as con:
            self.assertNotEqual(con.execute('SELECT state FROM order_intents').fetchone()[0], 'CLOSED')

    def test_latest_risk_snapshot_recovers_without_deleting_old_issues(self):
        from unittest.mock import patch
        from global_risk import GlobalRiskKernel
        with patch('audit_engine._coalesce_closed_fills', side_effect=lambda rows, intents: rows):
            broken, _ = self.run_reconcile()
        self.assertEqual(broken['critical'], 2)
        self.assertEqual(GlobalRiskKernel._latest_anomalies(self.audit)['critical_anomalies'], 2)
        repaired, _ = self.run_reconcile()
        self.assertEqual(repaired['critical'], 0)
        self.assertEqual(GlobalRiskKernel._latest_anomalies(self.audit)['critical_anomalies'], 0)
        self.assertTrue(any(r['run_id'] == broken['run_id'] for r in self.audit.reconciliation_issues(100)))

    def test_overfilled_volume_stays_blocked(self):
        self.history[0]['volume'] = .2
        self.assert_blocked()

    def test_missing_fill_stays_blocked(self):
        self.history.pop()
        self.assert_blocked()

    def test_repeated_fill_id_stays_blocked(self):
        self.history[0]['order'] = self.history[1]['order']
        self.assert_blocked()

    def test_distinct_position_same_signature_stays_blocked(self):
        self.history[0]['position'] += 10
        self.assert_blocked()

    def test_inconsistent_open_price_stays_blocked(self):
        self.history[0]['open_price'] += 1
        self.assert_blocked()

    def test_nonfinite_volume_stays_blocked(self):
        self.history[0]['volume'] = float('nan')
        self.assert_blocked()

    def test_live_residual_stays_blocked(self):
        self.open_rows = [dict(self.history[0], volume=.1, close_time=0, closed=False)]
        self.assert_blocked()

    def test_two_local_owners_stay_blocked(self):
        with self.journal.connection() as con:
            row = dict(con.execute('SELECT * FROM order_intents').fetchone())
            row['intent_id'] += '-SECOND'
            con.execute('INSERT INTO order_intents ('+','.join(row)+') VALUES ('+','.join('?' for _ in row)+')',list(row.values()))
            con.commit()
        self.assert_blocked()

    def test_unknown_position_stays_blocked(self):
        with self.journal.connection() as con:
            con.execute('UPDATE order_intents SET broker_position=0')
            con.commit()
        self.assert_blocked()

    def test_history_order_does_not_change_result(self):
        self.history.reverse()
        result, _ = self.run_reconcile()
        self.assertEqual(result['critical'], 0)
        with self.journal.connection() as con:
            self.assertAlmostEqual(con.execute('SELECT real_profit FROM trade_episodes').fetchone()[0], 56.46)

if __name__ == '__main__': unittest.main()
