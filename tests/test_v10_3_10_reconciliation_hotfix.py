from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from analytics_log import AnalyticsJournal
from audit_engine import ForensicAudit


class FakeClient:
    def __init__(self):
        self.open_trades = []
        self.history = []

    def get_trades(self, _opened_only=True):
        return list(self.open_trades)

    def get_trades_history(self, _start=0, _end=0):
        return list(self.history)


def _plan(key: str, price: float = 154.640):
    return SimpleNamespace(
        signal_key=key,
        symbol="USDJPY",
        side="LONG",
        volume=0.04,
        price=price,
        stop=152.132,
        target=154.891,
    )


def _broker_trade(*, order: int, position: int, order2: int, open_ms: int, close_ms: int = 0):
    return {
        "order": order,
        "order2": order2,
        "position": position,
        "symbol": "USDJPY",
        "cmd": 0,
        "volume": 0.04,
        "open_price": 154.640,
        "open_time": open_ms,
        "close_time": close_ms,
        "close_price": 154.891 if close_ms else 0.0,
        "profit": 10.0 if close_ms else 0.0,
        "commission": -0.2 if close_ms else 0.0,
        "storage": 0.0,
        "sl": 152.132,
        "tp": 154.891,
        "customComment": "TI-GRID5 AGGRES ATR LONG L0",
    }


class ReconciliationHotfixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.analytics = AnalyticsJournal(Path(self.tmp.name) / "audit.sqlite3")
        self.audit = ForensicAudit(self.analytics)
        self.client = FakeClient()

    def tearDown(self):
        self.tmp.cleanup()

    def _episode(self, suffix: str) -> str:
        signal = SimpleNamespace(
            side="LONG", entry=154.640, stop=152.132, target=154.891, rr=0.10,
            score=74, grade="B", reason="Grid seed", quality_factors=(),
            historical_hit_rate=60.0, historical_sample=20,
        )
        analysis = SimpleNamespace(
            execution_tf="M30", regime="RANGE", consensus="BULLISH",
            alignment=60, volatility_ratio=1.0,
        )
        decision = SimpleNamespace(allowed=True, reason="ALLOW", risk_multiplier=1.0)
        return self.audit.start_episode(
            signal_key=f"episode-{suffix}", signal=signal, analysis=analysis,
            strategy="GRID_MARTINGALE", symbol="USDJPY", mode="real",
            portfolio_decision=decision, settings={}, algorithms=[], client=None,
        )

    def test_closed_trade_matches_persisted_broker_position_when_history_order_changes(self):
        episode = self._episode("one")
        plan = _plan("GRID_MARTINGALE|USDJPY|LONG|L0")
        intent = self.audit.begin_order_intent(episode, plan, strategy="GRID_MARTINGALE", timeframe="M30")
        self.audit.complete_order_intent(
            intent,
            SimpleNamespace(accepted=True, order=460560276, status="ACCEPTED", message="", plan=plan),
        )

        # xAPI open trade can expose the acknowledgement order and lets MARK learn
        # the stable position identifier.
        self.client.open_trades = [
            _broker_trade(order=460560276, position=460560277, order2=0, open_ms=1_786_940_002_931)
        ]
        opened = self.audit.reconcile(self.client, history_days=90, grace_sec=0)
        self.assertEqual(opened["matched"], 1)
        self.assertEqual(opened["critical"], 0)

        # Closed history may expose a different order number while retaining the
        # same position id. This is the production pattern from the 2026-09-14 report.
        self.client.open_trades = []
        self.client.history = [
            _broker_trade(
                order=152577760,
                position=460560277,
                order2=460560279,
                open_ms=1_786_940_002_931,
                close_ms=1_786_942_882_293,
            )
        ]
        closed = self.audit.reconcile(self.client, history_days=90, grace_sec=0)
        self.assertEqual(closed["matched"], 1)
        self.assertEqual(closed["critical"], 0)
        issue_types = {row["issue_type"] for row in self.audit.reconciliation_issues(20)}
        self.assertNotIn("LOST_ORDER", issue_types)
        self.assertNotIn("UNTRACKED_BROKER_TRADE", issue_types)
        with self.analytics._lock, self.analytics.connection() as con:
            row = con.execute("SELECT state,broker_position FROM order_intents WHERE intent_id=?", (intent,)).fetchone()
        self.assertEqual(row["state"], "CLOSED")
        self.assertEqual(int(row["broker_position"]), 460560277)

    def test_sequential_closed_reuse_of_grid_level_key_is_not_duplicate(self):
        key = "GRID_MARTINGALE|USDJPY|LONG|L0"
        scenarios = [
            ("first", 460560276, 460560277, 152577760, 460560279, 1_786_940_002_931, 1_786_942_882_293),
            ("second", 460564351, 460564352, 152580169, 460570786, 1_786_943_334_657, 1_786_946_140_190),
        ]
        history = []
        for suffix, ack_order, position, hist_order, order2, open_ms, close_ms in scenarios:
            episode = self._episode(suffix)
            plan = _plan(key)
            intent = self.audit.begin_order_intent(episode, plan, strategy="GRID_MARTINGALE", timeframe="M30")
            self.audit.complete_order_intent(
                intent,
                SimpleNamespace(accepted=True, order=ack_order, status="ACCEPTED", message="", plan=plan),
            )
            self.client.open_trades = [_broker_trade(order=ack_order, position=position, order2=0, open_ms=open_ms)]
            first = self.audit.reconcile(self.client, history_days=90, grace_sec=0)
            self.assertEqual(first["critical"], 0)
            history.append(_broker_trade(order=hist_order, position=position, order2=order2, open_ms=open_ms, close_ms=close_ms))
            self.client.open_trades = []
            self.client.history = list(history)
            final = self.audit.reconcile(self.client, history_days=90, grace_sec=0)
            self.assertEqual(final["critical"], 0)

        latest_types = {row["issue_type"] for row in self.audit.reconciliation_issues(50)}
        self.assertNotIn("DUPLICATE_LOCAL_INTENT", latest_types)
        self.assertNotIn("LOST_ORDER", latest_types)


    def test_existing_stale_open_intents_from_report_heal_in_one_reconcile(self):
        key = "GRID_MARTINGALE|USDJPY|LONG|L0"
        rows = [
            ("stale1", 460560276, 460560277, 152577760, 460560279, 1_786_940_002_931, 1_786_942_882_293),
            ("stale2", 460564351, 460564352, 152580169, 460570786, 1_786_943_334_657, 1_786_946_140_190),
        ]
        history = []
        for suffix, ack_order, position, hist_order, order2, open_ms, close_ms in rows:
            episode = self._episode(suffix)
            plan = _plan(key)
            intent = self.audit.begin_order_intent(episode, plan, strategy="GRID_MARTINGALE", timeframe="M30")
            self.audit.complete_order_intent(
                intent, SimpleNamespace(accepted=True, order=ack_order, status="ACCEPTED", message="", plan=plan)
            )
            # Reproduce the persisted state from the user's 2026-09-14 report:
            # the stable broker position was learned while the intent remained OPEN.
            with self.analytics._lock, self.analytics.connection() as con:
                con.execute(
                    "UPDATE order_intents SET state='OPEN',broker_position=? WHERE intent_id=?",
                    (position, intent),
                )
                con.commit()
            history.append(_broker_trade(
                order=hist_order, position=position, order2=order2,
                open_ms=open_ms, close_ms=close_ms,
            ))

        self.client.history = history
        summary = self.audit.reconcile(self.client, history_days=90, grace_sec=0)
        self.assertEqual(summary["matched"], 2)
        self.assertEqual(summary["critical"], 0)
        with self.analytics._lock, self.analytics.connection() as con:
            states = [r[0] for r in con.execute("SELECT state FROM order_intents ORDER BY created_utc").fetchall()]
        self.assertEqual(states, ["CLOSED", "CLOSED"])
        run_id = summary["run_id"]
        issue_types = {
            row["issue_type"] for row in self.audit.reconciliation_issues(50)
            if row["run_id"] == run_id
        }
        self.assertNotIn("DUPLICATE_LOCAL_INTENT", issue_types)
        self.assertNotIn("LOST_ORDER", issue_types)

    def test_fast_closed_trade_matches_unique_signature_without_known_position(self):
        signal = SimpleNamespace(
            side="SHORT", entry=7609.0, stop=7613.3, target=7585.4, rr=2.0,
            score=90, grade="A", reason="Old Money", quality_factors=(),
            historical_hit_rate=60.0, historical_sample=50,
        )
        analysis = SimpleNamespace(
            execution_tf="M5", regime="TREND", consensus="BEARISH",
            alignment=75, volatility_ratio=1.0,
        )
        decision = SimpleNamespace(allowed=True, reason="ALLOW", risk_multiplier=1.0)
        episode = self.audit.start_episode(
            signal_key="old-us500-fast-close", signal=signal, analysis=analysis,
            strategy="OLD_MONEY", symbol="US500", mode="real",
            portfolio_decision=decision, settings={}, algorithms=[], client=None,
        )
        plan = SimpleNamespace(
            signal_key="OLD_MONEY|US500|M5|SHORT|1789375500000|7604",
            symbol="US500", side="SHORT", volume=0.05, price=7609.0,
            stop=7613.3, target=7585.4,
        )
        intent = self.audit.begin_order_intent(
            episode, plan, strategy="OLD_MONEY", timeframe="M5",
            expected_comment="TI-V9 OLD M5",
        )
        self.audit.complete_order_intent(
            intent, SimpleNamespace(accepted=True, order=461392845, status="ACCEPTED", message="", plan=plan),
        )
        # Production pattern from the user's 2026-09-15 report: the trade
        # opened and closed before reconciliation, so broker_position was never
        # learned. Closed history has unrelated order IDs but a unique matching
        # symbol/side/volume/time/comment signature.
        with self.analytics._lock, self.analytics.connection() as con:
            created = con.execute(
                "SELECT created_utc FROM order_intents WHERE intent_id=?", (intent,)
            ).fetchone()[0]
        from datetime import datetime
        open_ms = int(datetime.fromisoformat(created).timestamp() * 1000)
        self.client.history = [{
            "order": 152914355, "order2": 461392847, "position": 461392846,
            "symbol": "US500", "cmd": 1, "volume": 0.05,
            "open_price": 7609.2, "open_time": open_ms - 6,
            "close_time": open_ms + 61_000, "close_price": 7613.3,
            "profit": -10.0, "commission": -1.39, "storage": 0.0,
            "sl": 7613.3, "tp": 7585.4,
            "customComment": "TI-V9 OLD M5 SHORT Q90",
        }]
        summary = self.audit.reconcile(self.client, history_days=90, grace_sec=0)
        self.assertEqual(summary["matched"], 1)
        self.assertEqual(summary["critical"], 0)
        run_id = summary["run_id"]
        issue_types = {
            row["issue_type"] for row in self.audit.reconciliation_issues(50)
            if row["run_id"] == run_id
        }
        self.assertNotIn("LOST_ORDER", issue_types)
        self.assertNotIn("UNTRACKED_BROKER_TRADE", issue_types)
        with self.analytics._lock, self.analytics.connection() as con:
            fixed = con.execute(
                "SELECT state,broker_position FROM order_intents WHERE intent_id=?", (intent,)
            ).fetchone()
        self.assertEqual(fixed["state"], "CLOSED")
        self.assertEqual(int(fixed["broker_position"]), 461392846)


    def test_true_simultaneous_duplicate_still_blocks(self):
        episode = self._episode("dup")
        plan = _plan("GRID_MARTINGALE|USDJPY|LONG|L0")
        for order in (1, 2):
            intent = self.audit.begin_order_intent(episode, plan, strategy="GRID_MARTINGALE", timeframe="M30")
            self.audit.complete_order_intent(
                intent,
                SimpleNamespace(accepted=True, order=order, status="ACCEPTED", message="", plan=plan),
            )
        summary = self.audit.reconcile(self.client, history_days=90, grace_sec=0)
        self.assertGreaterEqual(summary["critical"], 3)
        issue_types = {row["issue_type"] for row in self.audit.reconciliation_issues(20)}
        self.assertIn("DUPLICATE_LOCAL_INTENT", issue_types)
        self.assertIn("LOST_ORDER", issue_types)


if __name__ == "__main__":
    unittest.main()
