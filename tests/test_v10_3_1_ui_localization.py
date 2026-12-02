import unittest
from pathlib import Path

from settings import DEFAULT, _coerce
from trading import TradingGuardError, enforce_operator_min_volume
from ui_localization import NAV_ITEMS_RU, THEME_NAMES_RU, setting_help, setting_title


ROOT = Path(__file__).resolve().parents[1]


class UiLocalizationSettingsTests(unittest.TestCase):
    def test_schema_migrates_ui_preferences_safely(self):
        migrated = _coerce({"settings_schema_version": 11, "ui_theme": "invalid", "simple_min_lot": "0.02"})
        self.assertEqual(migrated["settings_schema_version"], 15)
        self.assertEqual(migrated["ui_theme"], "BLACK")
        self.assertTrue(migrated["sidebar_expanded"])
        self.assertEqual(migrated["simple_min_lot"], 0.02)

    def test_all_requested_themes_exist(self):
        self.assertEqual(set(THEME_NAMES_RU), {"WHITE", "GREEN", "YELLOW", "BLACK"})
        self.assertEqual(set(THEME_NAMES_RU.values()), {"Белая", "Зелёная", "Жёлтая", "Чёрная"})

    def test_all_settings_have_russian_presentation_and_help(self):
        for key, value in DEFAULT.items():
            self.assertNotIn("_", setting_title(key), key)
            self.assertGreater(len(setting_help(key, value)), 20, key)

    def test_navigation_is_russian_and_strategy_control_fits_expanded_menu(self):
        labels = dict(NAV_ITEMS_RU)
        self.assertEqual(labels["Settings"], "Настройки")
        self.assertEqual(labels["Strategy Control"], "Управление стратегиями")

    def test_dynamic_volume_floor_blocks_instead_of_rounding_up(self):
        self.assertEqual(enforce_operator_min_volume(0.02, {"simple_min_lot": 0.01}), 0.02)
        with self.assertRaises(TradingGuardError) as caught:
            enforce_operator_min_volume(0.01, {"simple_min_lot": 0.02})
        self.assertIn("не увеличивает лот", str(caught.exception))

    def test_volume_floor_is_used_by_all_execution_engines(self):
        for name in ("trading.py", "grid_martingale.py", "herman_recovery.py", "luiza_strategy.py"):
            source = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("enforce_operator_min_volume", source, name)

    def test_qt_ui_exposes_requested_controls(self):
        source = (ROOT / "pro_ui.py").read_text(encoding="utf-8")
        for contract in (
            "_toggle_sidebar", "_interface_settings", "simple_strategy_checks",
            "simple_min_lot", "THEME_NAMES_RU", "setting_help", "Свернуть меню",
        ):
            self.assertIn(contract, source)

    def test_simple_fixed_lot_is_applied_to_directional_grid_and_hare(self):
        source = (ROOT / "pro_ui.py").read_text(encoding="utf-8")
        for contract in (
            'self.controller.s["fixed_lot"] = minimum_lot',
            'self.controller.s["grid_base_lot"] = minimum_lot',
            'self.controller.s["hare_base_lot"] = minimum_lot',
        ):
            self.assertIn(contract, source)
        self.assertNotIn('self.controller.s["luiza_lot_per_unit"] = minimum_lot', source)


if __name__ == "__main__":
    unittest.main()
