import json
import csv
import tempfile
import unittest
from pathlib import Path

from algorithm_packages import AlgorithmLibrary, AlgorithmPackage, save_package
from herman_recovery import recovery_as_grid_settings, HermanAdaptiveRecoveryController, detect_herman_recovery_signals
from market_context import MTFAnalysis
from risk_manager import strategy_risk_budget
from sample_data import grid_sample_candles
from models import Signal
from trading import TradeJournal
from tests.test_suite import FakeGridClient, grid_test_candles
from settings import DEFAULT
from strategy_genome import automatic_style, select_package, normalize_symbol
from research_engine import exact_hare_trades, BacktestMetrics
from research_optimizer import CandidateResult, export_best_tialgo, mutate_settings

ROOT = Path(__file__).resolve().parents[1]


class LuizaPackageTests(unittest.TestCase):
    def test_21_bundled_luiza_packages(self):
        files = sorted((ROOT / "algorithm_library").glob("Luiza_*.tialgo"))
        self.assertEqual(len(files), 21)
        symbols = {"US500","US100","GOLD","USDJPY","GBPUSD","EURUSD","DE40"}
        seen = set()
        for path in files:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["base_strategy"], "HERMAN_RECOVERY")
            self.assertEqual(data["research"]["status"], "HEURISTIC_UNVALIDATED")
            self.assertEqual(data["author"], "Herman Batts")
            sym = data["routing"]["symbols"][0]
            self.assertIn(sym, symbols)
            profile = data["routing"]["profile"]
            self.assertIn(profile, {"AGGRESSIVE","NEUTRAL","SLOW"})
            seen.add((sym, profile))
        self.assertEqual(len(seen), 21)

    def test_slow_is_bounded_more_tightly_than_aggressive(self):
        for sym in ("US500","US100","GOLD","USDJPY","GBPUSD","EURUSD","DE40"):
            slow = json.loads((ROOT / "algorithm_library" / f"Luiza_{sym}_SLOW.tialgo").read_text(encoding="utf-8"))["parameters"]
            agg = json.loads((ROOT / "algorithm_library" / f"Luiza_{sym}_AGGRESSIVE.tialgo").read_text(encoding="utf-8"))["parameters"]
            self.assertEqual(slow["hare_volume_mode"], "LINEAR")
            self.assertEqual(slow["hare_multiplier"], 1.0)
            self.assertLess(slow["hare_max_levels"], agg["hare_max_levels"])
            self.assertLess(slow["hare_max_basket_loss_pct"], agg["hare_max_basket_loss_pct"])
            self.assertGreater(slow["hare_min_quality"], agg["hare_min_quality"])


class GenomeTests(unittest.TestCase):
    def _analysis(self, regime, vol=1.0, align=70):
        return MTFAnalysis({"D1":"RANGE","H4":"RANGE","M15":"RANGE"}, "RANGE", align, regime, vol, "M15", "D1:RANGE")

    def test_symbol_suffixes_route_to_luiza_canonical_names(self):
        self.assertEqual(normalize_symbol("US500.IND"), "US500")
        self.assertEqual(normalize_symbol("EURUSD.STP"), "EURUSD")
        self.assertEqual(normalize_symbol("XAUUSD"), "GOLD")

    def test_auto_style_is_defensive_in_high_vol(self):
        self.assertEqual(automatic_style(self._analysis("HIGH_VOL", 1.8, 80)), "SLOW")
        self.assertEqual(automatic_style(self._analysis("RANGE", 0.8, 0)), "AGGRESSIVE")
        self.assertEqual(automatic_style(self._analysis("RANGE", 1.1, 0)), "NEUTRAL")

    def test_validated_profile_beats_heuristic(self):
        with tempfile.TemporaryDirectory() as td:
            lib = AlgorithmLibrary(td)
            # Install a bundled heuristic neutral package.
            lib.install(ROOT / "algorithm_library" / "Luiza_EURUSD_NEUTRAL.tialgo")
            pkg = AlgorithmPackage(
                package_id="validated.eurusd.neutral", name="Validated EURUSD", version="2.0", author="Herman Batts",
                base_strategy="HERMAN_RECOVERY", parameters={"hare_min_quality": 81},
                research={"status":"WALK_FORWARD_TICK_VALIDATED", "stability_score":88.0, "expectancy_r":0.25},
                routing={"symbols":["EURUSD"], "timeframes":["M15"], "regimes":["RANGE"], "profile":"NEUTRAL"},
            )
            p = Path(td) / "validated.tialgo"
            save_package(pkg, p); lib.install(p)
            d = select_package(lib, "EURUSD", "M15", self._analysis("RANGE", 1.1, 0), "NEUTRAL")
            self.assertTrue(d.validated)
            self.assertEqual(d.package.package_id, "validated.eurusd.neutral")


class HareEngineTests(unittest.TestCase):
    def test_linear_mode_forces_multiplier_one(self):
        s = dict(DEFAULT)
        s.update({"hare_volume_mode":"LINEAR", "hare_multiplier":1.65})
        mapped = recovery_as_grid_settings(s)
        self.assertEqual(mapped["grid_multiplier"], 1.0)

    def test_hare_risk_budget_uses_own_strategy_weight(self):
        s = dict(DEFAULT)
        s.update({
            "reference_deposit":10000.0, "portfolio_risk_pct":2.0, "multi_strategy_enabled":True,
            "enabled_strategies":["GRID_MARTINGALE","HERMAN_RECOVERY"], "risk_allocation_mode":"weights",
            "strategy_risk_weights":{"GRID_MARTINGALE":3.0,"HERMAN_RECOVERY":1.0},
        })
        b = strategy_risk_budget(s, "HERMAN_RECOVERY", 10000)
        self.assertAlmostEqual(b.strategy_risk_amount, 50.0, places=6)

    def test_recovery_detector_is_deterministic_and_safe(self):
        c = grid_sample_candles()
        a = MTFAnalysis({"D1":"RANGE","H4":"RANGE","M15":"RANGE"}, "RANGE", 0, "RANGE", 0.9, "M15", "D1:RANGE • H4:RANGE • M15:RANGE")
        s = dict(DEFAULT)
        s["hare_entry_model"] = "BOLLINGER"
        x1 = detect_herman_recovery_signals(c, a, s)
        x2 = detect_herman_recovery_signals(c, a, s)
        self.assertEqual([(x.side,x.entry_idx,x.score) for x in x1], [(x.side,x.entry_idx,x.score) for x in x2])


    def test_hare_can_start_isolated_bounded_basket(self):
        from pathlib import Path
        import tempfile
        client = FakeGridClient()
        settings = dict(DEFAULT)
        settings.update({
            "auto_risk_from_deposit": False, "hare_risk_from_deposit": False,
            "hare_min_quality": 70, "hare_base_lot": 0.01, "hare_volume_mode":"LINEAR",
            "hare_max_levels": 3, "hare_max_total_positions": 6, "hare_max_margin_use_pct": 30.0,
            "hare_max_spread_pct": 0.3, "max_open_trades": 6, "max_daily_trades": 10,
        })
        seed = Signal("LONG", 110, 112, 99.9, 95.0, 100.5, 0.12, 82, 96.0, 95.5, None, None, "test HARE seed")
        with tempfile.TemporaryDirectory() as td:
            ctrl = HermanAdaptiveRecoveryController(client, TradeJournal(Path(td) / "hare.jsonl"))
            actions = ctrl.process("TEST", grid_test_candles(), seed, settings, "demo", real_armed=False, news_blocked=False)
            self.assertTrue(actions)
            self.assertEqual(actions[0].kind, "START")
            self.assertTrue(actions[0].result.accepted)
            self.assertEqual(len(ctrl.positions("TEST")), 1)
            self.assertIn("TI-HARE7", client.trades[0]["customComment"])

    def test_controller_uses_hare_risk_namespace(self):
        class Dummy: pass
        ctrl = HermanAdaptiveRecoveryController(Dummy())
        self.assertEqual(ctrl._risk_strategy(), "HERMAN_RECOVERY")


class HareResearchTests(unittest.TestCase):
    def test_optimizer_generates_bounded_hare_candidate(self):
        import random
        s = mutate_settings(DEFAULT, "HERMAN_RECOVERY", random.Random(7))
        self.assertIn(s["hare_entry_model"], {"BOLLINGER","FRACTAL","SMART_MONEY","HYBRID"})
        self.assertLessEqual(float(s["hare_multiplier"]), 1.70)
        self.assertLessEqual(int(s["hare_max_levels"]), 5)
        self.assertFalse(bool(s["hare_allow_countertrend"]))

    def test_exported_validated_hare_contains_routing_and_stability(self):
        with tempfile.TemporaryDirectory() as td:
            m1=BacktestMetrics(trades=100,expectancy_r=.20,max_drawdown_r=10,profit_factor=1.4)
            m2=BacktestMetrics(trades=50,expectancy_r=.18,max_drawdown_r=8,profit_factor=1.35)
            m3=BacktestMetrics(trades=30,expectancy_r=.15,max_drawdown_r=7,profit_factor=1.3)
            c=CandidateResult(12.0, dict(DEFAULT), m1,m2,m2,test_tick=m3,test_tick_trades=30)
            out=Path(td)/"best.tialgo"
            export_best_tialgo(c,"GOLD","HERMAN_RECOVERY","M15",{"ticks_seen":123},out)
            d=json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(d["routing"]["symbols"],["GOLD"])
            self.assertIn("WALK_FORWARD_TICK_VALIDATED",d["research"]["status"])
            self.assertGreater(d["research"]["stability_score"],0)

    def test_exact_hare_tick_target(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"EURUSD_2026.csv"
            base=1_700_000_000_000
            Candle = __import__('models').Candle
            candles=[]
            for j in range(20):
                px=1.1000 + (j%3)*0.0001
                candles.append(Candle(base+j*60_000,px,px+0.0005,px-0.0005,px+0.0001,1))
            seed_idx=15
            rows=[]
            tick_start=base+(seed_idx+1)*60_000
            for i in range(20):
                bid=1.1000+i*0.00015
                rows.append([tick_start+i*10_000,bid+0.0001,bid,1,1])
            with p.open("w",newline="",encoding="utf-8") as f:
                w=csv.writer(f);w.writerow(["timestamp","askPrice","bidPrice","askVolume","bidVolume"]);w.writerows(rows)
            seed=Signal("LONG",seed_idx,seed_idx,1.1001,1.0950,1.1010,0.2,85,1.099,1.098,None,None,"hare")
            st=dict(DEFAULT); st.update({"hare_target_atr":0.20,"hare_hard_stop_atr":5.0,"hare_max_levels":2,"hare_volume_mode":"LINEAR","hare_spacing_mode":"ATR","hare_rollback_candle":False})
            trades=exact_hare_trades([p],candles,[seed],"M1",st,max_holding_bars=10)
            self.assertTrue(trades)
            self.assertEqual(trades[0].strategy,"HERMAN_RECOVERY")
            self.assertIn(trades[0].outcome,{"WIN","HORIZON"})


if __name__ == "__main__":
    unittest.main()
