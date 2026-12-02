from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class Mark2ProV10UIContractTests(unittest.TestCase):
    def test_pyside_terminal_entrypoint_is_present(self):
        source = (ROOT / "pro_ui.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        classes = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
        functions = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
        self.assertIn("ProWindow", classes)
        self.assertIn("CandleChart", classes)
        self.assertIn("launch", functions)

    def test_terminal_contains_existing_v9_sections(self):
        source = (ROOT / "pro_ui.py").read_text(encoding="utf-8")
        for section in (
            "Dashboard", "Charts", "Signals", "Positions", "Portfolio",
            "Strategies", "Market Scan", "Research Lab", "Backtest Lab",
            "Logs", "Settings",
        ):
            self.assertIn(section, source)

    def test_release_has_no_disallowed_feature_panels(self):
        source = (ROOT / "pro_ui.py").read_text(encoding="utf-8").upper()
        self.assertNotIn("AI DECISION CENTER", source)
        self.assertNotIn("TELEGRAM", source)
        self.assertNotIn("CLOUD SERVICE", source)

    def test_main_and_dependency_target_v10_ui(self):
        main = (ROOT / "main.py").read_text(encoding="utf-8")
        requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("from pro_ui import launch", main)
        self.assertIn("PySide6-Essentials", requirements)

    def test_authorization_hotfix_guards_ui_callbacks(self):
        source = (ROOT / "pro_ui.py").read_text(encoding="utf-8")
        self.assertIn('VERSION = "10.4.4"', source)
        self.assertIn("_install_qt_dialog_bridge", source)
        self.assertIn("def safe_sync", source)
        self.assertIn('show_runtime_error("controller-event-pump"', source)
        self.assertIn('write_event("xAPI authorization requested"', source)

    def test_qt_is_the_only_native_gui_event_loop(self):
        source = (ROOT / "pro_ui.py").read_text(encoding="utf-8")
        headless = (ROOT / "headless_controller.py").read_text(encoding="utf-8")
        self.assertIn("return HeadlessController()", source)
        self.assertNotIn("controller = LegacyApp()", source)
        self.assertNotIn("controller.update()", source)
        self.assertIn("Do not call legacy.App.__init__", headless)
        self.assertIn("class CallbackScheduler", headless)

    def test_runtime_guard_writes_persistent_diagnostic(self):
        import runtime_guard

        old_dir, old_log = runtime_guard.APP_DIR, runtime_guard.CRASH_LOG
        try:
            with tempfile.TemporaryDirectory() as directory:
                runtime_guard.APP_DIR = Path(directory)
                runtime_guard.CRASH_LOG = Path(directory) / "crash.log"
                path = runtime_guard.write_crash("authorization-test", RuntimeError("test failure"))
                text = path.read_text(encoding="utf-8")
                self.assertIn("authorization-test", text)
                self.assertIn("RuntimeError: test failure", text)
        finally:
            runtime_guard.APP_DIR, runtime_guard.CRASH_LOG = old_dir, old_log


if __name__ == "__main__":
    unittest.main()
