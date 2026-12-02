from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from analytics_log import AnalyticsJournal
from audit_engine import ForensicAudit


class BrokerClient:
    def __init__(self, history=None):
        self.history = list(history or [])

    def get_trades(self, _opened_only=True):
        return []

    def get_trades_history(self, _start=0, _end=0):
        return list(self.history)

    def get_symbol(self, _symbol):
        return {
            "bid": 1.1000, "ask": 1.1002, "precision": 5,
            "lotMin": 0.01, "lotMax": 10.0, "lotStep": 0.01,
        }

    def get_margin_level(self):
        return {"equity": 1000.0, "balance": 1000.0, "margin_free": 900.0}


def broker_trade(order, position, profit, comment, *, close_offset=0):
    opened_ms = int(time.time() * 1000) - 120000 - close_offset
    return {
        "order": order, "order2": 0, "position": position,
        "symbol": "EURUSD", "cmd": 0, "volume": 0.10,
        "open_price": 1.1000, "close_price": 1.1010,
        "open_time": opened_ms, "close_time": opened_ms + 60000,
        "profit": profit, "commission": -1.0, "storage": 0.0,
        "sl": 1.0950, "tp": 1.1100, "customComment": comment,
    }


class ShadowDashboardHotfixTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.analytics = AnalyticsJournal(Path(self.temp.name) / "dashboard.sqlite3")
        self.audit = ForensicAudit(self.analytics)

    def tearDown(self):
        self.temp.cleanup()

    def test_reconciliation_feeds_real_dashboard_from_broker_history(self):
        history = [
            broker_trade(1001, 5001, 21.0, "TI-V10 SMC M15 LONG", close_offset=2000),
            broker_trade(1002, 5002, -7.0, "TI-HARE10 EURUSD", close_offset=1000),
            broker_trade(1003, 5003, 99.0, "MANUAL TRADE"),
        ]
        summary = self.audit.reconcile(BrokerClient(history), history_days=90, grace_sec=0)
        dashboard = self.audit.dashboard()

        self.assertEqual(summary["synced_broker_trades"], 2)
        self.assertEqual(dashboard["broker_history_closed"], 2)
        self.assertEqual(dashboard["closed_real"], 2)
        self.assertAlmostEqual(dashboard["real_net_profit"], 12.0)
        self.assertEqual(dashboard["real_outcomes"], {"WIN": 1, "LOSS": 1})
        self.assertAlmostEqual(dashboard["pnl_by_strategy"]["SMART_MONEY"], 20.0)
        self.assertAlmostEqual(dashboard["pnl_by_strategy"]["HERMAN_RECOVERY"], -8.0)
        self.assertEqual(dashboard["real_data_source"], "BROKER_HISTORY")

    def test_linked_episode_and_broker_trade_are_not_double_counted(self):
        client = BrokerClient()
        signal = SimpleNamespace(
            side="LONG", entry=1.1002, stop=1.0950, target=1.1100, rr=1.88,
            score=82, grade="A", reason="test", quality_factors=(),
            historical_hit_rate=None, historical_sample=0,
        )
        analysis = SimpleNamespace(
            execution_tf="M15", regime="TREND", consensus="BULLISH",
            alignment=75, volatility_ratio=1.0,
        )
        decision = SimpleNamespace(allowed=True, reason="ALLOW", risk_multiplier=1.0)
        episode_id = self.audit.start_episode(
            signal_key="SMART_MONEY|EURUSD|M15|LONG|DEDUP",
            signal=signal, analysis=analysis, strategy="SMART_MONEY",
            symbol="EURUSD", mode="demo", portfolio_decision=decision,
            settings={"shadow_mode_enabled": True, "fixed_lot": 0.10},
            algorithms=[], client=client,
        )
        plan = SimpleNamespace(
            signal_key="SMART_MONEY|EURUSD|M15|LONG|DEDUP", symbol="EURUSD",
            side="LONG", volume=0.10, price=1.1002, stop=1.0950, target=1.1100,
        )
        intent = self.audit.begin_order_intent(
            episode_id, plan, strategy="SMART_MONEY", timeframe="M15",
        )
        self.audit.complete_order_intent(
            intent, SimpleNamespace(accepted=True, order=2001, status="ACCEPTED", message=""),
        )
        with self.analytics._lock, self.analytics.connection() as con:
            con.execute(
                """UPDATE trade_episodes SET real_status='CLOSED',real_position=6001,
                   real_profit=999.0 WHERE episode_id=?""",
                (episode_id,),
            )
            con.commit()
        self.analytics.upsert_broker_trades(
            [broker_trade(2001, 6001, 31.0, "TI-V10 SMC M15 LONG")],
            robot_only=True,
        )

        dashboard = self.audit.dashboard()
        self.assertEqual(dashboard["closed_real"], 1)
        self.assertEqual(dashboard["real_duplicates_avoided"], 1)
        self.assertEqual(dashboard["episode_real_fallback"], 0)
        self.assertAlmostEqual(dashboard["real_net_profit"], 30.0)

    def test_ui_has_separate_real_and_shadow_diagrams_with_empty_explanations(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "pro_ui.py").read_text(encoding="utf-8")
        for contract in (
            "shadow_pnl_donut", "shadow_deal_donut", "audit_chart_tabs",
            "REAL NET P/L · BROKER HISTORY", "SHADOW NET RESULT · R",
            "Полная сверка с брокером", "real_data_source", "Закрытые сделки брокера",
        ):
            self.assertIn(contract, source)
        controller = (root / "headless_controller.py").read_text(encoding="utf-8")
        self.assertIn("broker_closed_tree", controller)
        self.assertIn("closed_broker_trades(", controller)
        self.assertIn('terminal_only=period["terminal_only"]', controller)


if __name__ == "__main__":
    unittest.main()
