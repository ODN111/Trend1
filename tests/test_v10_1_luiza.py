from __future__ import annotations

import tempfile
import threading
import unittest
import random
from pathlib import Path

from headless_controller import HeadlessController
from luiza_strategy import (
    LuizaStrategyController,
    detect_luiza_signals,
    luiza_as_hare_settings,
    luiza_raw_base_lot,
)
from models import MTFAnalysis, Signal
from portfolio_intelligence import strategy_from_comment, symbol_cluster
from risk_manager import strategy_risk_budget
from sample_data import grid_sample_candles
from settings import DEFAULT, VALID_STRATEGIES, _coerce
from tests.test_suite import FakeGridClient, grid_test_candles
from trading import TradeJournal
from algorithm_packages import package_from_settings, validate_package
from research_optimizer import mutate_settings


class Equity1000Client(FakeGridClient):
    def get_margin_level(self):
        return {"balance": 1000.0, "equity": 1000.0, "margin_free": 900.0}


class LuizaStrategyV101Tests(unittest.TestCase):
    def test_luiza_is_independent_default_strategy(self):
        self.assertIn("LUIZA", VALID_STRATEGIES)
        self.assertIn("LUIZA", DEFAULT["enabled_strategies"])
        self.assertEqual(DEFAULT["luiza_deposit_unit"], 100.0)
        self.assertEqual(DEFAULT["luiza_lot_per_unit"], 0.01)

    def test_requested_deposit_volume_scale(self):
        s = dict(DEFAULT)
        self.assertAlmostEqual(luiza_raw_base_lot(99.99, s), 0.0)
        self.assertAlmostEqual(luiza_raw_base_lot(100.0, s), 0.01)
        self.assertAlmostEqual(luiza_raw_base_lot(500.0, s), 0.05)
        self.assertAlmostEqual(luiza_raw_base_lot(1000.0, s), 0.10)

    def test_luiza_starts_with_separate_comment_and_point_one_lot(self):
        client = Equity1000Client()
        settings = dict(DEFAULT)
        settings.update({
            "luiza_min_quality": 70,
            "luiza_volume_mode": "LINEAR",
            "luiza_max_levels": 3,
            "luiza_max_total_positions": 6,
            "luiza_max_margin_use_pct": 30.0,
            "luiza_max_spread_pct": 0.3,
            "max_open_trades": 6,
            "max_daily_trades": 10,
        })
        seed = Signal("LONG", 110, 112, 99.9, 95.0, 100.5, 0.12, 82, 96.0, 95.5, None, None, "Luiza test seed")
        with tempfile.TemporaryDirectory() as directory:
            ctrl = LuizaStrategyController(client, TradeJournal(Path(directory) / "luiza.jsonl"))
            actions = ctrl.process("TEST", grid_test_candles(), seed, settings, "demo", real_armed=False, news_blocked=False)
        self.assertEqual(actions[0].kind, "START")
        self.assertAlmostEqual(actions[0].result.plan.volume, 0.10)
        self.assertIn("TI-LUIZA10", client.trades[0]["customComment"])
        self.assertNotIn("TI-HARE7", client.trades[0]["customComment"])
        self.assertEqual(ctrl._risk_strategy(), "LUIZA")

    def test_luiza_open_positions_are_recognized_separately(self):
        self.assertEqual(strategy_from_comment("TI-LUIZA10 NEUTRAL LONG L0"), "LUIZA")
        self.assertEqual(strategy_from_comment("TI-HARE7 NEUTRAL LONG L0"), "HERMAN_RECOVERY")

    def test_speedrun_style_point_spacing_is_supported(self):
        client = Equity1000Client()
        ctrl = LuizaStrategyController(client)
        rows = [{"symbol": "TEST", "open_price": 100.0, "cmd": 0, "volume": 0.1}]
        mapped = luiza_as_hare_settings({
            **DEFAULT,
            "luiza_spacing_mode": "POINTS",
            "luiza_step_points": 100,
            "luiza_rollback_enabled": False,
        })
        from herman_recovery import recovery_as_grid_settings
        grid = recovery_as_grid_settings(mapped)
        ready, text = ctrl._next_level_ready(rows, grid_test_candles(), "LONG", 98.9, 1.0, grid)
        self.assertTrue(ready)
        self.assertIn("POINTS", text)

    def test_luiza_signal_engine_is_deterministic_and_identified(self):
        candles = grid_sample_candles()
        analysis = MTFAnalysis(
            {"D1": "RANGE", "H4": "RANGE", "M15": "RANGE"},
            "RANGE", 0, "RANGE", 0.9, "M15", "test",
        )
        settings = {**DEFAULT, "luiza_entry_model": "BOLLINGER"}
        first = detect_luiza_signals(candles, analysis, settings)
        second = detect_luiza_signals(candles, analysis, settings)
        self.assertEqual([(x.side, x.entry_idx, x.score) for x in first], [(x.side, x.entry_idx, x.score) for x in second])
        for signal in first:
            self.assertIn("Luiza independent strategy", signal.quality_factors)

    def test_each_strategy_has_independent_all_timeframe_defaults(self):
        clean = _coerce({})
        expected = ["M5", "M15", "M30", "H1", "H4", "D1"]
        for strategy in VALID_STRATEGIES:
            self.assertEqual(clean["strategy_timeframes"][strategy], expected)
        controller = object.__new__(HeadlessController)
        controller.s = _coerce({})
        controller.s["strategy_timeframes"]["LUIZA"] = ["M15", "H1"]
        controller.s["strategy_timeframes"]["SMART_MONEY"] = ["M5", "D1"]
        self.assertEqual(controller._selected_algorithm_tfs("LUIZA"), ["M15", "H1"])
        self.assertEqual(controller._selected_algorithm_tfs("SMART_MONEY"), ["M5", "D1"])

    def test_scanner_evaluates_only_each_strategys_selected_timeframes(self):
        controller = object.__new__(HeadlessController)
        controller.s = _coerce({})
        controller.s["watchlist"] = ["TEST"]
        controller.scan_lock = threading.Lock()
        controller.global_outcomes = []
        controller._news_block = lambda: False
        candles = grid_sample_candles()
        controller._fetch_frames_for_tfs = lambda _symbol, tfs: (
            "TEST", {tf: candles for tf in tfs}
        )
        calls: list[tuple[str, str]] = []

        def signals(_symbol, _candles, analysis, strategy):
            calls.append((strategy, analysis.execution_tf))
            return []

        controller._signals_for_strategy = signals
        controller._current_signals = lambda *_args: []
        kind, rows = controller._scan_worker(
            process_actions=False,
            tf_snapshot={"SMART_MONEY": ["M5"], "LUIZA": ["H1", "D1"]},
            strategy_snapshot=["SMART_MONEY", "LUIZA"],
        )
        self.assertEqual(kind, "scan")
        self.assertEqual(set(calls), {("SMART_MONEY", "M5"), ("LUIZA", "H1"), ("LUIZA", "D1")})
        self.assertEqual({(row["strategy"], row["tf"]) for row in rows}, set(calls))

    def test_new_fx_symbols_share_usd_fx_cluster_and_luiza_risk_budget(self):
        for symbol in ("AUDUSD", "NZDUSD", "USDCHF", "USDCAD"):
            self.assertIn(symbol, DEFAULT["watchlist"])
            self.assertEqual(symbol_cluster(symbol), "USD_FX")
        budget = strategy_risk_budget(DEFAULT, "LUIZA", 10000.0)
        self.assertEqual(budget.strategy, "LUIZA")
        self.assertGreater(budget.strategy_risk_amount, 0)

    def test_luiza_parameter_sets_are_exportable_as_tialgo(self):
        package = package_from_settings("LUIZA", DEFAULT, name="Luiza Herman set")
        restored, warnings = validate_package(package.to_dict())
        self.assertFalse(warnings)
        self.assertEqual(restored.base_strategy, "LUIZA")
        self.assertIn("luiza_lot_per_unit", restored.parameters)
        self.assertNotIn("autotrade_enabled", restored.parameters)

    def test_research_optimizer_mutates_only_bounded_luiza_geometry(self):
        candidate = mutate_settings(DEFAULT, "LUIZA", random.Random(10))
        self.assertIn(candidate["luiza_entry_model"], {"BOLLINGER", "FRACTAL", "SMART_MONEY", "HYBRID"})
        self.assertLessEqual(candidate["luiza_multiplier"], 1.70)
        self.assertLessEqual(candidate["luiza_max_levels"], 5)
        self.assertFalse(candidate["luiza_allow_countertrend"])


if __name__ == "__main__":
    unittest.main()
