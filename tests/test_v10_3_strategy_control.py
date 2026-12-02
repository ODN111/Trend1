from __future__ import annotations

import time
import unittest
from unittest.mock import patch

from deployment_policy import (
    deployment_key,
    deployment_mode,
    deployment_permission,
    deployment_rows,
    sanitize_matrix,
)
from global_risk import GlobalRiskKernel, apply_global_risk_decision
from settings import _coerce


class FakeClient:
    def __init__(self):
        self.margin = {"equity": 10000.0, "balance": 10000.0, "margin": 0.0, "margin_free": 10000.0}
        self.open_trades = []
        self.history = []
        self.trade_commands = 0

    def get_margin_level(self):
        return dict(self.margin)

    def get_trades(self, _opened=True):
        return list(self.open_trades)

    def get_trades_history(self, _start=0, _end=0):
        return list(self.history)

    def get_profit_calculation(self, _symbol, cmd, volume, open_price, close_price):
        direction = 1.0 if int(cmd) == 0 else -1.0
        return direction * (float(close_price) - float(open_price)) * float(volume) * 100000.0

    def trade_transaction(self, **_kwargs):
        self.trade_commands += 1
        raise AssertionError("Global Risk Kernel must not send broker commands")


class FakeAudit:
    def __init__(self, issues=None):
        self.issues = list(issues or [])

    def latest_reconciliation(self):
        return {"run_id": "RC-1", "issues": len(self.issues)} if self.issues else {}

    def reconciliation_issues(self, _limit=1000):
        return list(self.issues)


def settings(**changes):
    base = {
        "deployment_matrix_enabled": True,
        "deployment_default_mode": "SHADOW",
        "deployment_matrix": {},
        "watchlist": ["EURUSD", "GOLD"],
        "shadow_mode_enabled": True,
        "global_risk_kernel_enabled": True,
        "global_risk_manual_freeze": False,
        "global_risk_daily_loss_pct": 3.0,
        "global_risk_weekly_loss_pct": 6.0,
        "global_risk_session_loss_pct": 2.0,
        "global_risk_drawdown_stop_pct": 10.0,
        "global_risk_max_open_risk_pct": 5.0,
        "global_risk_max_total_volume": 3.0,
        "global_risk_max_currency_exposure_lots": 1.5,
        "global_risk_margin_brake_pct": 35.0,
        "global_risk_margin_stop_pct": 55.0,
        "global_risk_block_missing_stop": True,
        "global_risk_freeze_on_critical_anomaly": True,
        "global_risk_consecutive_loss_limit": 3,
        "global_risk_loss_cooldown_min": 60.0,
        "global_risk_min_multiplier": 0.25,
        "global_risk_history_days": 14,
        "global_risk_cache_sec": 0.0,
        "portfolio_intelligence_multiplier": 0.8,
        "position_sizing": "fixed_lot",
        "fixed_lot": 0.10,
    }
    base.update(changes)
    return base


def closed_trade(pnl: float, seconds_ago: int = 0):
    return {
        "symbol": "EURUSD", "cmd": 0, "volume": 0.10,
        "profit": pnl, "commission": 0, "storage": 0,
        "close_time": int((time.time() - seconds_ago) * 1000),
        "customComment": "TI-V9 SMC M15 LONG Q80",
    }


class DeploymentPolicyTests(unittest.TestCase):
    def test_permission_ladder_and_broker_suffix_resolution(self):
        cfg = settings(deployment_matrix={
            deployment_key("SMART_MONEY", "EURUSD", "M15"): "DEMO",
            deployment_key("LUIZA", "GOLD", "H1"): "REAL",
        })
        demo = deployment_permission(cfg, "SMART_MONEY", "EURUSD.demo", "M15", "demo")
        self.assertEqual(demo.deployment_mode, "DEMO")
        self.assertTrue(demo.shadow_allowed)
        self.assertTrue(demo.broker_new_risk_allowed)
        real_blocked = deployment_permission(cfg, "SMART_MONEY", "EURUSD.demo", "M15", "real")
        self.assertFalse(real_blocked.broker_new_risk_allowed)
        real = deployment_permission(cfg, "LUIZA", "GOLD", "H1", "real")
        self.assertTrue(real.broker_new_risk_allowed)

    def test_off_shadow_and_invalid_matrix_are_safe(self):
        cfg = settings(deployment_matrix={deployment_key("SMART_MONEY", "EURUSD", "M5"): "OFF"})
        off = deployment_permission(cfg, "SMART_MONEY", "EURUSD", "M5", "demo")
        self.assertFalse(off.analysis_allowed)
        self.assertFalse(off.shadow_allowed)
        self.assertFalse(off.broker_new_risk_allowed)
        default = deployment_permission(cfg, "SMART_MONEY", "EURUSD", "H1", "demo")
        self.assertEqual(default.deployment_mode, "SHADOW")
        self.assertFalse(default.broker_new_risk_allowed)
        self.assertEqual(sanitize_matrix({"bad": "REAL", "A|B|C": "invalid"}), {"A|B|C": "SHADOW"})

    def test_v10_2_settings_migrate_to_shadow_default(self):
        migrated = _coerce({"settings_schema_version": 10, "watchlist": ["EURUSD"]})
        self.assertEqual(migrated["settings_schema_version"], 15)
        self.assertEqual(deployment_mode(migrated, "SMART_MONEY", "EURUSD", "M15"), "SHADOW")

    def test_rows_cover_enabled_strategy_symbol_timeframe_matrix(self):
        cfg = settings(
            enabled_strategies=["SMART_MONEY", "LUIZA"],
            strategy_timeframes={"SMART_MONEY": ["M15", "H1"], "LUIZA": ["M5"]},
            analysis_timeframes=["M15"],
        )
        rows = deployment_rows(cfg)
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(row["mode"] == "SHADOW" for row in rows))


class GlobalRiskKernelTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.kernel = GlobalRiskKernel()
        self.kernel.reset_session(10000.0)

    def evaluate(self, cfg=None, audit=None):
        return self.kernel.evaluate(cfg or settings(), self.client, audit or FakeAudit(), force=True)

    def test_clean_account_allows_new_risk(self):
        decision = self.evaluate()
        self.assertEqual(decision.decision, "ALLOW")
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.risk_multiplier, 1.0)
        self.assertEqual(self.client.trade_commands, 0)

    def test_daily_loss_near_limit_reduces_and_never_increases_sizing(self):
        self.client.history = [closed_trade(-250.0)]
        decision = self.evaluate()
        self.assertEqual(decision.decision, "REDUCE")
        self.assertGreater(decision.risk_multiplier, 0)
        self.assertLessEqual(decision.risk_multiplier, 0.5)
        effective = apply_global_risk_decision(settings(), decision)
        self.assertLess(effective["fixed_lot"], 0.10)
        self.assertLessEqual(effective["portfolio_intelligence_multiplier"], 0.8)
        self.assertAlmostEqual(effective["fixed_lot"], 0.10 * effective["combined_execution_risk_multiplier"])

    def test_daily_loss_limit_and_manual_freeze_block(self):
        self.client.history = [closed_trade(-350.0)]
        loss = self.evaluate()
        self.assertEqual(loss.decision, "BLOCK")
        self.assertIn("Daily loss", loss.reason)
        frozen = self.evaluate(settings(global_risk_manual_freeze=True))
        self.assertEqual(frozen.decision, "BLOCK")
        self.assertIn("Manual FREEZE", frozen.reason)

    def test_missing_stop_and_currency_concentration_block(self):
        self.client.open_trades = [{
            "symbol": "EURUSD", "cmd": 0, "volume": 2.0,
            "open_price": 1.10, "sl": 0, "customComment": "MANUAL",
        }]
        decision = self.evaluate()
        self.assertEqual(decision.decision, "BLOCK")
        self.assertIn("no measurable stop", decision.reason)
        self.assertIn("Largest currency exposure", decision.reason)

    def test_critical_reconciliation_anomaly_blocks(self):
        audit = FakeAudit([{"run_id": "RC-1", "severity": "CRITICAL", "issue_type": "LOST_ORDER_ACK"}])
        decision = self.evaluate(audit=audit)
        self.assertEqual(decision.decision, "BLOCK")
        self.assertIn("LOST_ORDER_ACK", decision.reason)

    def test_consecutive_loss_cooldown_blocks(self):
        self.client.history = [closed_trade(-10.0, seconds_ago=index * 10) for index in range(3)]
        decision = self.evaluate()
        self.assertEqual(decision.decision, "BLOCK")
        self.assertIn("consecutive losses", decision.reason)

    def test_ui_exposes_matrix_freeze_and_risk_limits(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        ui = (root / "pro_ui.py").read_text(encoding="utf-8")
        self.assertIn('VERSION = "10.4.4"', ui)
        self.assertIn("def _build_strategy_control", ui)
        self.assertIn("ЗАБЛОКИРОВАТЬ НОВЫЙ РИСК", ui)
        self.assertIn("Сохранить матрицу", ui)
        self.assertIn("def _save_global_risk_limits", ui)

    def test_risk_module_has_no_execution_call(self):
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "global_risk.py").read_text(encoding="utf-8")
        self.assertNotIn("trade_transaction", source)

    def test_fractional_global_limits_are_declared_as_float_settings(self):
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
        float_block = source.split("float_keys = {", 1)[1].split("for k, v in self.setting_vars.items()", 1)[0]
        for key in (
            "global_risk_min_multiplier", "global_risk_daily_loss_pct",
            "global_risk_max_total_volume", "global_risk_cache_sec",
        ):
            self.assertIn(f'"{key}"', float_block)

    def test_manual_freeze_updates_persistent_state_contract(self):
        from headless_controller import HeadlessController, StateVar

        controller = object.__new__(HeadlessController)
        controller.s = {"global_risk_manual_freeze": False}
        controller.bool_vars = {"global_risk_manual_freeze": StateVar(False)}
        controller.global_risk_kernel = GlobalRiskKernel()
        controller.disarm_autotrade = lambda silent=True: None
        with patch("headless_controller.legacy.save_settings") as save:
            HeadlessController.set_global_risk_freeze(controller, True)
        self.assertTrue(controller.s["global_risk_manual_freeze"])
        self.assertTrue(controller.bool_vars["global_risk_manual_freeze"].get())
        save.assert_called_once_with(controller.s)


if __name__ == "__main__":
    unittest.main()
