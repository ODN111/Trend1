from __future__ import annotations

import json
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

from analytics_log import AnalyticsJournal
from audit_engine import ForensicAudit


class FakeClient:
    def __init__(self):
        self.bid = 1.1000
        self.ask = 1.1002
        self.open_trades = []
        self.history = []
        self.trade_commands = 0

    def get_symbol(self, _symbol):
        return {
            "bid": self.bid, "ask": self.ask, "precision": 5,
            "lotMin": 0.01, "lotMax": 10.0, "lotStep": 0.01,
        }

    def get_margin_level(self):
        return {"equity": 1000.0, "balance": 1000.0, "margin_free": 900.0}

    def get_profit_calculation(self, _symbol, cmd, volume, open_price, close_price):
        direction = 1.0 if int(cmd) == 0 else -1.0
        return direction * (float(close_price) - float(open_price)) * float(volume) * 100000.0

    def get_trades(self, _opened_only=True):
        return list(self.open_trades)

    def get_trades_history(self, _start=0, _end=0):
        return list(self.history)

    def trade_transaction(self, **_kwargs):
        self.trade_commands += 1
        raise AssertionError("Shadow Mode must never call trade_transaction")


def signal(key="signal"):
    del key
    return SimpleNamespace(
        side="LONG", entry=1.1002, stop=1.0950, target=1.1100, rr=1.88,
        score=82, grade="A", reason="SMC displacement + retrace",
        quality_factors=("Displacement", "MTF alignment"),
        historical_hit_rate=61.0, historical_sample=44,
    )


def analysis():
    return SimpleNamespace(
        execution_tf="M15", regime="TREND", consensus="BULLISH",
        alignment=74, volatility_ratio=1.05,
    )


def decision(allowed=True, reason="ALLOW", multiplier=0.8):
    return SimpleNamespace(allowed=allowed, reason=reason, risk_multiplier=multiplier)


def candle(time_ms=None, high=1.1010, low=1.0990):
    return SimpleNamespace(time_ms=time_ms or int(time.time() * 1000), high=high, low=low)


class ShadowAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "audit.sqlite3"
        self.analytics = AnalyticsJournal(self.db)
        self.audit = ForensicAudit(self.analytics)
        self.client = FakeClient()
        self.settings = {
            "shadow_mode_enabled": True,
            "shadow_include_blocked": True,
            "position_sizing": "fixed_lot",
            "fixed_lot": 0.10,
            "password": "must-not-leak",
        }

    def tearDown(self):
        self.temp.cleanup()

    def start(self, suffix="1", allowed=True, global_risk=None, deployment=None):
        return self.audit.start_episode(
            signal_key=f"SMART_MONEY|EURUSD|M15|LONG|{suffix}|1.1002",
            signal=signal(), analysis=analysis(), strategy="SMART_MONEY",
            symbol="EURUSD", mode="demo",
            portfolio_decision=decision(allowed, "ALLOW" if allowed else "Cluster cap", 0.8 if allowed else 0.0),
            settings=self.settings,
            algorithms=[{"package_id": "smc", "version": "1.2.3", "active": True}],
            client=self.client,
            global_risk_decision=global_risk,
            deployment=deployment,
        )

    def test_shadow_blocked_signal_is_counterfactual_and_broker_command_free(self):
        episode_id = self.start("blocked", allowed=False)
        row = self.audit.recent_episodes(1)[0]
        self.assertEqual(row["episode_id"], episode_id)
        self.assertEqual(row["pie_decision"], "BLOCK")
        self.assertEqual(row["shadow_cohort"], "PIE_BLOCKED_COUNTERFACTUAL")
        self.assertEqual(row["shadow_status"], "OPEN")
        self.assertEqual(json.loads(row["settings_json"])["password"], "***REDACTED***")
        self.assertEqual(self.client.trade_commands, 0)

        self.client.bid = 1.1110
        self.client.ask = 1.1112
        self.audit.observe_market("EURUSD", [candle(high=1.1110, low=1.1000)], client=self.client)
        closed = self.audit.recent_episodes(1)[0]
        self.assertEqual(closed["shadow_status"], "CLOSED")
        self.assertEqual(closed["shadow_exit_reason"], "TAKE_PROFIT")
        self.assertGreater(float(closed["shadow_mfe"]), 0)
        self.assertGreater(float(closed["shadow_r_multiple"]), 0)
        replay = self.audit.episode_replay(episode_id)
        self.assertEqual(replay["episode"]["episode_id"], episode_id)
        self.assertGreaterEqual(len(replay["quotes"]), 1)
        self.assertEqual(self.client.trade_commands, 0)

    def test_intent_reconciles_open_and_closed_broker_trade_with_slippage(self):
        episode_id = self.start("real", allowed=True)
        plan = SimpleNamespace(
            signal_key="SMART_MONEY|EURUSD|M15|LONG|real|1.1002",
            symbol="EURUSD", side="LONG", volume=0.10, price=1.1002,
            stop=1.0950, target=1.1100,
        )
        algorithms = [{"package_id": "smc", "version": "1.2.3", "active": True}]
        intent = self.audit.begin_order_intent(
            episode_id, plan, strategy="SMART_MONEY", timeframe="M15",
            settings=self.settings, algorithms=algorithms,
        )
        with self.analytics._lock, self.analytics.connection() as con:
            intent_row = dict(con.execute("SELECT * FROM order_intents WHERE intent_id=?", (intent,)).fetchone())
        self.assertEqual(json.loads(intent_row["settings_json"])["password"], "***REDACTED***")
        self.assertEqual(json.loads(intent_row["algorithms_json"]), algorithms)
        self.assertEqual(len(intent_row["settings_hash"]), 64)
        self.assertEqual(len(intent_row["algorithms_hash"]), 64)
        result = SimpleNamespace(accepted=True, order=1001, status="ACCEPTED", message="", plan=plan)
        self.audit.complete_order_intent(intent, result)
        opened_ms = int(time.time() * 1000) - 30000
        broker = {
            "order": 1001, "order2": 0, "position": 5001, "symbol": "EURUSD", "cmd": 0,
            "volume": 0.10, "open_price": 1.1004, "open_time": opened_ms,
            "close_time": 0, "close_price": 0, "profit": 0, "commission": 0, "storage": 0,
            "sl": 1.0950, "tp": 1.1100, "customComment": "TI-V9 SMC M15 LONG Q82",
        }
        self.client.open_trades = [broker]
        summary = self.audit.reconcile(self.client, history_days=10, grace_sec=0)
        self.assertEqual(summary["matched"], 1)
        self.assertEqual(summary["issues"], 0)
        row = self.audit.recent_episodes(1)[0]
        self.assertEqual(row["real_status"], "OPEN")
        self.assertAlmostEqual(float(row["real_slippage"]), 0.0002, places=7)

        self.client.open_trades = []
        closed = dict(broker)
        closed.update({"close_time": opened_ms + 90000, "close_price": 1.1060,
                       "profit": 50.0, "commission": -1.0, "storage": -2.0})
        self.client.history = [closed]
        summary = self.audit.reconcile(self.client, history_days=10, grace_sec=0)
        self.assertEqual(summary["matched"], 1)
        row = self.audit.recent_episodes(1)[0]
        self.assertEqual(row["real_status"], "CLOSED")
        self.assertAlmostEqual(float(row["real_profit"]), 47.0)
        self.assertAlmostEqual(float(row["real_duration_sec"]), 90.0)

    def test_duplicate_and_lost_intents_are_detected(self):
        episode_id = self.start("duplicate", allowed=True)
        plan = SimpleNamespace(
            signal_key="SMART_MONEY|EURUSD|M15|LONG|duplicate|1.1002",
            symbol="EURUSD", side="LONG", volume=0.10, price=1.1002,
            stop=1.0950, target=1.1100,
        )
        for order in (2001, 2002):
            intent = self.audit.begin_order_intent(episode_id, plan, strategy="SMART_MONEY", timeframe="M15")
            self.audit.complete_order_intent(
                intent, SimpleNamespace(accepted=True, order=order, status="ACCEPTED", message="", plan=plan)
            )
        summary = self.audit.reconcile(self.client, history_days=1, grace_sec=0)
        self.assertGreaterEqual(summary["issues"], 3)
        issue_types = {row["issue_type"] for row in self.audit.reconciliation_issues(20)}
        self.assertIn("DUPLICATE_LOCAL_INTENT", issue_types)
        self.assertIn("LOST_ORDER", issue_types)

    def test_planned_order_without_broker_ack_is_detected(self):
        episode_id = self.start("ack", allowed=True)
        plan = SimpleNamespace(
            signal_key="SMART_MONEY|EURUSD|M15|LONG|ack|1.1002",
            symbol="EURUSD", side="LONG", volume=0.10, price=1.1002,
            stop=1.0950, target=1.1100,
        )
        self.audit.begin_order_intent(episode_id, plan, strategy="SMART_MONEY", timeframe="M15")
        summary = self.audit.reconcile(self.client, history_days=1, grace_sec=0)
        self.assertEqual(summary["critical"], 1)
        issue_types = {row["issue_type"] for row in self.audit.reconciliation_issues(10)}
        self.assertIn("LOST_ORDER_ACK", issue_types)

    def test_detailed_report_contains_forensic_exports(self):
        self.start("report", allowed=False)
        output = Path(self.temp.name) / "report.zip"
        meta = self.analytics.export_report(output, settings_snapshot=self.settings, active_algorithms=[])
        self.assertEqual(meta["forensic_audit"]["episodes"], 1)
        with zipfile.ZipFile(output) as zf:
            names = set(zf.namelist())
        self.assertTrue({
            "trade_episodes.csv", "blocked_signals.csv", "episode_quotes.csv",
            "order_intents.csv", "reconciliation_runs.csv", "reconciliation_issues.csv",
            "global_risk_decisions.csv", "global_risk_blocks.csv",
        }.issubset(names))

    def test_global_risk_and_deployment_are_persisted_per_episode(self):
        risk = SimpleNamespace(
            allowed=False, decision="BLOCK", reason="Daily loss cap",
            risk_multiplier=0.0, metrics={"daily_loss_pct": 3.2},
        )
        deployment = SimpleNamespace(deployment_mode="SHADOW")
        episode_id = self.start("global-risk", global_risk=risk, deployment=deployment)
        row = self.audit.recent_episodes(1)[0]
        self.assertEqual(row["episode_id"], episode_id)
        self.assertEqual(row["deployment_mode"], "SHADOW")
        self.assertEqual(row["global_risk_decision"], "BLOCK")
        self.assertEqual(row["global_risk_reason"], "Daily loss cap")
        self.assertEqual(row["shadow_cohort"], "GLOBAL_RISK_BLOCKED_COUNTERFACTUAL")
        self.assertEqual(self.audit.blocked_signals(1)[0]["episode_id"], episode_id)
        event_types = {event["event_type"] for event in self.analytics.recent_events(20)}
        self.assertIn("GLOBAL_RISK_BLOCKED_SIGNAL", event_types)

    def test_quote_replay_is_bounded_per_episode(self):
        episode_id = self.start("bounded", allowed=True)
        for _ in range(14):
            self.audit.observe_market(
                "EURUSD", [candle(high=1.1010, low=1.0990)],
                client=self.client, max_quote_points=10,
            )
            time.sleep(0.002)
        replay = self.audit.episode_replay(episode_id)
        self.assertEqual(len(replay["quotes"]), 10)
        self.assertGreaterEqual(len(replay["events"]), 1)

    def test_pre_release_database_is_migrated_without_losing_intents(self):
        old_db = Path(self.temp.name) / "pre_release.sqlite3"
        old_analytics = AnalyticsJournal(old_db)
        with old_analytics._lock, old_analytics.connection() as con:
            con.execute(
                """CREATE TABLE order_intents(
                    intent_id TEXT PRIMARY KEY, episode_id TEXT, idempotency_key TEXT NOT NULL,
                    created_utc TEXT NOT NULL, updated_utc TEXT NOT NULL,
                    strategy TEXT, symbol TEXT, timeframe TEXT, side TEXT,
                    volume REAL, expected_price REAL, sl REAL, tp REAL,
                    expected_comment TEXT, state TEXT NOT NULL,
                    broker_order INTEGER, broker_position INTEGER,
                    status_message TEXT, raw_result_json TEXT NOT NULL
                )"""
            )
            con.execute(
                """INSERT INTO order_intents(
                    intent_id,episode_id,idempotency_key,created_utc,updated_utc,state,raw_result_json
                ) VALUES('OI-OLD','EP-OLD','KEY-OLD','2026-01-01','2026-01-01','ACCEPTED','{}')"""
            )
            con.commit()
        ForensicAudit(old_analytics)
        with old_analytics._lock, old_analytics.connection() as con:
            columns = {row[1] for row in con.execute("PRAGMA table_info(order_intents)").fetchall()}
            preserved = con.execute("SELECT intent_id FROM order_intents WHERE intent_id='OI-OLD'").fetchone()
            version = con.execute("PRAGMA user_version").fetchone()[0]
        self.assertTrue({"settings_hash", "settings_json", "algorithms_hash", "algorithms_json"}.issubset(columns))
        self.assertIsNotNone(preserved)
        self.assertEqual(version, 4)

    def test_ui_and_version_contracts(self):
        root = Path(__file__).resolve().parents[1]
        ui = (root / "pro_ui.py").read_text(encoding="utf-8")
        settings = (root / "settings.py").read_text(encoding="utf-8")
        self.assertIn('VERSION = "10.4.4"', ui)
        self.assertIn('("Shadow & Audit", "Shadow & Audit")', ui)
        self.assertIn('("Strategy Control", "Strategy Control")', ui)
        self.assertIn("class DonutChart", ui)
        self.assertIn("class EpisodeReplayDialog", ui)
        self.assertIn('"shadow_mode_enabled": True', settings)


if __name__ == "__main__":
    unittest.main()
