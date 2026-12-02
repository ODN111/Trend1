from __future__ import annotations

import tempfile
import unittest
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

from analytics_log import AnalyticsJournal
from audit_engine import ForensicAudit
from forensic_filters import history_period
from settings import _coerce


ROOT = Path(__file__).resolve().parents[1]


def ms(iso_value: str) -> int:
    return int(datetime.fromisoformat(iso_value).replace(tzinfo=timezone.utc).timestamp() * 1000)


def trade(order: int, close_time: str, comment: str, profit: float = 10.0) -> dict:
    close_ms = ms(close_time)
    return {
        "order": order, "position": order + 1000, "order2": 0,
        "symbol": "EURUSD", "cmd": 0, "volume": 0.10,
        "open_price": 1.10, "close_price": 1.11,
        "open_time": close_ms - 60000, "close_time": close_ms,
        "profit": profit, "commission": -1.0, "storage": 0.0,
        "sl": 1.09, "tp": 1.12, "customComment": comment,
    }


class HistoryExcelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.analytics = AnalyticsJournal(self.root / "audit.sqlite3")
        self.audit = ForensicAudit(self.analytics)

    def tearDown(self):
        self.temp.cleanup()

    def test_period_end_date_is_inclusive_via_next_midnight(self):
        period = history_period({
            "audit_history_date_from": "2026-08-10",
            "audit_history_date_to": "2026-08-12",
            "audit_terminal_trades_only": True,
        })
        self.assertEqual(period["start_utc"], "2026-08-10T00:00:00+00:00")
        self.assertEqual(period["end_utc"], "2026-08-13T00:00:00+00:00")
        self.assertTrue(period["terminal_only"])

    def test_settings_migrate_dates_and_filter_without_touching_trading(self):
        migrated = _coerce({
            "settings_schema_version": 12,
            "audit_history_date_from": "2026-09-10",
            "audit_history_date_to": "2026-09-01",
            "audit_terminal_trades_only": False,
            "autotrade_enabled": True,
        })
        self.assertEqual(migrated["settings_schema_version"], 15)
        self.assertEqual(migrated["audit_history_date_from"], "2026-09-01")
        self.assertEqual(migrated["audit_history_date_to"], "2026-09-10")
        self.assertFalse(migrated["audit_terminal_trades_only"])
        self.assertTrue(migrated["autotrade_enabled"])

    def test_broker_history_filters_dates_and_terminal_origin(self):
        self.analytics.upsert_broker_trades([
            trade(1, "2026-08-10T23:59:59", "TI-V10 SMC M15 LONG", 11),
            trade(2, "2026-08-11T12:00:00", "MANUAL", 21),
            trade(3, "2026-08-12T00:00:00", "TI-HARE10 EURUSD", 31),
        ], robot_only=False)
        start = ms("2026-08-10T00:00:00")
        end = ms("2026-08-12T00:00:00")
        robot = self.analytics.closed_broker_trades(50, start_ms=start, end_ms=end, terminal_only=True)
        all_rows = self.analytics.closed_broker_trades(50, start_ms=start, end_ms=end, terminal_only=False)
        self.assertEqual([row["order_no"] for row in robot], [1])
        self.assertEqual({row["order_no"] for row in all_rows}, {1, 2})

    def test_dashboard_respects_period_and_external_trade_switch(self):
        self.analytics.upsert_broker_trades([
            trade(10, "2026-08-11T12:00:00", "TI-LUIZA10 EURUSD", 11),
            trade(11, "2026-08-11T13:00:00", "MANUAL", 21),
            trade(12, "2026-08-20T12:00:00", "TI-HARE10 EURUSD", 99),
        ], robot_only=False)
        kwargs = dict(
            start_utc="2026-08-11T00:00:00+00:00", end_utc="2026-08-12T00:00:00+00:00",
            start_ms=ms("2026-08-11T00:00:00"), end_ms=ms("2026-08-12T00:00:00"),
        )
        terminal = self.audit.dashboard(**kwargs, terminal_only=True)
        all_rows = self.audit.dashboard(**kwargs, terminal_only=False)
        self.assertEqual(terminal["closed_real"], 1)
        self.assertEqual(all_rows["closed_real"], 2)
        self.assertAlmostEqual(terminal["real_net_profit"], 10.0)
        self.assertAlmostEqual(all_rows["real_net_profit"], 30.0)

    def test_detailed_xlsx_has_all_sheets_formulas_and_redaction(self):
        self.analytics.upsert_broker_trades([
            trade(20, "2026-08-11T12:00:00", "TI-V10 SMC M15 LONG", 16),
            trade(21, "2026-08-11T13:00:00", "MANUAL", 100),
        ], robot_only=False)
        with self.analytics._lock, self.analytics.connection() as con:
            con.execute(
                """INSERT INTO trade_episodes(
                    episode_id,signal_key,detected_utc,updated_utc,strategy,symbol,timeframe,side,
                    entry_reason,signal_json,pie_decision,pie_reason,global_risk_decision,
                    settings_hash,settings_json,algorithms_hash,algorithms_json,shadow_status,
                    shadow_r_multiple,real_order,real_position,real_status,real_profit
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    "EP-TEST", "SIG-TEST", "2026-08-11T10:00:00+00:00", "2026-08-11T12:00:00+00:00",
                    "SMART_MONEY", "EURUSD", "M15", "LONG", "SMC test", "{}", "BLOCK", "PIE limit",
                    "ALLOW", "SET-HASH", '{"password":"hidden","risk":1}', "ALG-HASH",
                    '[{"package_id":"smc.test","name":"SMC","version":"1.2"}]', "CLOSED", 1.5,
                    20, 1020, "CLOSED", 15.0,
                ),
            )
            con.commit()
        output = self.root / "report.xlsx"
        meta = self.analytics.export_forensic_excel(
            output,
            start_utc="2026-08-11T00:00:00+00:00", end_utc="2026-08-12T00:00:00+00:00",
            start_ms=ms("2026-08-11T00:00:00"), end_ms=ms("2026-08-12T00:00:00"),
            date_from="2026-08-11", date_to="2026-08-11", terminal_only=True,
            settings_snapshot={"password": "do-not-export", "mode": "demo"},
            active_algorithms=[], version="MARK 2 PRO v10.3.4",
        )
        self.assertEqual(meta["real_trades"], 1)
        self.assertEqual(meta["shadow_episodes"], 1)
        with zipfile.ZipFile(output) as archive:
            self.assertIsNone(archive.testzip())
            workbook = archive.read("xl/workbook.xml").decode("utf-8")
            all_xml = "\n".join(
                archive.read(name).decode("utf-8") for name in archive.namelist() if name.endswith(".xml")
            )
        for sheet in (
            "Сводка", "REAL сделки", "SHADOW эпизоды", "Сигналы и риск", "Блокировки",
            "Заявки", "Сверка", "Настройки", "Алгоритмы",
        ):
            self.assertIn(sheet, workbook)
        self.assertIn("SUM('REAL сделки'!N4:N4)", all_xml)
        self.assertIn("***REDACTED***", all_xml)
        self.assertNotIn("do-not-export", all_xml)
        self.assertNotIn("hidden", all_xml)

    def test_qt_exposes_date_terminal_filter_and_excel_action(self):
        source = (ROOT / "pro_ui.py").read_text(encoding="utf-8")
        for contract in (
            "self.audit_date_from", "self.audit_date_to", "self.audit_terminal_only",
            "Только сделки MARK 2", "Выгрузить Excel", "_export_forensic_excel",
        ):
            self.assertIn(contract, source)


if __name__ == "__main__":
    unittest.main()
