import unittest
from copy import deepcopy

from models import Candle, Signal
from mtf_engine import build_execution_analysis, filter_directional_signals, sanitize_timeframes, timeframe_risk_share
from settings import DEFAULT
from simple_profiles import apply_simple_profile


def candles(trend=1.0, n=260):
    out=[]
    base=100.0
    for i in range(n):
        cycle=i%20
        drift=(i//20) * 2.0 * trend
        wave=(cycle if cycle<10 else 20-cycle) * 0.30 * trend
        px=base+drift+wave
        out.append(Candle(i*60000, px-0.10, px+0.20, px-0.20, px, 1.0))
    return out


class MTFV9Tests(unittest.TestCase):
    def test_sanitize_timeframes_orders_and_limits(self):
        self.assertEqual(sanitize_timeframes(["D1","M5","H1","M5","W1"]), ["M5","H1","D1"])

    def test_trend_filter_uses_higher_selected_tfs(self):
        s=deepcopy(DEFAULT); s["mtf_mode"]="TREND_FILTER"
        frames={"M5":candles(1),"M15":candles(1),"H1":candles(1),"H4":candles(1),"D1":candles(1)}
        a=build_execution_analysis(frames,"M5",s)
        self.assertEqual(a.consensus,"BULLISH")
        self.assertGreaterEqual(a.alignment,60)
        self.assertIn("MODE:TREND_FILTER",a.context_text)

    def test_directional_filter_blocks_conflict(self):
        s=deepcopy(DEFAULT); s["mtf_mode"]="CONFIRMATION"; s["mtf_confirmation_min_alignment"]=60
        frames={"M5":candles(-1),"H1":candles(-1),"H4":candles(-1)}
        a=build_execution_analysis(frames,"M5",s)
        sig=Signal("LONG",10,10,100,99,102,2,90,99,98,None,None,"x")
        self.assertEqual(filter_directional_signals([sig],a,s),[])

    def test_directional_risk_is_shared_across_timeframes(self):
        s=deepcopy(DEFAULT)
        tfs=["M5","M15","M30","H1","H4","D1"]
        shares=[timeframe_risk_share(tf,tfs,s) for tf in tfs]
        self.assertAlmostEqual(sum(shares),1.0,places=9)
        self.assertGreater(shares[-1],shares[0])

    def test_simple_profile_sets_dynamic_lot_and_horizon(self):
        s=apply_simple_profile(DEFAULT,"Консервативный","Все таймфреймы","Низкий")
        self.assertEqual(s["position_sizing"],"deposit_auto")
        self.assertEqual(s["analysis_timeframes"],["M5","M15","M30","H1","H4","D1"])
        self.assertLessEqual(s["portfolio_risk_pct"],s["portfolio_risk_hard_cap_pct"])

if __name__ == '__main__':
    unittest.main()
