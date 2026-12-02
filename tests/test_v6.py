import csv
import json
import tempfile
import unittest
from pathlib import Path

from algorithm_packages import AlgorithmLibrary, AlgorithmPackage, load_package, save_package
from models import Candle, Signal
from research_engine import build_bars, exact_tick_trades, metrics_from_trades


class AlgorithmPackageTests(unittest.TestCase):
    def test_install_activate_and_forbidden_risk_key(self):
        with tempfile.TemporaryDirectory() as td:
            src=Path(td)/"x.tialgo"
            src.write_text(json.dumps({
                "schema_version":1,"package_id":"test.smc","name":"Test","version":"1",
                "author":"Tester","base_strategy":"SMART_MONEY",
                "parameters":{"displacement_atr":1.3,"mode":"real","portfolio_risk_pct":9.0}
            }),encoding="utf-8")
            lib=AlgorithmLibrary(Path(td)/"lib")
            pkg,ignored=lib.install(src)
            self.assertIn("mode",ignored);self.assertIn("portfolio_risk_pct",ignored)
            lib.activate(pkg.package_id)
            out=lib.apply_active({"displacement_atr":1.0,"mode":"demo","portfolio_risk_pct":1.0})
            self.assertEqual(out["displacement_atr"],1.3)
            self.assertEqual(out["mode"],"demo")
            self.assertEqual(out["portfolio_risk_pct"],1.0)


class TickResearchTests(unittest.TestCase):
    def _make_ticks(self, td):
        p=Path(td)/"EURUSD_2026.csv"
        rows=[]
        base=1_700_000_000_000
        # 5 minutes of ticks, every 30s, gradually up
        for i in range(12):
            bid=1.1000+i*0.0001
            rows.append([base+i*30_000,bid+0.0002,bid,1,1])
        with p.open("w",newline="",encoding="utf-8") as f:
            w=csv.writer(f);w.writerow(["timestamp","askPrice","bidPrice","askVolume","bidVolume"]);w.writerows(rows)
        return p,base

    def test_build_bars(self):
        with tempfile.TemporaryDirectory() as td:
            p,base=self._make_ticks(td)
            frames,n=build_bars([p],periods=("M1","M5"))
            self.assertEqual(n,12)
            self.assertGreaterEqual(len(frames["M1"]),5)
            self.assertGreaterEqual(len(frames["M5"]),1)

    def test_exact_long_tick_exit(self):
        with tempfile.TemporaryDirectory() as td:
            p,base=self._make_ticks(td)
            candles=[Candle(base,1.1,1.1015,1.1,1.101,0)]
            s=Signal("LONG",0,0,1.1002,1.0990,1.1008,0.5,80,1.1,1.1,None,None,"test")
            trades=exact_tick_trades([p],candles,[s],"SMART_MONEY","M1",max_holding_bars=10)
            self.assertTrue(trades)
            self.assertIn(trades[0].outcome,("WIN","HORIZON"))
            m=metrics_from_trades(trades)
            self.assertEqual(m.trades,1)

if __name__=="__main__":unittest.main()
