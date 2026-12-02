import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from analytics_log import AnalyticsJournal
from models import MTFAnalysis, Signal
from portfolio_intelligence import PortfolioIntelligenceEngine, apply_portfolio_decision, symbol_cluster
from risk_manager import strategy_risk_budget
from settings import DEFAULT
from trading import TradeJournal
from grid_martingale import GridMartingaleController
from strategy_engines import detect_grid_seed_signals
from tests.test_suite import FakeGridClient, grid_test_candles


def analysis(regime="RANGE", vol=1.0, align=70, consensus="RANGE"):
    return MTFAnalysis({"D1": consensus, "H4": consensus, "M15": consensus}, consensus, align, regime, vol, "M15", "test")


def signal(score=85, side="LONG"):
    return Signal(side, 10, 10, 100.0, 98.0, 104.0, 2.0, score, 99.0, 98.5, None, None, "test")


class PortfolioIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = PortfolioIntelligenceEngine()
        self.s = dict(DEFAULT)
        self.s.update({
            "reference_deposit": 10000.0,
            "portfolio_risk_pct": 2.0,
            "enabled_strategies": ["SMART_MONEY", "HERMAN_RECOVERY"],
            "risk_allocation_mode": "equal",
            "max_risk_per_trade_pct": 5.0,
        })
        self.margin = {"balance": 10000.0, "equity": 10000.0, "margin": 500.0, "margin_free": 9500.0}

    def test_cluster_mapping(self):
        self.assertEqual(symbol_cluster("US500.IND"), "US_EQUITY")
        self.assertEqual(symbol_cluster("US100"), "US_EQUITY")
        self.assertEqual(symbol_cluster("EURUSD.STP"), "USD_FX")
        self.assertEqual(symbol_cluster("XAUUSD"), "PRECIOUS_METALS")

    def test_pie_never_increases_risk_budget(self):
        d = self.engine.evaluate(self.s, "EURUSD", "SMART_MONEY", analysis("TREND", 1.1, 80, "BULLISH"), signal(90), [], self.margin)
        self.assertTrue(d.allowed)
        self.assertLessEqual(d.risk_multiplier, 1.0)
        base = strategy_risk_budget(self.s, "SMART_MONEY", 10000).strategy_risk_amount
        adjusted = strategy_risk_budget(apply_portfolio_decision(self.s, d), "SMART_MONEY", 10000).strategy_risk_amount
        self.assertLessEqual(adjusted, base)

    def test_high_vol_blocks_new_recovery_start(self):
        d = self.engine.evaluate(self.s, "GOLD", "HERMAN_RECOVERY", analysis("HIGH_VOL", 1.8, 80, "BULLISH"), signal(88), [], self.margin)
        self.assertFalse(d.allowed)
        self.assertIn("HIGH_VOL", d.reason)

    def test_high_vol_existing_recovery_remains_manageable(self):
        rows = [{"symbol":"GOLD", "cmd":0, "closed":False, "customComment":"TI-HARE7 Luiza Neutral LONG L0"}]
        d = self.engine.evaluate(self.s, "GOLD", "HERMAN_RECOVERY", analysis("HIGH_VOL", 1.8, 80, "BULLISH"), None, rows, self.margin)
        self.assertTrue(d.existing_basket)
        self.assertTrue(d.allowed)
        self.assertLess(d.risk_multiplier, 1.0)

    def test_cluster_cap_blocks_new_correlated_basket(self):
        s = dict(self.s); s["portfolio_max_cluster_baskets"] = 2
        rows = [
            {"symbol":"US500", "cmd":0, "closed":False, "customComment":"TI-V5 SMC LONG"},
            {"symbol":"US100", "cmd":0, "closed":False, "customComment":"TI-V5 OLD LONG"},
        ]
        d = self.engine.evaluate(s, "US500.CASH", "HERMAN_RECOVERY", analysis("RANGE", .9, 30), signal(90), rows, self.margin)
        self.assertFalse(d.allowed)
        self.assertIn("Cluster", d.reason)


    def test_grid_controller_honors_portfolio_block_for_new_basket(self):
        client = FakeGridClient()
        s = dict(DEFAULT)
        s.update({
            "grid_risk_from_deposit":False,"auto_risk_from_deposit":False,"grid_min_quality":60,
            "portfolio_allow_new_risk":False,"portfolio_intelligence_reason":"PIE TEST BLOCK",
            "grid_max_margin_use_pct":30.0,"grid_max_spread_pct":0.3,
        })
        seed = detect_grid_seed_signals(grid_test_candles(), "RANGE", s)[-1]
        with tempfile.TemporaryDirectory() as td:
            ctrl=GridMartingaleController(client,TradeJournal(Path(td)/"g.jsonl"))
            actions=ctrl.process("TEST",grid_test_candles(),seed,s,"demo",real_armed=False,news_blocked=False)
            self.assertTrue(actions)
            self.assertEqual(actions[0].kind,"BLOCK")
            self.assertFalse(client.trades)

    def test_grid_controller_blocks_new_level_but_keeps_existing_basket(self):
        client = FakeGridClient()
        client.trades=[{
            "symbol":"TEST","cmd":0,"volume":0.01,"open_price":101.0,"open_time":1,"position":900,"order":900,
            "profit":-5.0,"storage":0.0,"commission":0.0,"customComment":"TI-GRID5 LONG L0","closed":False,"sl":96.0,"tp":101.5,
        }]
        s=dict(DEFAULT)
        s.update({
            "grid_risk_from_deposit":False,"auto_risk_from_deposit":False,"grid_spacing_atr":0.5,
            "grid_max_levels":4,"grid_max_margin_use_pct":30.0,"grid_max_spread_pct":0.3,
            "portfolio_allow_new_risk":False,"portfolio_intelligence_reason":"PIE EXISTING BLOCK",
        })
        with tempfile.TemporaryDirectory() as td:
            ctrl=GridMartingaleController(client,TradeJournal(Path(td)/"g.jsonl"))
            actions=ctrl.process("TEST",grid_test_candles(),None,s,"demo",real_armed=False,news_blocked=False)
            self.assertTrue(actions)
            self.assertEqual(actions[0].kind,"BLOCK")
            self.assertEqual(len([x for x in client.trades if not x.get("closed")]),1)

    def test_account_drawdown_hard_stop_blocks_new_risk(self):
        m = {"balance":10000.0,"equity":8800.0,"margin":500.0,"margin_free":8300.0}
        d = self.engine.evaluate(self.s, "EURUSD", "SMART_MONEY", analysis("TREND",1.0,80,"BULLISH"), signal(90), [], m)
        self.assertFalse(d.allowed)
        self.assertGreaterEqual(d.drawdown_pct, 10.0)


class AnalyticsTests(unittest.TestCase):
    def test_tradejournal_forwards_execution_to_sqlite(self):
        with tempfile.TemporaryDirectory() as td:
            a = AnalyticsJournal(Path(td)/"a.sqlite3")
            j = TradeJournal(Path(td)/"trades.jsonl", analytics=a)
            j.append({"utc":"2026-01-01T00:00:00+00:00","accepted":True,"status":"ACCEPTED","strategy":"SMART_MONEY","symbol":"EURUSD","side":"LONG","mode":"demo"})
            events = a.recent_events(10)
            self.assertEqual(events[0]["event_type"], "EXECUTION")
            self.assertEqual(events[0]["strategy"], "SMART_MONEY")

    def test_broker_reconciliation_and_report_export(self):
        with tempfile.TemporaryDirectory() as td:
            a = AnalyticsJournal(Path(td)/"a.sqlite3")
            rows = [
                {"position":1,"order":10,"order2":11,"cmd":0,"symbol":"EURUSD","volume":0.1,"open_time":1000,"close_time":2000,
                 "open_price":1.1,"close_price":1.11,"profit":100,"commission":-2,"storage":-1,"sl":1.09,"tp":1.11,"customComment":"TI-V5 SMC LONG","comment":""},
                {"position":2,"order":20,"order2":21,"cmd":1,"symbol":"GOLD","volume":0.1,"open_time":3000,"close_time":4000,
                 "open_price":2000,"close_price":2010,"profit":-50,"commission":-2,"storage":0,"sl":2020,"tp":1980,"customComment":"TI-HARE7 Luiza Slow SHORT L0","comment":""},
                {"position":3,"order":30,"order2":31,"cmd":0,"symbol":"EURUSD","volume":0.1,"open_time":5000,"close_time":6000,
                 "open_price":1.1,"close_price":1.2,"profit":999,"commission":0,"storage":0,"customComment":"manual","comment":""},
            ]
            self.assertEqual(a.upsert_broker_trades(rows, robot_only=True), 2)
            a.record_event("PORTFOLIO_DECISION", {"score":70,"risk_multiplier":.7,"adjusted_strategy_budget":70,"cluster":"USD_FX"},
                           strategy="SMART_MONEY",symbol="EURUSD",regime="TREND",decision="ALLOW",reason="test")
            out=Path(td)/"report.zip"
            meta=a.export_report(out,settings_snapshot={"reference_deposit":10000})
            self.assertEqual(meta["summary"]["closed_trades"],2)
            self.assertAlmostEqual(meta["summary"]["net_profit"],45.0)
            self.assertTrue(out.exists())
            with zipfile.ZipFile(out) as z:
                names=set(z.namelist())
                self.assertIn("report.html",names)
                self.assertIn("broker_trades.csv",names)
                self.assertIn("portfolio_decisions.csv",names)
                self.assertIn("signals.csv",names)
                self.assertIn("executions.csv",names)
                self.assertIn("recovery_events.csv",names)
                self.assertIn("event_type_summary.csv",names)
                self.assertIn("decision_reason_summary.csv",names)
                pie_csv=z.read("portfolio_decisions.csv").decode("utf-8-sig")
                self.assertIn("risk_multiplier", pie_csv)
                manifest=json.loads(z.read("report_manifest.json").decode("utf-8"))
                self.assertEqual(manifest["summary"]["closed_trades"],2)


if __name__ == "__main__":
    unittest.main()
