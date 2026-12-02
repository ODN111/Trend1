import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from settings import DEFAULT
from trading import TradingController, TradeJournal
from tests.test_suite import FakeClient, make_signal


class SignalControlHotfixTests(unittest.TestCase):
    def test_history_filter_can_be_disabled_without_changing_signal_math(self):
        settings = DEFAULT.copy()
        settings.update({
            "autotrade_enabled": True,
            "autotrade_require_history": False,
            "autotrade_min_quality": 85,
            "autotrade_min_rr": 2.0,
            "max_spread_pct": 0.2,
        })
        sig = make_signal()
        sig.historical_hit_rate = 1.0
        sig.historical_sample = 1
        with tempfile.TemporaryDirectory() as td:
            tc = TradingController(FakeClient(), TradeJournal(Path(td) / "trades.jsonl"))
            plan = tc.build_plan("TEST", "M15", sig, 1_700_000_000_000, "demo", settings, real_armed=False)
            self.assertGreater(plan.volume, 0)

    def test_vps_market_data_cache_is_not_present(self):
        self.assertFalse((ROOT / "market_data_cache.py").exists())
        text = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertNotIn("MarketDataCache", text)
        self.assertNotIn("market_data_cache", text)

    def test_settings_ui_exposes_signal_alert_and_history_gate(self):
        text = (ROOT / "pro_ui.py").read_text(encoding="utf-8")
        self.assertIn('"notify_watch_signals", "Уведомления по торговым сигналам"', text)
        self.assertIn('"autotrade_require_history", "Блокировать сделки по историческому hit-rate"', text)
        self.assertIn("Если исторический фильтр выключен", text)


if __name__ == "__main__":
    unittest.main()
