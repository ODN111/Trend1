from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import multi_account
from multi_account import AccountContext, MultiAccountManager, sanitize_profile
from models import Candle, MTFAnalysis, Signal
from settings import DEFAULT


class FakeXApiClient:
    counter = 0

    def __init__(self, url):
        self.url = url
        self.closed = False
        self.logged = None
        FakeXApiClient.counter += 1
        self.instance = FakeXApiClient.counter

    def connect(self):
        return None

    def login(self, user_id, password, app_name=""):
        self.logged = (user_id, password)
        return {"status": True}

    def get_all_symbols(self):
        return [
            {"symbol": "EURUSD"},
            {"symbol": "GOLD"},
            {"symbol": "US500"},
        ]

    def get_margin_level(self):
        return {"equity": 10000.0 + self.instance, "margin_free": 9000.0}

    def get_current_user_data(self):
        return {"currency": "USD"}

    def close(self):
        self.closed = True




class ExecutingFakeXApiClient(FakeXApiClient):
    order_seq = 1000

    def get_trades(self, opened_only):
        return []

    def get_trades_history(self, start, end):
        return []

    def get_symbol(self, symbol):
        return {
            "symbol": symbol, "ask": 1.1010, "bid": 1.1008, "shortSelling": True,
            "precision": 5, "pipsPrecision": 5, "stopsLevel": 0,
            "lotMin": 0.01, "lotMax": 100.0, "lotStep": 0.01,
        }

    def get_profit_calculation(self, symbol, cmd, volume, open_price, close_price):
        return (close_price - open_price) * volume * 100000.0 * (1 if cmd == 0 else -1)

    def get_margin_trade(self, symbol, volume):
        return 100.0 * volume

    def trade_transaction(self, **kwargs):
        type(self).order_seq += 1
        return type(self).order_seq

    def wait_trade_status(self, order, timeout):
        return {"requestStatus": 3, "message": "accepted"}

class MultiAccountProfileTests(unittest.TestCase):
    def test_profile_is_reduction_only_and_never_contains_credentials(self):
        p = sanitize_profile({
            "label": "Follower",
            "mode": "real",
            "risk_multiplier": 3.0,
            "execution_ceiling": "REAL",
            "enabled_strategies": ["SMART_MONEY", "BAD"],
            "symbols": "eurusd, gold",
            "user_id": "secret-user",
            "password": "secret-password",
        }, 1)
        self.assertEqual(p["risk_multiplier"], 1.0)
        self.assertEqual(p["enabled_strategies"], ["SMART_MONEY"])
        self.assertEqual(p["symbols"], ["EURUSD", "GOLD"])
        self.assertNotIn("user_id", p)
        self.assertNotIn("password", p)

    def test_demo_profile_cannot_persist_real_ceiling(self):
        p = sanitize_profile({"mode": "demo", "execution_ceiling": "REAL"}, 1)
        self.assertEqual(p["execution_ceiling"], "DEMO")


class MultiAccountRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.events = []
        self.manager = MultiAccountManager(event_callback=self.events.append)

    def _profile(self, slot, **overrides):
        base = {
            "slot": slot,
            "label": f"ACC {slot + 1}",
            "mode": "demo",
            "url": "wss://example/demo",
            "enabled_strategies": ["SMART_MONEY"],
            "symbols": ["EURUSD"],
            "risk_multiplier": 0.5,
            "execution_ceiling": "DEMO",
            "enabled": True,
        }
        base.update(overrides)
        return base

    def test_two_sessions_are_isolated(self):
        with mock.patch.object(multi_account, "XApiClient", FakeXApiClient), \
             mock.patch.object(multi_account, "APP_DIR", Path(self.tmp.name)):
            a2 = self.manager.connect(1, self._profile(1), "1001", "pw-a")
            a3 = self.manager.connect(2, self._profile(2, label="SECOND"), "1002", "pw-b")
        self.assertTrue(a2["connected"])
        self.assertTrue(a3["connected"])
        self.assertNotEqual(a2["account_fingerprint"], a3["account_fingerprint"])
        c2 = self.manager.get(1)
        c3 = self.manager.get(2)
        self.assertIsNot(c2.client, c3.client)
        self.assertIsNot(c2.global_risk_kernel, c3.global_risk_kernel)
        self.assertIsNot(c2.portfolio_engine, c3.portfolio_engine)
        self.assertNotEqual(c2.analytics.db_path, c3.analytics.db_path)
        self.assertEqual(self.manager.connected_count(), 2)

    def test_arm_is_independent_per_account(self):
        with mock.patch.object(multi_account, "XApiClient", FakeXApiClient), \
             mock.patch.object(multi_account, "APP_DIR", Path(self.tmp.name)):
            self.manager.connect(1, self._profile(1), "1001", "pw")
            self.manager.connect(2, self._profile(2), "1002", "pw")
        self.manager.arm(1)
        self.assertTrue(self.manager.get(1).armed)
        self.assertFalse(self.manager.get(2).armed)
        self.manager.disarm(1)
        self.assertFalse(self.manager.get(1).armed)

    def test_real_account_requires_explicit_confirmation(self):
        with mock.patch.object(multi_account, "XApiClient", FakeXApiClient), \
             mock.patch.object(multi_account, "APP_DIR", Path(self.tmp.name)):
            self.manager.connect(1, self._profile(1, mode="real", execution_ceiling="REAL", url="wss://example/real"), "1001", "pw")
        with self.assertRaises(RuntimeError):
            self.manager.arm(1, real_confirmed=False)
        self.manager.arm(1, real_confirmed=True)
        self.assertTrue(self.manager.get(1).real_armed)

    def test_strategy_and_symbol_union_are_for_market_analysis_only(self):
        with mock.patch.object(multi_account, "XApiClient", FakeXApiClient), \
             mock.patch.object(multi_account, "APP_DIR", Path(self.tmp.name)):
            self.manager.connect(1, self._profile(1, enabled_strategies=["LUIZA"], symbols=["GOLD"]), "1001", "pw")
            self.manager.connect(2, self._profile(2, enabled_strategies=["OLD_MONEY"], symbols=["EURUSD"]), "1002", "pw")
        self.assertEqual(set(self.manager.enabled_strategy_union()), {"LUIZA", "OLD_MONEY"})
        self.assertEqual(set(self.manager.symbol_union()), {"GOLD", "EURUSD"})

    def test_risk_multiplier_never_increases_base_risk(self):
        ctx = AccountContext(1, "A2", "demo", "x", ("SMART_MONEY",), ("EURUSD",), 0.40, "DEMO")
        out = self.manager._settings_for_context({
            "portfolio_risk_pct": 2.0,
            "risk_per_trade_pct": 1.0,
            "fixed_lot": 0.20,
            "grid_base_lot": 0.10,
            "hare_base_lot": 0.10,
            "luiza_lot_per_unit": 0.01,
        }, ctx)
        self.assertAlmostEqual(out["portfolio_risk_pct"], 0.8)
        self.assertAlmostEqual(out["risk_per_trade_pct"], 0.4)
        self.assertAlmostEqual(out["fixed_lot"], 0.08)
        self.assertAlmostEqual(out["luiza_lot_per_unit"], 0.004)

    def test_two_demo_accounts_can_execute_same_signal_independently(self):
        manager = MultiAccountManager(event_callback=self.events.append)
        with mock.patch.object(multi_account, "XApiClient", ExecutingFakeXApiClient), \
             mock.patch.object(multi_account, "APP_DIR", Path(self.tmp.name)):
            manager.connect(1, self._profile(1, risk_multiplier=0.5), "2001", "pw")
            manager.connect(2, self._profile(2, risk_multiplier=1.0), "2002", "pw")
        manager.arm(1); manager.arm(2)
        settings = dict(DEFAULT)
        settings.update({
            "autotrade_enabled": True, "autotrade_require_history": True,
            "autotrade_min_quality": 85, "autotrade_min_rr": 2.0,
            "autotrade_min_history_sample": 10, "autotrade_min_history_rate": 55.0,
            "position_sizing": "risk_pct", "risk_per_trade_pct": 0.5,
            "portfolio_risk_pct": 1.0, "max_risk_per_trade_pct": 2.0,
            "max_open_trades": 6, "max_daily_trades": 10, "max_spread_pct": 0.20,
        })
        candles = [Candle(1_700_000_000_000, 1.10, 1.102, 1.098, 1.1009, 100)]
        sig = Signal(
            side="LONG", signal_idx=0, entry_idx=0, entry=1.1010, stop=1.0990, target=1.1055,
            rr=2.25, score=95, liquidity_level=1.099, sweep_extreme=1.098, fvg=None, order_block=None,
            reason="test", historical_hit_rate=70.0, historical_sample=30, timeframe="M15", symbol="EURUSD",
        )
        analysis = MTFAnalysis({"M15":"BULL"}, "BULL", 80, "TREND", 1.0, "M15", "test")
        results = manager.process_strategy_event(
            strategy="SMART_MONEY", symbol="EURUSD", candles=candles, analysis=analysis, signal=sig,
            news_blocked=False, base_settings=settings,
        )
        self.assertEqual(len(results), 2)
        self.assertTrue(all(r.get("accepted") for r in results), results)
        self.assertNotEqual(manager.get(1).trade_journal.path, manager.get(2).trade_journal.path)

    def test_routing_filters_by_strategy_symbol_and_connection(self):
        ctx = AccountContext(1, "A2", "demo", "x", ("LUIZA",), ("GOLD",), 1.0, "DEMO", connected=True, armed=True)
        self.manager._contexts[1] = ctx
        with mock.patch.object(self.manager, "_process_one", return_value={"account": "A2", "status": "OK"}) as proc:
            ignored = self.manager.process_strategy_event(
                strategy="SMART_MONEY", symbol="GOLD", candles=[], analysis=object(), signal=None,
                news_blocked=False, base_settings={},
            )
            routed = self.manager.process_strategy_event(
                strategy="LUIZA", symbol="GOLD", candles=[], analysis=object(), signal=None,
                news_blocked=False, base_settings={},
            )
        self.assertEqual(ignored, [])
        self.assertEqual(routed[0]["status"], "OK")
        self.assertEqual(proc.call_count, 1)


class MultiAccountSourceContractTests(unittest.TestCase):
    def test_ui_exposes_account_manager_and_version(self):
        root = Path(__file__).resolve().parents[1]
        ui = (root / "pro_ui.py").read_text(encoding="utf-8")
        app = (root / "app.py").read_text(encoding="utf-8")
        self.assertIn('VERSION = "10.4.4"', ui)
        self.assertIn('VERSION = "10.4.4"', app)
        self.assertIn('class MultiAccountDialog', ui)
        self.assertIn('ACCOUNTS', ui)
        self.assertIn('_scan_enabled_strategies', app)
        self.assertIn('strategy_snapshot not in self._enabled_strategies()', app)


if __name__ == "__main__":
    unittest.main()
