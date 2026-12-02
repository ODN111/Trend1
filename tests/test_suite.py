import tempfile
import unittest
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from market_context import adaptive_parameters, analyze_timeframes, apply_mtf_quality
from models import Candle, Signal
from sample_data import sample_candles, sample_signal
from settings import DEFAULT, GRID_PROFILES, apply_grid_profile
from smc_engine import market_bias, detect_signals, signal_outcome, estimate_hit_rate, reference_levels
from trading import TradeJournal, TradingController, TradingGuardError, normalize_volume
from risk_manager import strategy_risk_budget


class EngineTests(unittest.TestCase):
    def test_grade_thresholds(self):
        c = sample_candles(); s = sample_signal(c)
        for score, grade in [(95, "A+"), (85, "A"), (75, "B"), (65, "C"), (55, "WATCH")]:
            s.score = score
            self.assertEqual(s.grade, grade)

    def test_probability_estimator(self):
        rows = [(82,"A","WIN"),(88,"A","WIN"),(84,"A","LOSS"),(86,"A","WIN"),(81,"A","LOSS"),(89,"A","WIN")]
        rate, n, scope = estimate_hit_rate(rows, 85, "A", min_sample=6)
        self.assertEqual(n, 6)
        self.assertEqual(round(rate, 1), 66.7)
        self.assertIn("80-89", scope)

    def test_signal_outcome(self):
        now = 1_700_000_000_000
        cs = [Candle(now+i*60_000, 100, 101, 99, 100) for i in range(5)]
        sig = Signal("LONG",0,0,100,98,104,2.0,80,99,98,None,None,"test")
        cs[2] = Candle(now+2*60_000,100,105,99,104)
        self.assertEqual(signal_outcome(cs, sig, max_bars=4), "WIN")

    def test_sample_and_levels(self):
        c = sample_candles()
        self.assertEqual(len(c), 180)
        self.assertIn(market_bias(c), {"BULLISH","BEARISH","RANGE"})
        self.assertIsInstance(detect_signals(c, market_bias(c)), list)
        self.assertIsInstance(reference_levels(c), dict)


class MTFTests(unittest.TestCase):
    def test_mtf_analysis_and_adaptation(self):
        c = sample_candles()
        a = analyze_timeframes({"D1": c, "H4": c, "M15": c}, "M15")
        self.assertIn(a.consensus, {"BULLISH", "BEARISH", "RANGE"})
        self.assertTrue(0 <= a.alignment <= 100)
        self.assertIn(a.regime, {"TREND", "RANGE", "HIGH_VOL"})
        p = adaptive_parameters("HIGH_VOL", 1.15, 0.15, 1.6, 20)
        self.assertGreater(p[0], 1.15)
        self.assertGreater(p[1], 0.15)
        self.assertGreater(p[2], 1.6)
        self.assertLess(p[3], 20)
        s = sample_signal(c)
        apply_mtf_quality([s], a, "EURUSD")
        self.assertTrue(0 <= s.score <= 100)
        self.assertEqual(s.timeframe, "M15")
        self.assertEqual(s.symbol, "EURUSD")


class FakeClient:
    def get_symbol(self, symbol):
        return {
            "symbol": symbol, "ask": 100.0, "bid": 99.9, "precision": 2, "pipsPrecision": 2,
            "stopsLevel": 0, "shortSelling": True, "lotMin": 0.01, "lotMax": 100.0, "lotStep": 0.01,
        }

    def get_margin_level(self):
        return {"equity": 10000.0, "margin_free": 9000.0}

    def get_profit_calculation(self, symbol, cmd, volume, open_price, close_price):
        direction = 1 if cmd == 0 else -1
        return (close_price - open_price) * direction * 100.0 * volume

    def get_margin_trade(self, symbol, volume):
        return 500.0 * volume

    def get_trades(self, opened_only=True):
        return []

    def trade_transaction(self, **kwargs):
        self.last_trade = kwargs
        return 12345

    def wait_trade_status(self, order, timeout_sec=8):
        return {"requestStatus": 3, "order": order, "message": None}


def make_signal():
    s = Signal("LONG", 10, 12, 99.8, 99.0, 103.0, 4.0, 92, 98.8, 98.7, None, None, "test")
    s.historical_hit_rate = 64.0
    s.historical_sample = 30
    s.timeframe = "M15"
    return s


class TradingTests(unittest.TestCase):
    def test_volume_rounding(self):
        self.assertEqual(normalize_volume(0.126, 0.01, 10.0, 0.01), 0.12)
        with self.assertRaises(TradingGuardError):
            normalize_volume(0.005, 0.01, 10.0, 0.01)

    def test_demo_autotrade_build_and_execute(self):
        settings = DEFAULT.copy()
        settings.update({
            "autotrade_enabled": True,
            "autotrade_min_quality": 85,
            "autotrade_min_rr": 2.0,
            "autotrade_require_history": True,
            "autotrade_min_history_rate": 55,
            "autotrade_min_history_sample": 10,
            "risk_per_trade_pct": 0.5,
            "max_risk_per_trade_pct": 2.0,
            "max_spread_pct": 0.2,
        })
        with tempfile.TemporaryDirectory() as td:
            journal = TradeJournal(Path(td) / "trades.jsonl")
            tc = TradingController(FakeClient(), journal)
            p = tc.build_plan("TEST", "M15", make_signal(), 1_700_000_000_000, "demo", settings, real_armed=False)
            self.assertGreater(p.volume, 0)
            self.assertTrue(p.stop < p.price < p.target)
            result = tc.execute(p, settings)
            self.assertTrue(result.accepted)
            self.assertEqual(result.order, 12345)
            self.assertTrue(journal.has_signal(p.signal_key))

    def test_real_requires_runtime_arm(self):
        settings = DEFAULT.copy(); settings["autotrade_enabled"] = True
        with tempfile.TemporaryDirectory() as td:
            tc = TradingController(FakeClient(), TradeJournal(Path(td) / "trades.jsonl"))
            with self.assertRaises(TradingGuardError):
                tc.build_plan("TEST", "M15", make_signal(), 1_700_000_000_000, "real", settings, real_armed=False)

    def test_duplicate_signal_is_blocked_after_execution(self):
        settings = DEFAULT.copy(); settings["autotrade_enabled"] = True
        with tempfile.TemporaryDirectory() as td:
            journal = TradeJournal(Path(td) / "trades.jsonl")
            tc = TradingController(FakeClient(), journal)
            sig = make_signal()
            p = tc.build_plan("TEST", "M15", sig, 1_700_000_000_000, "demo", settings, real_armed=False)
            self.assertTrue(tc.execute(p, settings).accepted)
            with self.assertRaises(TradingGuardError):
                tc.build_plan("TEST", "M15", sig, 1_700_000_000_000, "demo", settings, real_armed=False)

    def test_live_rr_is_rechecked_at_market_price(self):
        class NearTargetClient(FakeClient):
            def get_symbol(self, symbol):
                d = super().get_symbol(symbol); d["ask"] = 102.8; d["bid"] = 102.7; return d
        settings = DEFAULT.copy(); settings["autotrade_enabled"] = True
        with tempfile.TemporaryDirectory() as td:
            tc = TradingController(NearTargetClient(), TradeJournal(Path(td) / "trades.jsonl"))
            with self.assertRaises(TradingGuardError):
                tc.build_plan("TEST", "M15", make_signal(), 1_700_000_000_000, "demo", settings, real_armed=False)

    def test_spread_guard(self):
        class WideSpreadClient(FakeClient):
            def get_symbol(self, symbol):
                d = super().get_symbol(symbol); d["ask"] = 101.0; d["bid"] = 99.0; return d
        settings = DEFAULT.copy(); settings["autotrade_enabled"] = True; settings["max_spread_pct"] = 0.2
        with tempfile.TemporaryDirectory() as td:
            tc = TradingController(WideSpreadClient(), TradeJournal(Path(td) / "trades.jsonl"))
            with self.assertRaises(TradingGuardError):
                tc.build_plan("TEST", "M15", make_signal(), 1_700_000_000_000, "demo", settings, real_armed=False)

    def test_open_trade_limit_guard(self):
        class BusyClient(FakeClient):
            def get_trades(self, opened_only=True):
                return [{"symbol": "A", "closed": False}, {"symbol": "B", "closed": False}, {"symbol": "C", "closed": False}]
        settings = DEFAULT.copy(); settings["autotrade_enabled"] = True; settings["max_open_trades"] = 3
        with tempfile.TemporaryDirectory() as td:
            tc = TradingController(BusyClient(), TradeJournal(Path(td) / "trades.jsonl"))
            with self.assertRaises(TradingGuardError):
                tc.build_plan("TEST", "M15", make_signal(), 1_700_000_000_000, "demo", settings, real_armed=False)


# ---- v4 strategy tests ----
from strategy_engines import detect_old_money_signals, detect_grid_seed_signals
from grid_martingale import GridMartingaleController, parse_fib_ratios


def old_money_test_candles():
    now = 1_700_000_000_000
    out = []
    for i in range(260):
        base = 100 + i * 0.12
        if 235 <= i < 245:
            base -= (i - 234) * 0.35
        elif 245 <= i:
            base -= max(0, 10 - (i - 245)) * 0.25
        o = base - 0.05
        c = base + 0.05
        out.append(Candle(now + i * 900_000, o, max(o, c) + 0.2, min(o, c) - 0.2, c, 1000))
    return out


def grid_test_candles():
    now = 1_700_000_000_000
    out = []
    for i in range(120):
        base = 100 + 0.5 * ((i % 10) - 5) / 5
        if i == 110:
            base = 96.0
        elif i == 111:
            base = 95.5
        elif i == 112:
            base = 95.8
        o = base + 0.1
        c = base - 0.1
        out.append(Candle(now + i * 900_000, o, max(o, c) + 0.2, min(o, c) - 0.2, c, 1000))
    return out


class StrategyV4Tests(unittest.TestCase):
    def test_old_money_generates_trend_pullback_signal(self):
        sigs = detect_old_money_signals(old_money_test_candles(), "BULLISH", DEFAULT)
        self.assertTrue(sigs)
        self.assertEqual(sigs[-1].side, "LONG")
        self.assertGreaterEqual(sigs[-1].score, 70)
        self.assertGreaterEqual(sigs[-1].rr, 2.0)

    def test_grid_seed_detects_mean_reversion_extreme(self):
        sigs = detect_grid_seed_signals(grid_test_candles(), "RANGE", DEFAULT)
        self.assertTrue(sigs)
        self.assertEqual(sigs[-1].side, "LONG")
        self.assertGreaterEqual(sigs[-1].score, 70)


class FakeGridClient(FakeClient):
    def __init__(self):
        self.trades = []
        self.next_order = 1000
        self.last_trade = None

    def get_trades(self, opened_only=True):
        return list(self.trades)

    def get_symbol(self, symbol):
        d = super().get_symbol(symbol)
        d.update({"ask": 100.0, "bid": 99.9, "stopsLevel": 0})
        return d

    def trade_transaction(self, **kwargs):
        self.last_trade = kwargs
        self.next_order += 1
        if kwargs.get("trade_type", 0) == 0:
            self.trades.append({
                "symbol": kwargs["symbol"], "cmd": kwargs["cmd"], "volume": kwargs["volume"],
                "open_price": kwargs["price"], "open_time": self.next_order, "position": self.next_order,
                "order": self.next_order, "profit": 0.0, "storage": 0.0, "commission": 0.0,
                "customComment": kwargs.get("custom_comment", ""), "closed": False,
                "sl": kwargs.get("sl", 0.0), "tp": kwargs.get("tp", 0.0),
            })
        return self.next_order

    def modify_position(self, position, symbol, cmd, volume, price, sl, tp, custom_comment=""):
        for t in self.trades:
            if int(t.get("position", 0)) == int(position):
                t["sl"] = sl; t["tp"] = tp
        self.next_order += 1
        return self.next_order

    def close_position(self, position, symbol, cmd, volume, price, custom_comment=""):
        for t in self.trades:
            if int(t.get("position", 0)) == int(position):
                t["closed"] = True
        self.next_order += 1
        return self.next_order

    def wait_trade_status(self, order, timeout_sec=8):
        return {"requestStatus": 3, "order": order, "message": None}


class GridExecutionTests(unittest.TestCase):
    def _settings(self):
        s = DEFAULT.copy()
        s.update({
            "autotrade_enabled": True,
            "grid_min_quality": 70,
            "grid_base_lot": 0.01,
            "grid_multiplier": 1.5,
            "grid_multiplier_hard_cap": 2.0,
            "grid_max_levels": 4,
            "grid_max_total_positions": 8,
            "grid_spacing_atr": 0.5,
            "grid_target_atr": 0.55,
            "grid_hard_stop_atr": 6.0,
            "grid_max_lot": 0.10,
            "grid_max_basket_loss_pct": 3.0,
            "grid_max_margin_use_pct": 30.0,
            "grid_max_spread_pct": 0.2,
            "max_daily_trades": 10,
            "grid_risk_from_deposit": False,
            "auto_risk_from_deposit": False,
        })
        return s

    def test_grid_starts_bounded_basket(self):
        client = FakeGridClient()
        with tempfile.TemporaryDirectory() as td:
            ctrl = GridMartingaleController(client, TradeJournal(Path(td) / "trades.jsonl"))
            seed = detect_grid_seed_signals(grid_test_candles(), "RANGE", self._settings())[-1]
            actions = ctrl.process("TEST", grid_test_candles(), seed, self._settings(), "demo", real_armed=False, news_blocked=False)
            self.assertTrue(actions)
            self.assertEqual(actions[0].kind, "START")
            self.assertTrue(actions[0].result.accepted)
            self.assertEqual(len(client.trades), 1)
            self.assertIn("TI-GRID5", client.trades[0]["customComment"])

    def test_grid_real_requires_arm(self):
        client = FakeGridClient()
        with tempfile.TemporaryDirectory() as td:
            ctrl = GridMartingaleController(client, TradeJournal(Path(td) / "trades.jsonl"))
            seed = detect_grid_seed_signals(grid_test_candles(), "RANGE", self._settings())[-1]
            with self.assertRaises(TradingGuardError):
                ctrl.process("TEST", grid_test_candles(), seed, self._settings(), "real", real_armed=False, news_blocked=False)

    def test_grid_multiplier_hard_cap(self):
        client = FakeGridClient()
        settings = self._settings(); settings["grid_multiplier"] = 2.2
        with tempfile.TemporaryDirectory() as td:
            ctrl = GridMartingaleController(client, TradeJournal(Path(td) / "trades.jsonl"))
            info = client.get_symbol("TEST")
            with self.assertRaises(TradingGuardError):
                ctrl._next_volume(info, 1, settings)

    def test_grid_adds_level_only_after_adverse_spacing(self):
        client = FakeGridClient()
        client.trades = [{
            "symbol":"TEST", "cmd":0, "volume":0.01, "open_price":101.0, "open_time":1,
            "position":900, "order":900, "profit":-5.0, "storage":0.0, "commission":0.0,
            "customComment":"TI-GRID5 LONG L0", "closed":False, "sl":96.0, "tp":101.5,
        }]
        with tempfile.TemporaryDirectory() as td:
            ctrl = GridMartingaleController(client, TradeJournal(Path(td) / "trades.jsonl"))
            actions = ctrl.process("TEST", grid_test_candles(), None, self._settings(), "demo", real_armed=False, news_blocked=False)
            self.assertTrue(actions)
            self.assertEqual(actions[0].kind, "ADD")
            self.assertTrue(actions[0].result.accepted)
            self.assertEqual(len([t for t in client.trades if not t.get("closed")]), 2)

    def test_grid_basket_loss_kill_switch_closes_owned_positions(self):
        client = FakeGridClient()
        client.trades = [{
            "symbol":"TEST", "cmd":0, "volume":0.02, "open_price":101.0, "open_time":1,
            "position":901, "order":901, "profit":-400.0, "storage":0.0, "commission":0.0,
            "customComment":"TI-GRID5 LONG L0", "closed":False, "sl":96.0, "tp":101.5,
        }]
        with tempfile.TemporaryDirectory() as td:
            ctrl = GridMartingaleController(client, TradeJournal(Path(td) / "trades.jsonl"))
            actions = ctrl.process("TEST", grid_test_candles(), None, self._settings(), "demo", real_armed=False, news_blocked=False)
            self.assertTrue(actions)
            self.assertEqual(actions[0].kind, "CLOSE_GUARD")
            self.assertTrue(client.trades[0]["closed"])

    def test_grid_news_blocks_new_basket(self):
        client = FakeGridClient()
        with tempfile.TemporaryDirectory() as td:
            ctrl = GridMartingaleController(client, TradeJournal(Path(td) / "trades.jsonl"))
            seed = detect_grid_seed_signals(grid_test_candles(), "RANGE", self._settings())[-1]
            actions = ctrl.process("TEST", grid_test_candles(), seed, self._settings(), "demo", real_armed=False, news_blocked=True)
            self.assertTrue(actions)
            self.assertEqual(actions[0].kind, "BLOCK")
            self.assertFalse(client.trades)


class V5PortfolioAndFibTests(unittest.TestCase):
    def test_grid_profiles_are_distinct(self):
        c = dict(DEFAULT)
        apply_grid_profile(c, "CONSERVATIVE")
        conservative = (c["grid_multiplier"], c["grid_max_levels"], c["grid_max_basket_loss_pct"])
        apply_grid_profile(c, "AGGRESSIVE")
        aggressive = (c["grid_multiplier"], c["grid_max_levels"], c["grid_max_basket_loss_pct"])
        self.assertLess(conservative[0], aggressive[0])
        self.assertLess(conservative[1], aggressive[1])
        self.assertLess(conservative[2], aggressive[2])

    def test_fibonacci_ratio_parser(self):
        self.assertEqual(parse_fib_ratios("0.618, 0.236,0.382,0.382"), [0.236, 0.382, 0.618])

    def test_fibonacci_grid_trigger(self):
        client = FakeGridClient()
        settings = self._base_grid_settings()
        settings.update({"grid_spacing_mode":"FIBONACCI", "grid_fib_ratios":"0.236,0.382", "grid_fib_lookback":20})
        rows = [{
            "symbol":"TEST", "cmd":0, "volume":0.01, "open_price":100.0, "open_time":1,
            "position":1, "order":1, "profit":0.0, "storage":0.0, "commission":0.0,
            "customComment":"TI-GRID5 MODERA FIB LONG L0", "closed":False,
        }]
        candles = [Candle(1+i, 100, 102, 98, 100, 1) for i in range(30)]
        ctrl = GridMartingaleController(client)
        trigger = ctrl._fib_trigger_price(rows, candles, "LONG", 1, settings)
        self.assertAlmostEqual(trigger, 100.0 - 0.236 * 4.0, places=6)
        ready, _ = ctrl._next_level_ready(rows, candles, "LONG", trigger - 0.01, 1.0, settings)
        self.assertTrue(ready)

    def _base_grid_settings(self):
        s = dict(DEFAULT)
        s.update({"grid_risk_from_deposit":False, "auto_risk_from_deposit":False})
        return s

    def test_deposit_risk_budget_equal_split(self):
        s = dict(DEFAULT)
        s.update({
            "reference_deposit": 12000.0,
            "portfolio_risk_pct": 1.5,
            "multi_strategy_enabled": True,
            "enabled_strategies": ["SMART_MONEY","OLD_MONEY","GRID_MARTINGALE"],
            "risk_allocation_mode": "equal",
            "max_risk_per_trade_pct": 2.0,
        })
        b = strategy_risk_budget(s, "SMART_MONEY", 99999)
        self.assertAlmostEqual(b.capital_base, 12000.0)
        self.assertAlmostEqual(b.portfolio_risk_amount, 180.0)
        self.assertAlmostEqual(b.strategy_risk_amount, 60.0)

    def test_deposit_risk_budget_weighted(self):
        s = dict(DEFAULT)
        s.update({
            "reference_deposit": 10000.0, "portfolio_risk_pct": 2.0,
            "enabled_strategies": ["SMART_MONEY","OLD_MONEY","GRID_MARTINGALE"],
            "risk_allocation_mode":"weights",
            "strategy_risk_weights":{"SMART_MONEY":2.0,"OLD_MONEY":1.0,"GRID_MARTINGALE":1.0},
        })
        self.assertAlmostEqual(strategy_risk_budget(s, "SMART_MONEY", 0).strategy_risk_amount, 100.0)
        self.assertAlmostEqual(strategy_risk_budget(s, "GRID_MARTINGALE", 0).strategy_risk_amount, 50.0)

    def test_directional_deposit_auto_sizing_uses_strategy_budget(self):
        settings = dict(DEFAULT)
        settings.update({
            "autotrade_enabled":True, "position_sizing":"deposit_auto", "auto_risk_from_deposit":True,
            "reference_deposit":10000.0, "portfolio_risk_pct":1.0,
            "enabled_strategies":["SMART_MONEY","OLD_MONEY"], "multi_strategy_enabled":True,
            "autotrade_min_quality":85, "autotrade_min_rr":2.0,
        })
        with tempfile.TemporaryDirectory() as td:
            tc = TradingController(FakeClient(), TradeJournal(Path(td)/"trades.jsonl"))
            p = tc.build_plan("TEST","M15",make_signal(),1_700_000_000_000,"demo",settings,real_armed=False,strategy="SMART_MONEY")
            # Total budget 100; equal split -> ~50 risk. Fake loss per 1 lot from 100 to 99 is 100.
            self.assertAlmostEqual(p.risk_amount, 50.0, places=6)
            self.assertAlmostEqual(p.volume, 0.5, places=6)

    def test_grid_deposit_auto_can_size_basket_when_budget_is_sufficient(self):
        client = FakeGridClient()
        settings = self._base_grid_settings()
        settings.update({
            "grid_risk_from_deposit":True, "auto_risk_from_deposit":True,
            "reference_deposit":100000.0, "portfolio_risk_pct":2.0,
            "enabled_strategies":["GRID_MARTINGALE"], "multi_strategy_enabled":True,
            "grid_max_levels":3, "grid_multiplier":1.2, "grid_max_lot":2.0,
            "grid_spacing_mode":"ATR",
        })
        with tempfile.TemporaryDirectory() as td:
            ctrl = GridMartingaleController(client, TradeJournal(Path(td)/"trades.jsonl"))
            seed = detect_grid_seed_signals(grid_test_candles(), "RANGE", settings)[-1]
            actions = ctrl.process("TEST", grid_test_candles(), seed, settings, "demo", real_armed=False, news_blocked=False)
            self.assertTrue(actions and actions[0].kind == "START")
            self.assertGreater(actions[0].result.plan.volume, 0)

    def test_same_symbol_different_strategy_allowed(self):
        class ExistingSMCClient(FakeClient):
            def get_trades(self, opened_only=True):
                return [{"symbol":"TEST","closed":False,"customComment":"TI-V5 SMC LONG Q90"}]
        settings = dict(DEFAULT)
        settings.update({
            "autotrade_enabled":True, "auto_risk_from_deposit":False, "position_sizing":"risk_pct",
            "max_open_trades":6, "max_open_per_symbol":3, "max_open_per_symbol_per_strategy":1,
        })
        with tempfile.TemporaryDirectory() as td:
            tc = TradingController(ExistingSMCClient(), TradeJournal(Path(td)/"trades.jsonl"))
            # OLD can coexist with an SMC trade on the same symbol.
            p = tc.build_plan("TEST","M15",make_signal(),1_700_000_000_001,"demo",settings,real_armed=False,strategy="OLD_MONEY")
            self.assertGreater(p.volume, 0)
            # Another SMC is blocked by per-strategy-per-symbol guard.
            with self.assertRaises(TradingGuardError):
                tc.build_plan("TEST","M15",make_signal(),1_700_000_000_002,"demo",settings,real_armed=False,strategy="SMART_MONEY")


if __name__ == "__main__":
    unittest.main()
