from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace

from deployment_policy import deployment_key, deployment_permission
from execution_readiness import evaluate_execution_readiness, readiness_summary
from settings import DEFAULT


ROOT = Path(__file__).resolve().parents[1]


def signal(**changes):
    values = {
        "score": 100,
        "rr": 3.0,
        "historical_sample": 25,
        "historical_hit_rate": 70.0,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def configured_settings(**changes):
    values = dict(DEFAULT)
    values.update({
        "autotrade_enabled": True,
        "autotrade_symbols": ["EURUSD"],
        "enabled_strategies": ["SMART_MONEY"],
        "analysis_timeframes": ["M15"],
        "strategy_timeframes": {"SMART_MONEY": ["M15"]},
        "deployment_matrix_enabled": True,
        "deployment_default_mode": "SHADOW",
        "deployment_matrix": {deployment_key("SMART_MONEY", "EURUSD", "M15"): "DEMO"},
        "autotrade_require_history": True,
        "autotrade_block_news": True,
        "global_risk_manual_freeze": False,
    })
    values.update(changes)
    return values


class ExecutionReadinessTests(unittest.TestCase):
    def evaluate(self, settings, sig=None, **changes):
        symbol = changes.pop("symbol", "EURUSD")
        mode = changes.pop("connected_mode", "demo")
        permission = deployment_permission(settings, "SMART_MONEY", symbol, "M15", mode)
        params = {
            "strategy": "SMART_MONEY",
            "symbol": symbol,
            "timeframe": "M15",
            "connected": True,
            "connected_mode": mode,
            "autotrade_armed": True,
            "deployment": permission,
            "signal": sig or signal(),
            "news_blocked": False,
            "runtime_available": True,
        }
        params.update(changes)
        return evaluate_execution_readiness(settings, **params)

    def test_fully_configured_demo_is_ready(self):
        result = self.evaluate(
            configured_settings(),
            portfolio_decision=SimpleNamespace(allowed=True, reason="PIE ALLOW"),
            global_risk_decision=SimpleNamespace(allowed=True, reason="GRK ALLOW"),
        )
        self.assertTrue(result["ready"])
        self.assertEqual(result["status"], "READY")
        self.assertEqual(result["blockers"], [])

    def test_quality_100_does_not_bypass_history_filter(self):
        result = self.evaluate(
            configured_settings(),
            signal(historical_sample=0, historical_hit_rate=None),
        )
        self.assertFalse(result["ready"])
        self.assertIn("HISTORY", {item["code"] for item in result["blockers"]})
        self.assertIn("Нет hit-rate", readiness_summary(result))

    def test_each_common_configuration_block_is_named(self):
        cfg = configured_settings(
            autotrade_enabled=False,
            autotrade_symbols=["GOLD"],
            enabled_strategies=["LUIZA"],
            strategy_timeframes={"SMART_MONEY": ["H1"]},
            deployment_matrix={},
            global_risk_manual_freeze=True,
        )
        result = self.evaluate(cfg, connected=False, autotrade_armed=False)
        codes = {item["code"] for item in result["blockers"]}
        for expected in ("XAPI", "AUTO_MODULE", "AUTO_ARM", "STRATEGY", "SYMBOL", "TIMEFRAME", "DEPLOYMENT", "MANUAL_FREEZE"):
            self.assertIn(expected, codes)

    def test_broker_symbol_suffix_matches_explicit_auto_symbol(self):
        result = self.evaluate(configured_settings(), symbol="EURUSD.demo")
        symbol_check = next(item for item in result["checks"] if item["code"] == "SYMBOL")
        self.assertTrue(symbol_check["allowed"])

    def test_diagnostic_module_cannot_send_orders(self):
        source = (ROOT / "execution_readiness.py").read_text(encoding="utf-8")
        self.assertNotIn("trade_transaction", source)
        self.assertNotIn("open_trade", source)

    def test_ui_has_separate_execution_column_and_typed_controls(self):
        source = (ROOT / "pro_ui.py").read_text(encoding="utf-8")
        for contract in (
            "Исполнение сигнала", "1. Допуск к исполнению", "2. Фильтры сигнала",
            "3. Объём и риск-блокировки", "Подготовить выбранное к DEMO",
            "signal_execution_status", "MultiChoiceEditor", "SETTING_CHOICES_RU",
            "_make_advanced_setting_editor", "QCheckBox", "QComboBox",
        ):
            self.assertIn(contract, source)

    def test_demo_helper_does_not_grant_real(self):
        source = (ROOT / "pro_ui.py").read_text(encoding="utf-8")
        method = source.split("def _prepare_selected_demo_execution", 1)[1].split("def _filter_settings", 1)[0]
        self.assertIn('= "DEMO"', method)
        self.assertNotIn('= "REAL"', method)
        self.assertIn("НЕ разрешает REAL", method)


if __name__ == "__main__":
    unittest.main()
