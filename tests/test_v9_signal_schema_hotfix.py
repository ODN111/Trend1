import unittest
from unittest.mock import patch

from models import Candle, MTFAnalysis, Signal, Zone
import herman_recovery


class TestV9SignalSchemaHotfix(unittest.TestCase):
    def test_no_legacy_signal_attrs_in_hare_source(self):
        import inspect
        src = inspect.getsource(herman_recovery._smc_seeds)
        self.assertNotIn("s.sweep_idx", src)
        self.assertNotIn("s.ob", src)
        self.assertIn("s.signal_idx", src)
        self.assertIn("s.order_block", src)

    def test_smc_seed_adapter_accepts_current_signal_schema(self):
        candles = [Candle(i * 60000, 100, 101, 99, 100.2, 10) for i in range(40)]
        analysis = MTFAnalysis({}, "BULLISH", 100, "TREND", 1.0, "M5", "test")
        zone = Zone(99.5, 100.0, 25, "OB")
        source_signal = Signal(
            "LONG", 25, 30, 100.2, 99.0, 102.0, 1.5, 75,
            99.7, 99.2, None, zone, "test signal"
        )
        fake_atr = [1.0] * len(candles)
        with patch.object(herman_recovery, "detect_signals", return_value=[source_signal]), \
             patch.object(herman_recovery, "atr", return_value=fake_atr):
            rows = herman_recovery._smc_seeds(candles, analysis, {})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].signal_idx, 25)
        self.assertIs(rows[0].order_block, zone)


if __name__ == "__main__":
    unittest.main()
