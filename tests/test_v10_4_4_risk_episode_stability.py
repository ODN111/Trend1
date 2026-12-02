import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from analytics_log import AnalyticsJournal
from global_risk import GlobalRiskKernel, _logical_outcomes
from models import Signal
from trading import TradeJournal, signal_key


def sig(entry):
    return Signal(
        side="SHORT", signal_idx=1, entry_idx=1, entry=entry, stop=entry + 1,
        target=entry - 2, rr=2.0, score=90, liquidity_level=0, sweep_extreme=0,
        fvg=None, order_block=None, reason="test",
    )


def trade(strategy, pnl, opened, closed, symbol="EURUSD", cmd=1, level=0):
    prefixes = {
        "OLD_MONEY": f"TI-V9 OLD M5 SHORT Q90",
        "SMART_MONEY": f"TI-V9 SMC M5 SHORT Q90",
        "GRID_MARTINGALE": f"TI-GRID5 TEST ATR SHORT L{level}",
        "HERMAN_RECOVERY": f"TI-HARE7 TEST SHORT L{level}",
        "LUIZA": f"TI-LUIZA10 TEST SHORT L{level}",
    }
    return {
        "symbol": symbol, "cmd": cmd, "volume": 0.01,
        "open_time": opened, "close_time": closed,
        "profit": pnl, "commission": 0, "storage": 0,
        "customComment": prefixes[strategy], "position": closed,
    }


class FakeClient:
    def __init__(self, history):
        self.history = history
    def get_margin_level(self):
        return {"equity": 10000.0, "balance": 10000.0, "margin": 0.0, "margin_free": 10000.0}
    def get_trades(self, opened_only):
        return []
    def get_trades_history(self, start, end):
        return list(self.history)


def risk_settings(**overrides):
    out = {
        "global_risk_kernel_enabled": True,
        "global_risk_manual_freeze": False,
        "global_risk_daily_loss_pct": 50,
        "global_risk_weekly_loss_pct": 50,
        "global_risk_session_loss_pct": 50,
        "global_risk_drawdown_stop_pct": 50,
        "global_risk_max_open_risk_pct": 50,
        "global_risk_max_total_volume": 100,
        "global_risk_max_currency_exposure_lots": 100,
        "global_risk_margin_brake_pct": 90,
        "global_risk_margin_stop_pct": 95,
        "global_risk_block_missing_stop": False,
        "global_risk_freeze_on_critical_anomaly": False,
        "global_risk_consecutive_loss_limit": 3,
        "global_risk_loss_cooldown_min": 60,
        "global_risk_account_consecutive_loss_limit": 0,
        "global_risk_account_loss_cooldown_min": 120,
        "global_risk_min_multiplier": 0.25,
        "global_risk_history_days": 14,
        "global_risk_cache_sec": 10,
    }
    out.update(overrides)
    return out


class RiskEpisodeStabilityTests(unittest.TestCase):
    def test_signal_key_is_stable_when_entry_moves_inside_same_candle(self):
        a = signal_key("AUDUSD", "M5", sig(0.71235), 1789463700000, "OLD_MONEY")
        b = signal_key("AUDUSD", "M5", sig(0.71234), 1789463700000, "OLD_MONEY")
        self.assertEqual(a, b)
        self.assertEqual(a, "OLD_MONEY|AUDUSD|M5|SHORT|1789463700000")

    def test_legacy_journal_key_with_entry_still_blocks_duplicate(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "trade.jsonl"
            stable = "OLD_MONEY|AUDUSD|M5|SHORT|1789463700000"
            path.write_text(json.dumps({"signal_key": stable + "|0.71235", "accepted": True}) + "\n")
            self.assertTrue(TradeJournal(path).has_signal(stable))

    def test_recovery_legs_are_one_basket_outcome(self):
        rows = [
            trade("HERMAN_RECOVERY", -10, 1000, 5000, level=0),
            trade("HERMAN_RECOVERY", -5, 2000, 5000, level=1),
            trade("HERMAN_RECOVERY", 4, 3000, 5000, level=2),
        ]
        outcomes = _logical_outcomes(rows)
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(outcomes[0]["legs"], 3)
        self.assertAlmostEqual(outcomes[0]["pnl"], -11.0)

    def test_old_money_cooldown_does_not_block_smart_money(self):
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        history = [
            trade("OLD_MONEY", -1, now_ms - 40000, now_ms - 30000),
            trade("OLD_MONEY", -1, now_ms - 30000, now_ms - 20000),
            trade("OLD_MONEY", -1, now_ms - 20000, now_ms - 10000),
            trade("SMART_MONEY", 1, now_ms - 50000, now_ms - 40000),
        ]
        kernel = GlobalRiskKernel(); kernel.reset_session(10000)
        client = FakeClient(history)
        old = kernel.evaluate(risk_settings(), client, force=True, strategy="OLD_MONEY")
        smc = kernel.evaluate(risk_settings(), client, force=True, strategy="SMART_MONEY")
        self.assertEqual(old.decision, "BLOCK")
        self.assertIn("OLD_MONEY", old.reason)
        self.assertEqual(smc.decision, "ALLOW")

    def test_account_wide_streak_is_disabled_by_default(self):
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        history = [trade("OLD_MONEY", -1, now_ms - i*20000 - 10000, now_ms - i*20000) for i in range(4)]
        kernel = GlobalRiskKernel(); kernel.reset_session(10000)
        decision = kernel.evaluate(risk_settings(), FakeClient(history), force=True, strategy="SMART_MONEY")
        self.assertEqual(decision.decision, "ALLOW")
        self.assertGreaterEqual(decision.metrics["account_consecutive_losses"], 4)

    def test_analytics_exports_account_identity_at_source(self):
        with tempfile.TemporaryDirectory() as td:
            journal = AnalyticsJournal(Path(td) / "a2.sqlite3", account_id="A2")
            journal.record_event("SIGNAL", {"x": 1}, strategy="OLD_MONEY", symbol="EURUSD")
            journal.upsert_broker_trades([{
                "symbol": "EURUSD", "cmd": 1, "volume": 0.01,
                "open_time": 1000, "close_time": 2000, "open_price": 1.1, "close_price": 1.0,
                "profit": 1, "commission": 0, "storage": 0, "position": 123, "order": 122, "order2": 124,
                "sl": 1.2, "tp": 1.0, "customComment": "TI-V9 OLD M5 SHORT Q90", "comment": "",
            }])
            self.assertEqual(journal.recent_events(1)[0]["account_id"], "A2")
            self.assertEqual(journal.closed_broker_trades(1)[0]["account_id"], "A2")


if __name__ == "__main__":
    unittest.main()
