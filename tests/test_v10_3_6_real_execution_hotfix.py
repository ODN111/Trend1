from __future__ import annotations

import unittest
from pathlib import Path

from deployment_policy import (
    deployment_key,
    deployment_scope_summary,
    set_deployment_scope_mode,
)

ROOT = Path(__file__).resolve().parents[1]


def cfg(**updates):
    base = {
        "deployment_matrix_enabled": True,
        "deployment_default_mode": "SHADOW",
        "deployment_matrix": {},
        "enabled_strategies": ["SMART_MONEY", "LUIZA"],
        "autotrade_symbols": ["EURUSD", "GOLD"],
        "analysis_timeframes": ["M15", "H1"],
        "strategy_timeframes": {
            "SMART_MONEY": ["M15", "H1"],
            "LUIZA": ["M15", "H1"],
        },
    }
    base.update(updates)
    return base


class RealExecutionHotfixTests(unittest.TestCase):
    def test_default_shadow_scope_has_zero_real_execution_rows(self):
        summary = deployment_scope_summary(cfg(), "real")
        self.assertEqual(summary["total"], 8)
        self.assertEqual(summary["executable"], 0)
        self.assertEqual(summary["modes"], {"SHADOW": 8})

    def test_prepare_real_promotes_only_selected_auto_scope(self):
        settings = cfg()
        matrix, changed, total = set_deployment_scope_mode(
            settings, "REAL", strategies=["LUIZA"], symbols=["GOLD"]
        )
        self.assertEqual(total, 2)
        self.assertEqual(changed, 2)
        self.assertEqual(matrix[deployment_key("LUIZA", "GOLD", "M15")], "REAL")
        self.assertEqual(matrix[deployment_key("LUIZA", "GOLD", "H1")], "REAL")
        self.assertNotIn(deployment_key("SMART_MONEY", "EURUSD", "M15"), matrix)
        promoted = cfg(deployment_matrix=matrix)
        summary = deployment_scope_summary(promoted, "real", strategies=["LUIZA"], symbols=["GOLD"])
        self.assertEqual(summary["executable"], 2)

    def test_demo_and_real_permissions_remain_distinct(self):
        settings = cfg(deployment_matrix={
            deployment_key("SMART_MONEY", "EURUSD", "M15"): "DEMO",
            deployment_key("SMART_MONEY", "EURUSD", "H1"): "REAL",
        })
        demo = deployment_scope_summary(settings, "demo", strategies=["SMART_MONEY"], symbols=["EURUSD"])
        real = deployment_scope_summary(settings, "real", strategies=["SMART_MONEY"], symbols=["EURUSD"])
        self.assertEqual(demo["executable"], 2)
        self.assertEqual(real["executable"], 1)


    def test_start_auto_refuses_false_real_arm_when_scope_is_shadow_only(self):
        import app as app_module

        class Var:
            def __init__(self, value): self.value = value
            def get(self): return self.value
            def set(self, value): self.value = value

        class Dummy:
            pass

        dummy = Dummy()
        dummy.connected = True
        dummy._connection_degraded = False
        dummy.connected_mode = "real"
        dummy.mode = Var("real")
        dummy.s = cfg(
            autotrade_enabled=True,
            enabled_strategies=["SMART_MONEY"],
            autotrade_symbols=["EURUSD"],
            strategy_timeframes={"SMART_MONEY": ["M15"]},
            deployment_matrix={},
        )
        dummy._enabled_strategies = lambda: ["SMART_MONEY"]
        dummy._active_strategy = lambda: "SMART_MONEY"
        dummy.autotrade_armed = False
        dummy.real_armed = False
        warnings = []
        original_warning = app_module.messagebox.showwarning
        try:
            app_module.messagebox.showwarning = lambda title, message, **kwargs: warnings.append((title, message))
            app_module.App.arm_autotrade(dummy)
        finally:
            app_module.messagebox.showwarning = original_warning
        self.assertFalse(dummy.autotrade_armed)
        self.assertFalse(dummy.real_armed)
        self.assertTrue(warnings)
        self.assertIn("ни одна выбранная строка", warnings[0][1])

    def test_start_auto_can_arm_real_after_scope_is_explicitly_real(self):
        import app as app_module

        class Var:
            def __init__(self, value): self.value = value
            def get(self): return self.value
            def set(self, value): self.value = value

        class Label:
            def __init__(self): self.last = {}
            def config(self, **kwargs): self.last.update(kwargs)

        class Dummy:
            pass

        key = deployment_key("SMART_MONEY", "EURUSD", "M15")
        dummy = Dummy()
        dummy.connected = True
        dummy._connection_degraded = False
        dummy.connected_mode = "real"
        dummy.mode = Var("real")
        dummy.s = cfg(
            autotrade_enabled=True,
            enabled_strategies=["SMART_MONEY"],
            autotrade_symbols=["EURUSD"],
            strategy_timeframes={"SMART_MONEY": ["M15"]},
            deployment_matrix={key: "REAL"},
        )
        dummy._enabled_strategies = lambda: ["SMART_MONEY"]
        dummy._active_strategy = lambda: "SMART_MONEY"
        dummy.autotrade_armed = False
        dummy.real_armed = False
        dummy.trade_state_lbl = Label()
        dummy._show_event = lambda event: None
        dummy.monitor_var = Var(False)
        dummy._schedule_monitor = lambda immediate=False: None
        original_warning = app_module.messagebox.showwarning
        original_yesno = app_module.messagebox.askyesno
        original_string = app_module.simpledialog.askstring
        try:
            app_module.messagebox.showwarning = lambda *args, **kwargs: None
            app_module.messagebox.askyesno = lambda *args, **kwargs: True
            app_module.simpledialog.askstring = lambda *args, **kwargs: "REAL"
            app_module.App.arm_autotrade(dummy)
        finally:
            app_module.messagebox.showwarning = original_warning
            app_module.messagebox.askyesno = original_yesno
            app_module.simpledialog.askstring = original_string
        self.assertTrue(dummy.autotrade_armed)
        self.assertTrue(dummy.real_armed)
        self.assertIn("AUTO REAL", dummy.trade_state_lbl.last.get("text", ""))

    def test_ui_exposes_explicit_prepare_real_and_arm_preflight(self):
        ui = (ROOT / "pro_ui.py").read_text(encoding="utf-8")
        app = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn("Подготовить выбранное к REAL", ui)
        self.assertIn("def _prepare_selected_real_execution", ui)
        self.assertIn("deployment_scope_summary", app)
        self.assertIn("ни одна выбранная строка не разрешает", app)


if __name__ == "__main__":
    unittest.main()
