"""MARK 2 PRO v10.4.4-HF1 PySide6 presentation layer.

The controller remains authoritative for market access, strategy execution,
risk checks, persistence and background workers.  A
headless state adapter removes the legacy Tk window/event loop, leaving Qt as
the only native GUI runtime.
"""

from __future__ import annotations

import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from PySide6 import QtCore, QtGui, QtWidgets

from app import ROOT
from headless_controller import HeadlessController
from runtime_guard import CRASH_LOG, install_exception_hooks, write_crash, write_event
from settings import VALID_STRATEGIES, save_settings as persist_settings
from mtf_engine import SUPPORTED_MTF
from xapi_client import PERIODS
from deployment_policy import (
    DEPLOYMENT_MODES, deployment_key, deployment_rows, sanitize_matrix,
    set_deployment_scope_mode, deployment_scope_summary,
)
from execution_readiness import readiness_key, readiness_summary
from multi_account import MAX_SECONDARY_ACCOUNTS, sanitize_profile
from forensic_filters import history_period
from license_ui import ensure_activated
from ui_localization import (
    NAV_ITEMS_RU,
    PAGE_TITLES_RU,
    SIZING_NAMES_RU,
    STRATEGY_NAMES_RU,
    THEME_NAMES_RU,
    setting_help,
    setting_title,
)


VERSION = "10.4.4-HF1"


SETTING_CHOICES_RU = {
    "ui_theme": [("Белая", "WHITE"), ("Зелёная", "GREEN"), ("Жёлтая", "YELLOW"), ("Чёрная", "BLACK")],
    "mode": [("Демо", "demo"), ("Реальный счёт", "real")],
    "active_strategy": [(STRATEGY_NAMES_RU.get(value, value), value) for value in VALID_STRATEGIES],
    "deployment_default_mode": [(value, value) for value in DEPLOYMENT_MODES],
    "mtf_mode": [("Независимо", "INDEPENDENT"), ("Подтверждение", "CONFIRMATION"), ("Фильтр тренда", "TREND_FILTER")],
    "recovery_multi_tf_policy": [("Лучший сигнал", "BEST_SIGNAL")],
    "simple_profile": [(value, value) for value in ("Консервативный", "Умеренный", "Агрессивный")],
    "simple_horizon": [(value, value) for value in ("Краткосрочный", "Универсальный", "Среднесрочный", "Все таймфреймы")],
    "simple_risk_level": [(value, value) for value in ("Низкий", "Средний", "Высокий")],
    "genome_base_strategy": [(STRATEGY_NAMES_RU.get(value, value), value) for value in VALID_STRATEGIES],
    "genome_luiza_style": [("Автоматически", "AUTO"), ("Агрессивный", "AGGRESSIVE"), ("Нейтральный", "NEUTRAL"), ("Медленный", "SLOW")],
    "grid_profile": [("Консервативный", "CONSERVATIVE"), ("Умеренный", "MODERATE"), ("Агрессивный", "AGGRESSIVE"), ("Пользовательский", "CUSTOM")],
    "grid_spacing_mode": [("По ATR", "ATR"), ("По Fibonacci", "FIBONACCI")],
    "hare_profile": [(value, value) for value in ("Luiza Slow", "Luiza Neutral", "Luiza Agressive")],
    "hare_entry_model": [("Автоматически", "AUTO"), ("Bollinger", "BOLLINGER"), ("Фракталы", "FRACTAL"), ("Smart Money", "SMART_MONEY"), ("Гибрид", "HYBRID")],
    "hare_spacing_mode": [("По ATR", "ATR"), ("По Fibonacci", "FIBONACCI")],
    "hare_volume_mode": [("Линейный", "LINEAR"), ("Ограниченная прогрессия", "PROGRESSIVE")],
    "luiza_profile": [("Медленный", "SLOW"), ("Нейтральный", "NEUTRAL"), ("Агрессивный", "AGGRESSIVE"), ("Пользовательский", "CUSTOM")],
    "luiza_entry_model": [("Автоматически", "AUTO"), ("Bollinger", "BOLLINGER"), ("Фракталы", "FRACTAL"), ("Smart Money", "SMART_MONEY"), ("Гибрид", "HYBRID")],
    "luiza_spacing_mode": [("По ATR", "ATR"), ("По Fibonacci", "FIBONACCI"), ("В пунктах", "POINTS")],
    "luiza_volume_mode": [("Линейный", "LINEAR"), ("Ограниченная прогрессия", "PROGRESSIVE")],
    "luiza_capital_source": [("Equity", "EQUITY"), ("Balance", "BALANCE"), ("Фиксированный капитал", "FIXED")],
    "risk_allocation_mode": [("Поровну", "equal"), ("По весам стратегий", "weights")],
    "position_sizing": [("От депозитного риск-бюджета", "deposit_auto"), ("Процент от Equity", "risk_pct"), ("Фиксированный lot", "fixed_lot")],
    "macro_period": [(name, minutes) for name, minutes in PERIODS.items()],
    "context_period": [(name, minutes) for name, minutes in PERIODS.items()],
    "execution_period": [(name, minutes) for name, minutes in PERIODS.items()],
}

STRUCTURED_SETTING_ROUTES = {
    "strategy_timeframes": "Используйте вкладку «Таймфреймы».",
    "deployment_matrix": "Используйте «Управление стратегиями -> Матрица запуска».",
    "strategy_risk_weights": "Используйте простой режим или специализированные настройки портфеля.",
}

BG = "#050a13"
SIDEBAR = "#07101e"
PANEL = "#0a1322"
PANEL_2 = "#0d1728"
BORDER = "#18243a"
BORDER_BRIGHT = "#214a78"
TEXT = "#f3f7ff"
MUTED = "#8390a6"
BLUE = "#2684ff"
BLUE_2 = "#0d5fd1"
GREEN = "#12d76e"
RED = "#ff4358"
AMBER = "#ffb21a"
PURPLE = "#c150ff"


THEME_PALETTES = {
    "BLACK": {
        "BG": "#050a13", "SIDEBAR": "#07101e", "PANEL": "#0a1322", "PANEL_2": "#0d1728",
        "BORDER": "#18243a", "BORDER_BRIGHT": "#214a78", "TEXT": "#f3f7ff", "MUTED": "#8390a6",
        "BLUE": "#2684ff", "BLUE_2": "#0d5fd1", "GREEN": "#12d76e", "RED": "#ff4358",
        "AMBER": "#ffb21a", "PURPLE": "#c150ff",
    },
    "WHITE": {
        "BG": "#f2f5f9", "SIDEBAR": "#ffffff", "PANEL": "#ffffff", "PANEL_2": "#f8fafc",
        "BORDER": "#d7dee8", "BORDER_BRIGHT": "#86a8d4", "TEXT": "#172033", "MUTED": "#64748b",
        "BLUE": "#2563eb", "BLUE_2": "#1d4ed8", "GREEN": "#168a4a", "RED": "#cf3046",
        "AMBER": "#a96500", "PURPLE": "#7c3aed",
    },
    "GREEN": {
        "BG": "#06110c", "SIDEBAR": "#07170f", "PANEL": "#0b1d14", "PANEL_2": "#0e261a",
        "BORDER": "#1b3b2a", "BORDER_BRIGHT": "#2d7650", "TEXT": "#effcf4", "MUTED": "#8eb6a0",
        "BLUE": "#20c875", "BLUE_2": "#11884d", "GREEN": "#31e98b", "RED": "#ff5266",
        "AMBER": "#e9bd42", "PURPLE": "#b875ff",
    },
    "YELLOW": {
        "BG": "#151006", "SIDEBAR": "#1b1407", "PANEL": "#211909", "PANEL_2": "#2b210c",
        "BORDER": "#4b3914", "BORDER_BRIGHT": "#8a681b", "TEXT": "#fff9e8", "MUTED": "#c0ad7d",
        "BLUE": "#f2c230", "BLUE_2": "#b17e08", "GREEN": "#46d889", "RED": "#ff5365",
        "AMBER": "#ffd34d", "PURPLE": "#d996ff",
    },
}


def apply_theme_palette(theme_key: str) -> str:
    """Switch module drawing colours and return the matching application QSS."""
    global BG, SIDEBAR, PANEL, PANEL_2, BORDER, BORDER_BRIGHT, TEXT, MUTED
    global BLUE, BLUE_2, GREEN, RED, AMBER, PURPLE
    key = str(theme_key or "BLACK").upper()
    palette = THEME_PALETTES.get(key, THEME_PALETTES["BLACK"])
    BG = palette["BG"]; SIDEBAR = palette["SIDEBAR"]; PANEL = palette["PANEL"]; PANEL_2 = palette["PANEL_2"]
    BORDER = palette["BORDER"]; BORDER_BRIGHT = palette["BORDER_BRIGHT"]
    TEXT = palette["TEXT"]; MUTED = palette["MUTED"]; BLUE = palette["BLUE"]; BLUE_2 = palette["BLUE_2"]
    GREEN = palette["GREEN"]; RED = palette["RED"]; AMBER = palette["AMBER"]; PURPLE = palette["PURPLE"]
    style = APP_STYLE
    baseline = THEME_PALETTES["BLACK"]
    for name in baseline:
        style = style.replace(baseline[name], palette[name])
    if key == "WHITE":
        white_replacements = {
            "#101b2d": "#eef2f7", "#14233a": "#e4ebf4", "#0b1525": "#dce5ef",
            "#a9b4c7": "#526175", "#0d1b30": "#e9eff7", "#0d2850": "#dbeafe",
            "#62a9ff": "#1d4ed8", "#091321": "#f8fafc", "#153c70": "#bfdbfe",
            "#cbd5e5": "#334155", "#36516f": "#94a3b8", "#0b1626": "#f5f7fa",
            "#121f32": "#e2e8f0", "#123966": "#bfdbfe", "#0d1829": "#edf2f7",
            "#101d2e": "#e5eaf1", "#263851": "#aeb9c7", "#101c2d": "#e2e8f0",
            "#0b1524": "#edf2f7", "#102139": "#ffffff", "white": "#172033",
            "#dce6f7": "#26364a", "#12223a": "#ffffff", "#31567e": "#86a8d4",
        }
        for old, new in white_replacements.items():
            style = style.replace(old, new)
    return style


APP_STYLE = f"""
* {{
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 12px;
    color: {TEXT};
}}
QMainWindow, QDialog, QWidget#Root {{ background: {BG}; }}
QWidget#Sidebar {{ background: {SIDEBAR}; border-right: 1px solid {BORDER}; }}
QWidget#TopBar {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
QFrame#Panel, QFrame#MetricCard {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 9px;
}}
QFrame#Panel:hover, QFrame#MetricCard:hover {{ border-color: {BORDER_BRIGHT}; }}
QLabel#Brand {{ font-size: 18px; font-weight: 800; letter-spacing: 1px; }}
QLabel#BrandVersion {{ color: {BLUE}; font-size: 11px; font-weight: 700; }}
QLabel#PageTitle {{ font-size: 18px; font-weight: 700; }}
QLabel#PanelTitle {{ color: #dce6f7; font-size: 11px; font-weight: 700; letter-spacing: .5px; }}
QLabel#MetricTitle {{ color: {MUTED}; font-size: 10px; font-weight: 600; }}
QLabel#MetricValue {{ font-size: 18px; font-weight: 700; }}
QLabel#Muted {{ color: {MUTED}; }}
QLabel#Section {{ color: {BLUE}; font-size: 13px; font-weight: 700; }}
QLabel#SignalBuy {{ color: {GREEN}; font-size: 25px; font-weight: 800; }}
QLabel#SignalSell {{ color: {RED}; font-size: 25px; font-weight: 800; }}
QLabel#SignalWait {{ color: {MUTED}; font-size: 25px; font-weight: 800; }}
QPushButton {{
    background: #101b2d;
    border: 1px solid {BORDER};
    border-radius: 6px;
    min-height: 30px;
    padding: 0 12px;
    font-weight: 600;
}}
QPushButton:hover {{ background: #14233a; border-color: #31567e; }}
QPushButton:pressed {{ background: #0b1525; }}
QPushButton#Primary {{ background: {BLUE_2}; border-color: {BLUE}; }}
QPushButton#Primary:hover {{ background: {BLUE}; }}
QPushButton#Start {{ background: #063d25; border-color: #087943; color: #eafff3; }}
QPushButton#Start:hover {{ background: #07532f; }}
QPushButton#Stop {{ background: #3f111a; border-color: #8e2939; color: #fff2f4; }}
QPushButton#Stop:hover {{ background: #561722; }}
QPushButton#Nav {{
    background: transparent;
    border: 0;
    border-radius: 6px;
    color: #a9b4c7;
    min-height: 38px;
    padding: 0 11px;
    text-align: left;
    font-weight: 500;
}}
QPushButton#Nav:hover {{ background: #0d1b30; color: white; }}
QPushButton#Nav:checked {{ background: #0d2850; color: #62a9ff; font-weight: 700; }}
QPushButton#Tf {{ min-width: 34px; max-width: 46px; padding: 0 5px; }}
QPushButton#Tf:checked {{ background: #113c77; border-color: {BLUE}; color: white; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{
    background: #091321;
    border: 1px solid {BORDER};
    border-radius: 5px;
    min-height: 29px;
    padding: 0 8px;
    selection-background-color: {BLUE_2};
}}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {BLUE}; }}
QComboBox::drop-down {{ border: 0; width: 23px; }}
QComboBox QAbstractItemView {{ background: {PANEL_2}; border: 1px solid {BORDER_BRIGHT}; selection-background-color: #153c70; }}
QCheckBox {{ spacing: 7px; color: #cbd5e5; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #36516f; border-radius: 3px; background: #091321; }}
QCheckBox::indicator:checked {{ background: {BLUE}; border-color: {BLUE}; }}
QTableWidget, QTreeWidget {{
    background: {PANEL};
    alternate-background-color: #0b1626;
    border: 1px solid {BORDER};
    border-radius: 7px;
    gridline-color: #121f32;
    selection-background-color: #123966;
    selection-color: white;
}}
QHeaderView::section {{
    background: #0d1829;
    color: {MUTED};
    border: 0;
    border-bottom: 1px solid {BORDER};
    padding: 7px 8px;
    font-size: 10px;
    font-weight: 700;
}}
QTableWidget::item {{ padding: 5px 7px; border-bottom: 1px solid #101d2e; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #263851; border-radius: 4px; min-height: 28px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #263851; border-radius: 4px; min-width: 28px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QProgressBar {{ background: #101c2d; border: 0; border-radius: 3px; height: 6px; text-align: center; }}
QProgressBar::chunk {{ background: {BLUE}; border-radius: 3px; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 7px; top: -1px; }}
QTabBar::tab {{ background: #0b1524; color: {MUTED}; padding: 9px 14px; border: 1px solid {BORDER}; }}
QTabBar::tab:selected {{ background: #102139; color: white; border-bottom-color: #102139; }}
QSplitter::handle {{ background: transparent; width: 6px; height: 6px; }}
QToolTip {{ background: #12223a; color: white; border: 1px solid #31567e; padding: 5px; }}
"""


def _text(value: Any, fallback: str = "—") -> str:
    if value is None:
        return fallback
    value = str(value).strip()
    return value or fallback


def _tk_value(var: Any, fallback: Any = None) -> Any:
    try:
        return var.get()
    except Exception:
        return fallback


def _tree_rows(tree: Any, limit: int | None = None) -> list[list[str]]:
    if tree is None:
        return []
    rows: list[list[str]] = []
    try:
        children = list(tree.get_children())
        if limit is not None:
            children = children[:limit]
        for item_id in children:
            values = tree.item(item_id, "values")
            rows.append([_text(v, "") for v in values])
    except Exception:
        return []
    return rows


def _tree_headers(tree: Any) -> list[str]:
    try:
        columns = list(tree["columns"])
        return [_text(tree.heading(col).get("text"), str(col)) for col in columns]
    except Exception:
        return []


def _parse_number(text: str, original: Any) -> Any:
    if isinstance(original, bool):
        return text.strip().lower() in {"1", "true", "yes", "on", "да"}
    if isinstance(original, int) and not isinstance(original, bool):
        return int(float(text.replace(",", ".")))
    if isinstance(original, float):
        return float(text.replace(",", "."))
    if isinstance(original, (list, dict)):
        return json.loads(text)
    return text


class Panel(QtWidgets.QFrame):
    def __init__(self, title: str = "", parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Panel")
        self.layout_box = QtWidgets.QVBoxLayout(self)
        self.layout_box.setContentsMargins(13, 11, 13, 12)
        self.layout_box.setSpacing(9)
        if title:
            label = QtWidgets.QLabel(title.upper())
            label.setObjectName("PanelTitle")
            self.layout_box.addWidget(label)


class MultiChoiceEditor(QtWidgets.QToolButton):
    def __init__(self, choices: Sequence[tuple[str, str]], selected: Sequence[Any] = ()):
        super().__init__()
        self.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._menu = QtWidgets.QMenu(self)
        self.setMenu(self._menu)
        self._actions: dict[str, QtGui.QAction] = {}
        for label, value in choices:
            action = self._menu.addAction(str(label))
            action.setCheckable(True)
            action.toggled.connect(self._refresh_text)
            self._actions[str(value)] = action
        self._menu.addSeparator()
        select_all = self._menu.addAction("Выбрать все")
        select_all.triggered.connect(lambda: self.set_value(list(self._actions)))
        clear = self._menu.addAction("Снять все")
        clear.triggered.connect(lambda: self.set_value([]))
        self.set_value(selected)

    def value(self) -> list[str]:
        return [value for value, action in self._actions.items() if action.isChecked()]

    def set_value(self, values: Sequence[Any]):
        selected = {str(value) for value in (values or ())}
        for value, action in self._actions.items():
            action.blockSignals(True)
            action.setChecked(value in selected)
            action.blockSignals(False)
        self._refresh_text()

    def _refresh_text(self, *_args):
        selected = self.value()
        if not selected:
            self.setText("Ничего не выбрано")
        elif len(selected) <= 3:
            labels = [self._actions[value].text() for value in selected]
            self.setText(", ".join(labels))
        else:
            self.setText(f"Выбрано: {len(selected)}")


class StructuredReadOnlyEditor(QtWidgets.QLineEdit):
    def __init__(self, value: Any, route: str):
        super().__init__()
        self._value = value
        self.setReadOnly(True)
        self.setText(route)

    def value(self) -> Any:
        return self._value

    def set_value(self, value: Any):
        self._value = value


class MetricCard(QtWidgets.QFrame):
    def __init__(self, title: str, value: str = "—", accent: str | None = None):
        super().__init__()
        self.setObjectName("MetricCard")
        self.setMinimumHeight(82)
        box = QtWidgets.QVBoxLayout(self)
        box.setContentsMargins(13, 10, 13, 10)
        box.setSpacing(2)
        title_label = QtWidgets.QLabel(title.upper())
        title_label.setObjectName("MetricTitle")
        self.value_label = QtWidgets.QLabel(value)
        self.value_label.setObjectName("MetricValue")
        self.detail_label = QtWidgets.QLabel(" ")
        self.detail_label.setObjectName("Muted")
        self.detail_label.setStyleSheet("font-size: 10px;")
        self.bar = QtWidgets.QFrame()
        self.bar.setFixedHeight(2)
        self.bar.setStyleSheet(f"background: {accent or BLUE}; border: 0; border-radius: 1px;")
        box.addWidget(title_label)
        box.addWidget(self.value_label)
        box.addWidget(self.detail_label)
        box.addWidget(self.bar)

    def set_value(self, value: str, detail: str = "", color: str | None = None):
        self.value_label.setText(_text(value))
        self.detail_label.setText(detail or " ")
        self.value_label.setStyleSheet(f"color: {color};" if color else "")


class CandleChart(QtWidgets.QWidget):
    """Qt renderer for the controller's existing Candle/Signal objects."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(520, 330)
        self.candles: list[Any] = []
        self.signals: list[Any] = []
        self.levels: dict[str, float] = {}
        self.symbol = "EURUSD"
        self.timeframe = "M15"
        self.bias = "RANGE"
        self.regime = ""
        self.max_bars = 130
        self._paint_error_reported = False
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_OpaquePaintEvent)

    def set_market_data(
        self,
        candles: Sequence[Any],
        signals: Sequence[Any],
        symbol: str,
        timeframe: str,
        bias: str,
        regime: str,
        levels: dict[str, float] | None = None,
        max_bars: int = 130,
    ):
        self.candles = list(candles or [])
        self.signals = list(signals or [])
        self.symbol = symbol
        self.timeframe = timeframe
        self.bias = bias
        self.regime = regime
        self.levels = dict(levels or {})
        self.max_bars = max(50, int(max_bars))
        self.update()

    @staticmethod
    def _qcolor(color: str, alpha: int = 255) -> QtGui.QColor:
        value = QtGui.QColor(color)
        value.setAlpha(alpha)
        return value

    def paintEvent(self, _event: QtGui.QPaintEvent):
        painter = QtGui.QPainter(self)
        try:
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            self._paint_chart(painter)
        except Exception as exc:
            if not self._paint_error_reported:
                write_crash("qt-chart-paint", exc)
                self._paint_error_reported = True
            try:
                painter.fillRect(self.rect(), self._qcolor(PANEL_2))
                painter.setPen(self._qcolor(RED))
                painter.drawText(
                    self.rect(),
                    QtCore.Qt.AlignmentFlag.AlignCenter,
                    f"Ошибка отображения графика · журнал: {CRASH_LOG}",
                )
            except Exception:
                pass
        finally:
            if painter.isActive():
                painter.end()

    def _paint_chart(self, painter: QtGui.QPainter):
        painter.fillRect(self.rect(), self._qcolor(PANEL_2))
        w, h = self.width(), self.height()
        left, right, top, bottom = 20.0, max(200.0, w - 72.0), 52.0, max(120.0, h - 34.0)

        painter.setFont(QtGui.QFont("Segoe UI", 10, QtGui.QFont.Weight.DemiBold))
        painter.setPen(self._qcolor(TEXT))
        painter.drawText(QtCore.QPointF(left, 22), f"{self.symbol}  ·  {self.timeframe}")
        bias_color = GREEN if self.bias == "BULLISH" else RED if self.bias == "BEARISH" else AMBER
        painter.setFont(QtGui.QFont("Segoe UI", 8, QtGui.QFont.Weight.DemiBold))
        painter.setPen(self._qcolor(bias_color))
        painter.drawText(QtCore.QPointF(left, 41), f"MTF {self.bias}  ·  {self.regime or 'NORMAL'}")

        if not self.candles:
            painter.setPen(self._qcolor(MUTED))
            painter.setFont(QtGui.QFont("Segoe UI", 11))
            painter.drawText(self.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, "Подключитесь к xAPI или используйте учебный пример")
            return

        capacity = max(50, int((right - left) / 5.2))
        bars = min(len(self.candles), self.max_bars, capacity)
        candles = self.candles[-bars:]
        base_idx = len(self.candles) - len(candles)
        low = min(float(c.low) for c in candles)
        high = max(float(c.high) for c in candles)
        pad = (high - low) * .08 or max(abs(high) * .001, 1e-5)
        low -= pad
        high += pad

        def price_y(price: float) -> float:
            return top + (high - float(price)) / max(1e-12, high - low) * (bottom - top)

        grid_pen = QtGui.QPen(self._qcolor(BORDER))
        grid_pen.setWidthF(.8)
        painter.setPen(grid_pen)
        painter.setFont(QtGui.QFont("Segoe UI", 7))
        for i in range(6):
            y = top + (bottom - top) * i / 5
            painter.drawLine(QtCore.QPointF(left, y), QtCore.QPointF(right, y))
            price = high - (high - low) * i / 5
            decimals = 5 if abs(price) < 100 else 2
            painter.setPen(self._qcolor(MUTED))
            painter.drawText(QtCore.QPointF(right + 6, y + 3), f"{price:.{decimals}f}")
            painter.setPen(grid_pen)
        for i in range(7):
            x = left + (right - left) * i / 6
            painter.drawLine(QtCore.QPointF(x, top), QtCore.QPointF(x, bottom))

        dx = (right - left) / max(1, len(candles))
        body = max(2.0, min(7.0, dx * .64))

        def x_at(global_index: int) -> float:
            return left + (global_index - base_idx + .5) * dx

        for name, raw in self.levels.items():
            try:
                level = float(raw)
            except (TypeError, ValueError):
                continue
            if not low <= level <= high:
                continue
            y = price_y(level)
            col = BLUE if str(name).startswith("PD") else AMBER
            pen = QtGui.QPen(self._qcolor(col, 170))
            pen.setStyle(QtCore.Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawLine(QtCore.QPointF(left, y), QtCore.QPointF(right, y))
            painter.drawText(QtCore.QPointF(left + 4, y - 4), str(name))

        for signal in self.signals[-6:]:
            if int(getattr(signal, "entry_idx", -1)) < base_idx:
                continue
            side = str(getattr(signal, "side", "")).upper()
            col = GREEN if side == "LONG" else RED
            x = x_at(int(signal.entry_idx))
            y = price_y(float(signal.entry))
            polygon = (
                QtGui.QPolygonF([QtCore.QPointF(x, y - 10), QtCore.QPointF(x - 7, y + 5), QtCore.QPointF(x + 7, y + 5)])
                if side == "LONG"
                else QtGui.QPolygonF([QtCore.QPointF(x, y + 10), QtCore.QPointF(x - 7, y - 5), QtCore.QPointF(x + 7, y - 5)])
            )
            painter.setBrush(self._qcolor(col))
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.drawPolygon(polygon)
            painter.setPen(self._qcolor(col))
            painter.drawText(QtCore.QPointF(x + 10, y + 3), f"{side} {getattr(signal, 'grade', '')} {getattr(signal, 'quality_pct', '')}%")
            for price, label, line_color in (
                (getattr(signal, "stop", None), "SL", RED),
                (getattr(signal, "target", None), "TP", GREEN),
            ):
                if price is None or not low <= float(price) <= high:
                    continue
                line_y = price_y(float(price))
                pen = QtGui.QPen(self._qcolor(line_color, 185))
                pen.setStyle(QtCore.Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.drawLine(QtCore.QPointF(x, line_y), QtCore.QPointF(right, line_y))
                painter.drawText(QtCore.QPointF(right - 50, line_y - 4), label)

        for idx, candle in enumerate(candles):
            x = left + (idx + .5) * dx
            y_open = price_y(candle.open)
            y_close = price_y(candle.close)
            y_high = price_y(candle.high)
            y_low = price_y(candle.low)
            col = GREEN if float(candle.close) >= float(candle.open) else RED
            painter.setPen(QtGui.QPen(self._qcolor(col), 1.0))
            painter.drawLine(QtCore.QPointF(x, y_high), QtCore.QPointF(x, y_low))
            painter.fillRect(QtCore.QRectF(x - body / 2, min(y_open, y_close), body, max(1.4, abs(y_close - y_open))), self._qcolor(col))

        painter.setPen(self._qcolor(MUTED))
        painter.setFont(QtGui.QFont("Segoe UI", 7))
        label_count = 5 if w < 950 else 7
        for i in range(label_count):
            idx = min(len(candles) - 1, int(i * (len(candles) - 1) / max(1, label_count - 1)))
            moment = QtCore.QDateTime.fromMSecsSinceEpoch(int(candles[idx].time_ms))
            painter.drawText(QtCore.QPointF(left + (idx + .5) * dx - 22, bottom + 18), moment.toString("dd.MM HH:mm"))


class DataTable(QtWidgets.QTableWidget):
    def __init__(self, headers: Sequence[str] = ()):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(list(headers))
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.verticalHeader().setVisible(False)
        self.horizontalHeader().setStretchLastSection(True)
        self.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.setShowGrid(False)

    def replace(self, headers: Sequence[str], rows: Sequence[Sequence[Any]], max_rows: int | None = None):
        headers = list(headers)
        rows = list(rows[:max_rows] if max_rows else rows)
        self.setUpdatesEnabled(False)
        self.clear()
        self.setColumnCount(len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            for col_index in range(len(headers)):
                value = _text(row[col_index] if col_index < len(row) else "", "")
                item = QtWidgets.QTableWidgetItem(value)
                upper = value.upper()
                if upper in {"LONG", "BUY", "ACCEPTED", "ACTIVE", "SAFE", "BULLISH"} or value.startswith("+"):
                    item.setForeground(QtGui.QColor(GREEN))
                elif upper in {"SHORT", "SELL", "REJECTED", "BLOCK", "BEARISH", "ERROR", "ERR"} or value.startswith("-"):
                    item.setForeground(QtGui.QColor(RED))
                elif "WATCH" in upper or "HEURISTIC" in upper:
                    item.setForeground(QtGui.QColor(AMBER))
                self.setItem(row_index, col_index, item)
        self.horizontalHeader().setStretchLastSection(True)
        self.setUpdatesEnabled(True)


class DonutChart(QtWidgets.QWidget):
    """Dependency-free Qt donut used by the forensic dashboard."""

    def __init__(self, title: str):
        super().__init__()
        self.title = title
        self.segments: list[tuple[str, float, str, str]] = []
        self.center_text = "—"
        self.empty_text = "Нет данных"
        self.setMinimumHeight(190)

    def set_data(
        self,
        segments: Sequence[tuple[str, float, str, str]],
        center_text: str,
        empty_text: str = "Нет данных",
    ):
        self.segments = [(str(a), float(b), str(c), str(d)) for a, b, c, d in segments if abs(float(b)) > 1e-12]
        self.center_text = str(center_text)
        self.empty_text = str(empty_text)
        self.update()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QtGui.QColor(PANEL))
        painter.setPen(QtGui.QColor(TEXT))
        painter.setFont(QtGui.QFont("Segoe UI", 10, QtGui.QFont.Weight.DemiBold))
        painter.drawText(14, 22, self.title)
        size = min(self.height() - 56, self.width() * 0.40, 145)
        rect = QtCore.QRectF(18, 38, size, size)
        total = sum(abs(v) for _label, v, _color, _display in self.segments)
        if total <= 1e-12:
            painter.setPen(QtGui.QPen(QtGui.QColor(BORDER_BRIGHT), 18))
            painter.drawEllipse(rect.adjusted(9, 9, -9, -9))
        else:
            start = 90 * 16
            for _label, value, color, _display in self.segments:
                span = -int(round(abs(value) / total * 360 * 16))
                painter.setPen(QtGui.QPen(QtGui.QColor(color), 18, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.FlatCap))
                painter.drawArc(rect.adjusted(9, 9, -9, -9), start, span)
                start += span
        painter.setPen(QtGui.QColor(TEXT))
        painter.setFont(QtGui.QFont("Segoe UI", 12, QtGui.QFont.Weight.Bold))
        painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, self.center_text)
        x = int(rect.right() + 24)
        y = 53
        painter.setFont(QtGui.QFont("Segoe UI", 9))
        if not self.segments:
            painter.setPen(QtGui.QColor(MUTED))
            empty_rect = QtCore.QRectF(x, 49, max(120, self.width() - x - 14), max(48, self.height() - 64))
            painter.drawText(empty_rect, QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.TextFlag.TextWordWrap, self.empty_text)
        for label, _value, color, display in self.segments[:7]:
            painter.setBrush(QtGui.QColor(color)); painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.drawEllipse(QtCore.QRectF(x, y - 8, 9, 9))
            painter.setPen(QtGui.QColor(MUTED))
            painter.drawText(x + 16, y, f"{label}: {display}")
            y += 21


class EpisodeReplayChart(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.episode: dict[str, Any] = {}
        self.quotes: list[dict[str, Any]] = []
        self.index = 0
        self.setMinimumHeight(310)

    def set_episode(self, payload: Mapping[str, Any]):
        self.episode = dict(payload.get("episode") or {})
        self.quotes = list(payload.get("quotes") or [])
        self.index = 0
        self.update()

    def set_index(self, index: int):
        self.index = max(0, min(int(index), max(0, len(self.quotes) - 1)))
        self.update()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QtGui.QColor(PANEL_2))
        left, top, right, bottom = 52, 24, self.width() - 18, self.height() - 35
        painter.setPen(QtGui.QPen(QtGui.QColor(BORDER), 1))
        for i in range(5):
            y = top + i * (bottom - top) / 4
            painter.drawLine(left, int(y), right, int(y))
        rows = self.quotes[: self.index + 1]
        prices = [(_float_ui(r.get("bid")) + _float_ui(r.get("ask"))) / 2 for r in rows]
        levels = [_float_ui(self.episode.get(k)) for k in ("shadow_entry_price", "stop", "target")]
        scale_values = [p for p in prices + levels if p > 0]
        if not scale_values:
            painter.setPen(QtGui.QColor(MUTED)); painter.drawText(self.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, "Нет сохранённых котировок")
            return
        lo, hi = min(scale_values), max(scale_values)
        pad = max((hi - lo) * .12, abs(hi) * 1e-5, 1e-7); lo -= pad; hi += pad
        def py(value: float) -> float:
            return bottom - (value - lo) / max(1e-12, hi - lo) * (bottom - top)
        for name, value, color in (("ENTRY", levels[0], BLUE), ("SL", levels[1], RED), ("TP", levels[2], GREEN)):
            if value <= 0: continue
            y = py(value); painter.setPen(QtGui.QPen(QtGui.QColor(color), 1, QtCore.Qt.PenStyle.DashLine))
            painter.drawLine(left, int(y), right, int(y)); painter.drawText(right - 72, int(y - 4), f"{name} {value:.6g}")
        if len(prices) >= 2:
            path = QtGui.QPainterPath(); path.moveTo(left, py(prices[0]))
            for i, price in enumerate(prices[1:], 1):
                x = left + i * (right - left) / max(1, len(self.quotes) - 1)
                path.lineTo(x, py(price))
            painter.setPen(QtGui.QPen(QtGui.QColor(AMBER), 2)); painter.drawPath(path)
        elif prices:
            painter.setPen(QtGui.QPen(QtGui.QColor(AMBER), 6)); painter.drawPoint(QtCore.QPointF(left, py(prices[0])))


def _float_ui(value: Any) -> float:
    try:
        return float(value or 0)
    except Exception:
        return 0.0


class EpisodeReplayDialog(QtWidgets.QDialog):
    def __init__(self, payload: Mapping[str, Any], parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self.payload = dict(payload)
        self.episode = dict(payload.get("episode") or {})
        self.quotes = list(payload.get("quotes") or [])
        self.setWindowTitle(f"Воспроизведение {self.episode.get('episode_id','')}")
        self.resize(980, 640)
        box = QtWidgets.QVBoxLayout(self)
        title = QtWidgets.QLabel(
            f"{self.episode.get('strategy','')} · {self.episode.get('symbol','')} · {self.episode.get('timeframe','')} · {self.episode.get('side','')}"
        )
        title.setObjectName("PageTitle"); box.addWidget(title)
        self.stage = QtWidgets.QLabel(""); self.stage.setWordWrap(True); self.stage.setObjectName("Muted"); box.addWidget(self.stage)
        self.chart = EpisodeReplayChart(); self.chart.set_episode(payload); box.addWidget(self.chart, 1)
        controls = QtWidgets.QHBoxLayout()
        self.play = QtWidgets.QPushButton("▶ Воспроизвести"); self.play.setObjectName("Primary")
        self.slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal); self.slider.setRange(0, max(0, len(self.quotes) - 1))
        self.counter = QtWidgets.QLabel(f"0 / {len(self.quotes)}")
        controls.addWidget(self.play); controls.addWidget(self.slider, 1); controls.addWidget(self.counter); box.addLayout(controls)
        self.timer = QtCore.QTimer(self); self.timer.setInterval(300)
        self.timer.timeout.connect(self._step); self.play.clicked.connect(self._toggle); self.slider.valueChanged.connect(self._seek)
        self._seek(0)

    def _toggle(self):
        if self.timer.isActive():
            self.timer.stop(); self.play.setText("▶ Воспроизвести")
        else:
            if self.slider.value() >= self.slider.maximum(): self.slider.setValue(0)
            self.timer.start(); self.play.setText("Ⅱ Пауза")

    def _step(self):
        if self.slider.value() >= self.slider.maximum():
            self.timer.stop(); self.play.setText("▶ Повторить"); return
        self.slider.setValue(self.slider.value() + 1)

    def _seek(self, value: int):
        self.chart.set_index(value)
        self.counter.setText(f"{value + 1 if self.quotes else 0} / {len(self.quotes)}")
        quote = self.quotes[value] if self.quotes and value < len(self.quotes) else {}
        self.stage.setText(
            f"Сигнал → PIE {self.episode.get('pie_decision','—')} ({self.episode.get('pie_reason','')}) → "
            f"Shadow {self.episode.get('shadow_status','—')} → Real {self.episode.get('real_status','—')}\n"
            f"UTC {quote.get('utc','—')} · Bid {_float_ui(quote.get('bid')):.6g} · Ask {_float_ui(quote.get('ask')):.6g} · "
            f"MAE {_float_ui(self.episode.get('shadow_mae')):.6g} · MFE {_float_ui(self.episode.get('shadow_mfe')):.6g}"
        )


class ConnectionDialog(QtWidgets.QDialog):
    def __init__(self, controller: HeadlessController, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("xAPI connection")
        self.setMinimumWidth(470)
        layout = QtWidgets.QVBoxLayout(self)
        title = QtWidgets.QLabel("XAPI CONNECTION")
        title.setObjectName("PageTitle")
        subtitle = QtWidgets.QLabel("Учетные данные используются текущей сессией и не сохраняются.")
        subtitle.setObjectName("Muted")
        layout.addWidget(title)
        layout.addWidget(subtitle)
        form = QtWidgets.QFormLayout()
        self.mode = QtWidgets.QComboBox()
        self.mode.addItems(["demo", "real"])
        self.mode.setCurrentText(_tk_value(controller.mode, "demo"))
        self.url = QtWidgets.QLineEdit(_tk_value(controller.url, ""))
        self.user = QtWidgets.QLineEdit(_tk_value(controller.user, ""))
        self.password = QtWidgets.QLineEdit()
        self.password.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        form.addRow("Режим", self.mode)
        form.addRow("URL", self.url)
        form.addRow("User ID", self.user)
        form.addRow("Пароль", self.password)
        layout.addLayout(form)
        warning = QtWidgets.QLabel("REAL автоторговля по-прежнему требует отдельного подтверждения после каждого запуска.")
        warning.setWordWrap(True)
        warning.setStyleSheet(f"color: {AMBER};")
        layout.addWidget(warning)
        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch(1)
        cancel = QtWidgets.QPushButton("Отмена")
        connect = QtWidgets.QPushButton("Подключить")
        connect.setObjectName("Primary")
        cancel.clicked.connect(self.reject)
        connect.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(connect)
        layout.addLayout(buttons)
        self.mode.currentTextChanged.connect(self._mode_changed)

    def _mode_changed(self, value: str):
        default = self.controller.s.get("demo_url" if value == "demo" else "real_url", "")
        self.url.setText(str(default))

    def apply(self):
        self.controller.mode.set(self.mode.currentText())
        self.controller.url.set(self.url.text().strip())
        self.controller.user.set(self.user.text().strip())
        self.controller.password.set(self.password.text())
        self.controller.connect_api()


class _AccountTaskSignals(QtCore.QObject):
    finished = QtCore.Signal(object)
    error = QtCore.Signal(str)


class _AccountTask(QtCore.QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.signals = _AccountTaskSignals()

    @QtCore.Slot()
    def run(self):
        try:
            self.signals.finished.emit(self.fn())
        except Exception as exc:
            self.signals.error.emit(str(exc))


class MultiAccountDialog(QtWidgets.QDialog):
    """Runtime manager for secondary A2..A4 xAPI sessions.

    Credentials live only in the dialog/process memory.  Non-secret routing
    profiles are stored in MARK settings.
    """
    def __init__(self, controller: HeadlessController, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("MARK Multi-Account")
        self.setMinimumSize(820, 650)
        self._thread_pool = QtCore.QThreadPool.globalInstance()
        self._editors: dict[int, dict[str, Any]] = {}

        layout = QtWidgets.QVBoxLayout(self)
        title = QtWidgets.QLabel("MULTI-ACCOUNT · ALPHA")
        title.setObjectName("PageTitle")
        info = QtWidgets.QLabel(
            "MAIN остаётся источником market-data и анализа. A2–A4 имеют отдельные xAPI-сессии, "
            "PIE, GRK, execution journal и reconciliation. Пароли/User ID не сохраняются. "
            "Для Alpha используйте счета одного провайдера/сопоставимые спецификации инструментов."
        )
        info.setWordWrap(True)
        info.setObjectName("Muted")
        layout.addWidget(title)
        layout.addWidget(info)

        tabs = QtWidgets.QTabWidget()
        layout.addWidget(tabs, 1)
        profiles = self.controller.s.get("multi_account_profiles", [])
        by_slot = {int(p.get("slot", 0)): p for p in profiles if isinstance(p, dict)}
        for slot in range(1, MAX_SECONDARY_ACCOUNTS + 1):
            profile = sanitize_profile(by_slot.get(slot), slot)
            tab = QtWidgets.QWidget()
            tabs.addTab(tab, f"A{slot + 1} · {profile['label']}")
            self._build_slot(tab, slot, profile)

        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch(1)
        close = QtWidgets.QPushButton("Закрыть")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(750)
        self.timer.timeout.connect(self._refresh_status)
        self.timer.start()
        self._refresh_status()

    def _build_slot(self, parent: QtWidgets.QWidget, slot: int, profile: Mapping[str, Any]):
        outer = QtWidgets.QVBoxLayout(parent)
        form = QtWidgets.QFormLayout()
        label = QtWidgets.QLineEdit(str(profile.get("label", f"ACCOUNT {slot+1}")))
        mode = QtWidgets.QComboBox(); mode.addItems(["demo", "real"]); mode.setCurrentText(str(profile.get("mode", "demo")))
        url = QtWidgets.QLineEdit(str(profile.get("url", "")))
        user = QtWidgets.QLineEdit()
        password = QtWidgets.QLineEdit(); password.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        ceiling = QtWidgets.QComboBox(); ceiling.addItems(["OFF", "DEMO", "REAL"]); ceiling.setCurrentText(str(profile.get("execution_ceiling", "DEMO")))
        risk = QtWidgets.QSpinBox(); risk.setRange(5, 100); risk.setSuffix(" % от базового риска"); risk.setValue(int(round(float(profile.get("risk_multiplier", 1.0))*100)))
        symbols = QtWidgets.QLineEdit(", ".join(profile.get("symbols", [])))
        strategies = QtWidgets.QListWidget(); strategies.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.MultiSelection); strategies.setMaximumHeight(125)
        selected = set(profile.get("enabled_strategies", []))
        for st in VALID_STRATEGIES:
            item = QtWidgets.QListWidgetItem(STRATEGY_NAMES_RU.get(st, st)); item.setData(QtCore.Qt.ItemDataRole.UserRole, st)
            strategies.addItem(item); item.setSelected(st in selected)
        form.addRow("Название", label); form.addRow("Режим", mode); form.addRow("URL", url)
        form.addRow("User ID", user); form.addRow("Пароль", password); form.addRow("Execution ceiling", ceiling)
        form.addRow("Риск счёта", risk); form.addRow("AUTO-инструменты", symbols); form.addRow("Стратегии", strategies)
        outer.addLayout(form)
        status = QtWidgets.QLabel("OFFLINE"); status.setWordWrap(True); status.setStyleSheet(f"color: {MUTED}; padding: 7px;")
        outer.addWidget(status)
        row = QtWidgets.QHBoxLayout()
        connect = QtWidgets.QPushButton("Подключить"); connect.setObjectName("Primary")
        disconnect = QtWidgets.QPushButton("Отключить")
        arm = QtWidgets.QPushButton("START AUTO")
        stop = QtWidgets.QPushButton("STOP AUTO")
        reconcile = QtWidgets.QPushButton("Сверка")
        save = QtWidgets.QPushButton("Сохранить профиль")
        row.addWidget(connect); row.addWidget(disconnect); row.addWidget(arm); row.addWidget(stop); row.addWidget(reconcile); row.addWidget(save)
        outer.addLayout(row); outer.addStretch(1)
        ed = {"label":label,"mode":mode,"url":url,"user":user,"password":password,"ceiling":ceiling,"risk":risk,"symbols":symbols,"strategies":strategies,"status":status,"connect":connect,"disconnect":disconnect,"arm":arm,"stop":stop,"reconcile":reconcile}
        self._editors[slot] = ed
        mode.currentTextChanged.connect(lambda value, sl=slot: self._mode_changed(sl, value))
        connect.clicked.connect(lambda _=False, sl=slot: self._connect(sl))
        disconnect.clicked.connect(lambda _=False, sl=slot: self._disconnect(sl))
        arm.clicked.connect(lambda _=False, sl=slot: self._arm(sl))
        stop.clicked.connect(lambda _=False, sl=slot: self._stop(sl))
        reconcile.clicked.connect(lambda _=False, sl=slot: self._reconcile(sl))
        save.clicked.connect(lambda _=False, sl=slot: self._save_profile(sl, show_message=True))

    def _profile(self, slot: int) -> dict[str, Any]:
        ed = self._editors[slot]
        strategies = [i.data(QtCore.Qt.ItemDataRole.UserRole) for i in ed["strategies"].selectedItems()]
        symbols = [x.strip().upper() for x in ed["symbols"].text().split(",") if x.strip()]
        return sanitize_profile({
            "slot":slot, "label":ed["label"].text().strip(), "mode":ed["mode"].currentText(),
            "url":ed["url"].text().strip(), "enabled_strategies":strategies, "symbols":symbols,
            "risk_multiplier":ed["risk"].value()/100.0, "execution_ceiling":ed["ceiling"].currentText(), "enabled":True,
        }, slot)

    def _save_profile(self, slot: int, show_message: bool = False) -> dict[str, Any]:
        profile = self._profile(slot)
        rows = list(self.controller.s.get("multi_account_profiles", []))
        by_slot = {int(p.get("slot",0)):dict(p) for p in rows if isinstance(p,dict)}
        by_slot[slot] = profile
        self.controller.s["multi_account_profiles"] = [sanitize_profile(by_slot.get(i), i) for i in range(1, MAX_SECONDARY_ACCOUNTS+1)]
        persist_settings(self.controller.s)
        if show_message:
            QtWidgets.QMessageBox.information(self, "Multi-Account", "Профиль сохранён. Credentials не сохранены.")
        return profile

    def _run(self, fn, done=None, error=None):
        task = _AccountTask(fn)
        if error is None:
            task.signals.error.connect(lambda msg: QtWidgets.QMessageBox.critical(self, "Multi-Account", msg))
        else:
            task.signals.error.connect(error)
        if done is not None:
            task.signals.finished.connect(done)
        self._thread_pool.start(task)

    def _connect(self, slot: int):
        profile = self._save_profile(slot)
        ed = self._editors[slot]
        user = ed["user"].text().strip(); password = ed["password"].text()
        if not user or not password:
            QtWidgets.QMessageBox.warning(self, "Multi-Account", "Введите User ID и пароль."); return
        ed["status"].setText("CONNECTING…")
        ed["connect"].setEnabled(False)
        self._run(lambda: self.controller.multi_accounts.connect(slot, profile, user, password),
                  lambda _result, sl=slot: self._connect_done(sl),
                  lambda msg, sl=slot: self._connect_error(sl, msg))

    def _connect_done(self, slot: int):
        ed = self._editors[slot]
        ed["password"].clear()
        ed["connect"].setEnabled(True)
        try:
            self.controller._schedule_heartbeat()
        except Exception:
            pass
        self._refresh_status()

    def _connect_error(self, slot: int, message: str):
        ed = self._editors[slot]; ed["connect"].setEnabled(True); ed["status"].setText("CONNECTION ERROR")
        QtWidgets.QMessageBox.critical(self, "Multi-Account", message)

    def _disconnect(self, slot: int):
        self.controller.multi_accounts.disconnect(slot); self._refresh_status()

    def _arm(self, slot: int):
        ctx = self.controller.multi_accounts.get(slot)
        if ctx is None or not ctx.connected:
            QtWidgets.QMessageBox.warning(self, "Multi-Account", "Сначала подключите счёт."); return
        confirmed = False
        if ctx.mode == "real":
            required = f"{ctx.account_id} REAL"
            text, ok = QtWidgets.QInputDialog.getText(self, "REAL Multi-Account", f"Введите {required} для включения REAL AUTO:")
            if not ok or text != required:
                QtWidgets.QMessageBox.warning(self, "Multi-Account", "REAL подтверждение не выполнено."); return
            confirmed = True
            if QtWidgets.QMessageBox.question(self, "REAL Multi-Account", f"Разрешить REAL AUTO для {ctx.account_id} · {ctx.label}?") != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        else:
            if QtWidgets.QMessageBox.question(self, "DEMO Multi-Account", f"Включить DEMO AUTO для {ctx.account_id} · {ctx.label}?") != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        self.controller.multi_accounts.arm(slot, real_confirmed=confirmed); self._refresh_status()

    def _stop(self, slot: int):
        self.controller.multi_accounts.disarm(slot); self._refresh_status()

    def _reconcile(self, slot: int):
        ctx = self.controller.multi_accounts.get(slot)
        if ctx is None or not ctx.connected:
            QtWidgets.QMessageBox.warning(self, "Multi-Account", "Сначала подключите счёт."); return
        self._run(lambda: self.controller.multi_accounts.reconcile(slot, history_days=90),
                  lambda result: QtWidgets.QMessageBox.information(self, "Reconciliation", f"{result.get('account')} · matched {result.get('matched',0)} · issues {result.get('issues',0)}"))

    def _mode_changed(self, slot: int, value: str):
        ed = self._editors[slot]
        key = "demo_url" if value == "demo" else "real_url"
        ed["url"].setText(str(self.controller.s.get(key, "")))
        if value == "demo" and ed["ceiling"].currentText() == "REAL": ed["ceiling"].setCurrentText("DEMO")

    def _refresh_status(self):
        for slot, ed in self._editors.items():
            ctx = self.controller.multi_accounts.get(slot)
            if ctx is None or not ctx.connected:
                ed["status"].setText("OFFLINE · profile ready")
                ed["status"].setStyleSheet(f"color: {MUTED}; padding: 7px;")
                ed["disconnect"].setEnabled(False); ed["arm"].setEnabled(False); ed["stop"].setEnabled(False); ed["reconcile"].setEnabled(False)
                continue
            state = "WAITING / RECONNECTING" if ctx.degraded else "ARMED" if ctx.armed else "CONNECTED"
            ed["status"].setText(f"{ctx.account_id} · {state} · {ctx.mode.upper()} · Equity {ctx.equity:,.2f} {ctx.currency} · Free {ctx.free_margin:,.2f} · Risk {ctx.risk_multiplier:.0%} · {ctx.execution_ceiling}" + (f"\n{ctx.last_error}" if ctx.last_error else ""))
            ed["status"].setStyleSheet(f"color: {RED if ctx.degraded else GREEN if ctx.armed else BLUE}; padding: 7px;")
            ed["disconnect"].setEnabled(True); ed["arm"].setEnabled(not ctx.armed); ed["stop"].setEnabled(ctx.armed); ed["reconcile"].setEnabled(True)


class ProWindow(QtWidgets.QMainWindow):
    NAV_ITEMS = list(NAV_ITEMS_RU)

    def __init__(self, controller: HeadlessController):
        super().__init__()
        self.controller = controller
        self._last_signature: tuple[Any, ...] | None = None
        self._last_forensic_sync_ms = 0
        self._last_connection_state = bool(controller.connected)
        self._connecting = False
        self._runtime_error_shown = False
        self._runtime_error_box: QtWidgets.QMessageBox | None = None
        self._runtime_error_contexts: set[str] = set()
        self._setting_editors: dict[str, QtWidgets.QWidget] = {}
        self._setting_labels: dict[str, QtWidgets.QLabel] = {}
        self._setting_search_text: dict[str, str] = {}
        self._nav_buttons: list[QtWidgets.QPushButton] = []
        self._symbol_combos: list[QtWidgets.QComboBox] = []
        self._strategy_combos: list[QtWidgets.QComboBox] = []
        self._tf_button_groups: list[dict[str, QtWidgets.QPushButton]] = []
        self._table_map: dict[str, tuple[DataTable, str]] = {}
        self._pages: dict[str, int] = {}
        self._deployment_mode_widgets: dict[str, QtWidgets.QComboBox] = {}
        self._risk_limit_editors: dict[str, QtWidgets.QDoubleSpinBox] = {}
        self.setWindowTitle(f"MARK 2 PRO v{VERSION} · TechnoInvest")
        self.setWindowIcon(QtGui.QIcon(str(ROOT / "assets" / "logo.png")))
        self.setMinimumSize(1180, 720)
        self.resize(1600, 950)
        icon_path = str(self.controller.__class__.__module__)
        del icon_path
        self._build_root()
        self._build_pages()
        self._connect_shortcuts()
        self._sync_all(force=True)

    # ---------- shell ----------
    def _build_root(self):
        root = QtWidgets.QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QtWidgets.QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.sidebar = QtWidgets.QWidget()
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setFixedWidth(270 if bool(self.controller.s.get("sidebar_expanded", True)) else 184)
        side = QtWidgets.QVBoxLayout(self.sidebar)
        side.setContentsMargins(12, 16, 12, 13)
        side.setSpacing(3)

        brand_row = QtWidgets.QHBoxLayout()
        self.logo_badge = QtWidgets.QLabel("M2")
        logo = self.logo_badge
        logo.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        logo.setFixedSize(43, 43)
        logo_pixmap = QtGui.QPixmap(str(ROOT / "assets" / "logo.png"))
        if not logo_pixmap.isNull():
            logo.setPixmap(logo_pixmap.scaled(41, 41, QtCore.Qt.AspectRatioMode.KeepAspectRatio, QtCore.Qt.TransformationMode.SmoothTransformation))
        brand_text = QtWidgets.QVBoxLayout()
        brand_text.setSpacing(0)
        brand = QtWidgets.QLabel("MARK 2 PRO")
        brand.setObjectName("Brand")
        version = QtWidgets.QLabel(f"v{VERSION}")
        version.setObjectName("BrandVersion")
        brand_text.addWidget(brand)
        brand_text.addWidget(version)
        brand_row.addWidget(logo)
        brand_row.addLayout(brand_text)
        side.addLayout(brand_row)
        sub = QtWidgets.QLabel("TECHNOINVEST\nTRADING SYSTEM")
        sub.setObjectName("Muted")
        sub.setStyleSheet("font-size: 9px; letter-spacing: .6px;")
        side.addWidget(sub)
        self.author_label = QtWidgets.QLabel("by from Herman Batts")
        self.author_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        side.addWidget(self.author_label)
        self.sidebar_toggle = QtWidgets.QPushButton()
        self.sidebar_toggle.setObjectName("Nav")
        self.sidebar_toggle.clicked.connect(self._toggle_sidebar)
        side.addWidget(self.sidebar_toggle)
        side.addSpacing(8)

        group = QtWidgets.QButtonGroup(self)
        group.setExclusive(True)
        for index, (key, label) in enumerate(self.NAV_ITEMS):
            button = QtWidgets.QPushButton(label)
            button.setObjectName("Nav")
            button.setCheckable(True)
            button.setProperty("page_key", key)
            button.setToolTip(label)
            button.clicked.connect(lambda _checked=False, k=key: self.show_page(k))
            group.addButton(button)
            self._nav_buttons.append(button)
            side.addWidget(button)
            if index in {0, 6, 8}:
                side.addSpacing(3)
        self._nav_buttons[0].setChecked(True)
        side.addStretch(1)

        self.build_label = QtWidgets.QLabel("СБОРКА РАЗРАБОТЧИКА")
        self.build_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        side.addWidget(self.build_label)
        self.side_account = QtWidgets.QLabel("XAPI  ·  OFFLINE\nAccount —")
        self.side_account.setObjectName("Muted")
        self.side_account.setWordWrap(True)
        self.side_account.setStyleSheet(f"background: #091321; border: 1px solid {BORDER}; border-radius: 7px; padding: 9px; font-size: 10px;")
        side.addWidget(self.side_account)

        body = QtWidgets.QWidget()
        body_layout = QtWidgets.QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        body_layout.addWidget(self._make_topbar())
        self.stack = QtWidgets.QStackedWidget()
        body_layout.addWidget(self.stack, 1)

        outer.addWidget(self.sidebar)
        outer.addWidget(body, 1)
        self._refresh_theme_widgets()
        self._update_sidebar_toggle()

    def _refresh_theme_widgets(self):
        if hasattr(self, "logo_badge"):
            self.logo_badge.setStyleSheet(
                f"font-size: 20px; font-weight: 900; color: {BLUE}; background: {PANEL_2}; "
                f"border: 1px solid {BORDER_BRIGHT}; border-radius: 7px;"
            )
        if hasattr(self, "author_label"):
            self.author_label.setStyleSheet(
                f"color: {AMBER}; font-size: 9px; font-weight: 700; padding-top: 3px;"
            )
        if hasattr(self, "build_label"):
            self.build_label.setStyleSheet(
                f"color: {BLUE}; background: {PANEL_2}; border: 1px solid {BORDER_BRIGHT}; "
                "border-radius: 5px; padding: 7px; font-size: 10px; font-weight: 700;"
            )
        if hasattr(self, "side_account"):
            self.side_account.setStyleSheet(
                f"background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 7px; "
                "padding: 9px; font-size: 10px;"
            )
        if hasattr(self, "global_freeze"):
            self.global_freeze.setStyleSheet(f"color: {RED}; font-weight: 800;")
        if hasattr(self, "mode_badge"):
            self.mode_badge.setStyleSheet(
                f"background: {PANEL_2}; color: {MUTED}; border: 1px solid {BORDER}; "
                "border-radius: 5px; padding: 6px 9px; font-size: 10px; font-weight: 700;"
            )
        if hasattr(self, "signal_reason"):
            self.signal_reason.setStyleSheet(f"font-size: 10px; color: {MUTED};")
        if hasattr(self, "signal_execution_status"):
            self._set_signal_execution_status(getattr(self, "_visible_readiness_payload", None))
        if hasattr(self, "chart"):
            self.chart.update()

    def _set_ui_theme(self, theme_key: str):
        key = str(theme_key or "BLACK").upper()
        if key not in THEME_NAMES_RU:
            key = "BLACK"
        self.controller.s["ui_theme"] = key
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.setStyleSheet(apply_theme_palette(key))
        self._refresh_theme_widgets()

    def _update_sidebar_toggle(self):
        expanded = bool(self.controller.s.get("sidebar_expanded", True))
        if hasattr(self, "sidebar_toggle"):
            self.sidebar_toggle.setText("◀  Свернуть меню" if expanded else "▶  Расширить меню")
            self.sidebar_toggle.setToolTip(
                "Уменьшить ширину левого меню" if expanded else "Показать названия разделов полностью"
            )

    def _set_sidebar_expanded(self, expanded: bool):
        expanded = bool(expanded)
        self.controller.s["sidebar_expanded"] = expanded
        if hasattr(self, "sidebar"):
            self.sidebar.setFixedWidth(270 if expanded else 184)
        if hasattr(self, "sidebar_start_expanded"):
            self.sidebar_start_expanded.blockSignals(True)
            self.sidebar_start_expanded.setChecked(expanded)
            self.sidebar_start_expanded.blockSignals(False)
        self._update_sidebar_toggle()

    def _toggle_sidebar(self):
        self._set_sidebar_expanded(not bool(self.controller.s.get("sidebar_expanded", True)))
        persist_settings(self.controller.s)

    def _make_topbar(self) -> QtWidgets.QWidget:
        top = QtWidgets.QWidget()
        top.setObjectName("TopBar")
        top.setFixedHeight(55)
        row = QtWidgets.QHBoxLayout(top)
        row.setContentsMargins(16, 7, 16, 7)
        self.page_title = QtWidgets.QLabel("Главная")
        self.page_title.setObjectName("PageTitle")
        row.addWidget(self.page_title)
        row.addStretch(1)
        self.mode_badge = QtWidgets.QLabel("DEMO")
        self.mode_badge.setStyleSheet(f"background: #132137; color: {MUTED}; border-radius: 5px; padding: 6px 9px; font-size: 10px; font-weight: 700;")
        self.connection_badge = QtWidgets.QLabel("● OFFLINE")
        self.connection_badge.setStyleSheet(f"color: {MUTED}; padding: 0 7px; font-weight: 700;")
        self.clock = QtWidgets.QLabel("--:--:--")
        self.clock.setObjectName("Muted")
        connect = QtWidgets.QPushButton("XAPI MAIN")
        connect.setObjectName("Primary")
        connect.clicked.connect(self.open_connection)
        self.account_count_badge = QtWidgets.QLabel("ACCOUNTS 0")
        self.account_count_badge.setStyleSheet(f"color: {MUTED}; padding: 0 7px; font-weight: 700;")
        accounts = QtWidgets.QPushButton("ACCOUNTS")
        accounts.clicked.connect(self.open_multi_accounts)
        row.addWidget(self.mode_badge)
        row.addWidget(self.connection_badge)
        row.addWidget(self.account_count_badge)
        row.addWidget(self.clock)
        row.addWidget(connect)
        row.addWidget(accounts)
        return top

    def _new_page(self, key: str, title: str) -> tuple[QtWidgets.QWidget, QtWidgets.QVBoxLayout]:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(14, 12, 14, 13)
        layout.setSpacing(10)
        self._pages[key] = self.stack.addWidget(page)
        return page, layout

    def _build_pages(self):
        self._build_dashboard()
        self._build_charts()
        self._build_table_page("Signals", "SIGNAL JOURNAL", "log_tree")
        self._build_table_page("Positions", "AUTO OPERATIONS", "trade_tree")
        self._build_portfolio()
        self._build_strategy_control()
        self._build_shadow_audit()
        self._build_strategies()
        self._build_market_scan()
        self._build_research("Research Lab", backtest=False)
        self._build_research("Backtest Lab", backtest=True)
        self._build_logs()
        self._build_settings()

    # ---------- shared builders ----------
    def _market_toolbar(self) -> QtWidgets.QWidget:
        bar = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.symbol_combo = QtWidgets.QComboBox()
        symbols = self.controller.s.get("watchlist", ["EURUSD"])
        self.symbol_combo.addItems([str(s) for s in symbols])
        self.symbol_combo.setCurrentText(_tk_value(self.controller.symbol, "EURUSD"))
        self.symbol_combo.setMinimumWidth(125)
        self.symbol_combo.currentTextChanged.connect(self._symbol_changed)
        self._symbol_combos.append(self.symbol_combo)
        row.addWidget(self.symbol_combo)
        tf_group: dict[str, QtWidgets.QPushButton] = {}
        for tf in ["M5", "M15", "M30", "H1", "H4", "D1"]:
            btn = QtWidgets.QPushButton(tf)
            btn.setObjectName("Tf")
            btn.setCheckable(True)
            btn.setChecked(tf == _tk_value(self.controller.execution_tf, "M15"))
            btn.clicked.connect(lambda _checked=False, value=tf: self._execution_tf_changed(value))
            tf_group[tf] = btn
            row.addWidget(btn)
        self._tf_button_groups.append(tf_group)
        self.strategy_combo = QtWidgets.QComboBox()
        self.strategy_combo.addItems(list(VALID_STRATEGIES))
        self.strategy_combo.setCurrentText(_tk_value(self.controller.strategy, "SMART_MONEY"))
        self.strategy_combo.setMinimumWidth(165)
        self.strategy_combo.currentTextChanged.connect(self._strategy_changed)
        self._strategy_combos.append(self.strategy_combo)
        row.addWidget(self.strategy_combo)
        refresh = QtWidgets.QPushButton("Обновить")
        refresh.clicked.connect(self.controller.refresh_symbol)
        scan = QtWidgets.QPushButton("Сканировать")
        scan.clicked.connect(self.controller.scan_watchlist)
        sample = QtWidgets.QPushButton("Пример")
        sample.clicked.connect(self.controller.load_sample)
        row.addWidget(refresh)
        row.addWidget(scan)
        row.addWidget(sample)
        row.addStretch(1)
        return bar

    def _build_dashboard(self):
        _page, layout = self._new_page("Dashboard", "Dashboard")
        layout.addWidget(self._market_toolbar())

        metric_row = QtWidgets.QHBoxLayout()
        self.metrics = {
            "account": MetricCard("Account", "SAMPLE", BLUE),
            "equity": MetricCard("Equity", "—", GREEN),
            "quality": MetricCard("Signal quality", "0%", PURPLE),
            "alignment": MetricCard("MTF alignment", "—", BLUE),
            "risk": MetricCard("Risk budget", "—", AMBER),
            "auto": MetricCard("Auto trading", "OFF", RED),
        }
        for card in self.metrics.values():
            metric_row.addWidget(card, 1)
        layout.addLayout(metric_row)

        split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        chart_panel = Panel("Chart terminal")
        self.dashboard_chart = CandleChart()
        chart_panel.layout_box.addWidget(self.dashboard_chart, 1)
        split.addWidget(chart_panel)

        right = QtWidgets.QWidget()
        right_box = QtWidgets.QVBoxLayout(right)
        right_box.setContentsMargins(0, 0, 0, 0)
        right_box.setSpacing(10)
        right_box.addWidget(self._signal_panel())
        right_box.addWidget(self._market_status_panel())
        split.addWidget(right)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 2)
        layout.addWidget(split, 3)

        bottom = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        operations = Panel("Recent auto operations")
        self.dashboard_trades = DataTable()
        operations.layout_box.addWidget(self.dashboard_trades)
        signals = Panel("Recent signals")
        self.dashboard_signals = DataTable()
        signals.layout_box.addWidget(self.dashboard_signals)
        bottom.addWidget(operations)
        bottom.addWidget(signals)
        bottom.setStretchFactor(0, 1)
        bottom.setStretchFactor(1, 1)
        layout.addWidget(bottom, 2)

        controls = QtWidgets.QHBoxLayout()
        self.system_status = QtWidgets.QLabel("SYSTEM READY · SAMPLE DATA")
        self.system_status.setStyleSheet(f"color: {GREEN}; font-size: 10px; font-weight: 700;")
        self.monitor_check = QtWidgets.QCheckBox("Мониторинг сигналов")
        self.monitor_check.setChecked(bool(_tk_value(self.controller.monitor_var, False)))
        self.monitor_check.toggled.connect(self._monitor_changed)
        start = QtWidgets.QPushButton("▶  START AUTO")
        start.setObjectName("Start")
        start.clicked.connect(self.controller.arm_autotrade)
        stop = QtWidgets.QPushButton("■  STOP")
        stop.setObjectName("Stop")
        stop.clicked.connect(self.controller.disarm_autotrade)
        controls.addWidget(self.system_status)
        controls.addStretch(1)
        controls.addWidget(self.monitor_check)
        controls.addWidget(start)
        controls.addWidget(stop)
        layout.addLayout(controls)

    def _signal_panel(self) -> Panel:
        panel = Panel("Signal center")
        top = QtWidgets.QHBoxLayout()
        self.signal_side = QtWidgets.QLabel("NO SETUP")
        self.signal_side.setObjectName("SignalWait")
        self.signal_strategy = QtWidgets.QLabel("Smart Money")
        self.signal_strategy.setObjectName("Muted")
        top.addWidget(self.signal_side)
        top.addStretch(1)
        top.addWidget(self.signal_strategy)
        panel.layout_box.addLayout(top)
        self.signal_quality = QtWidgets.QProgressBar()
        self.signal_quality.setRange(0, 100)
        self.signal_quality.setTextVisible(False)
        panel.layout_box.addWidget(self.signal_quality)
        self.signal_detail = QtWidgets.QLabel("Ждем подтвержденный сигнал выбранной стратегии.")
        self.signal_detail.setWordWrap(True)
        self.signal_detail.setObjectName("Muted")
        panel.layout_box.addWidget(self.signal_detail)
        self.signal_reason = QtWidgets.QLabel("")
        self.signal_reason.setWordWrap(True)
        self.signal_reason.setStyleSheet("font-size: 10px; color: #aab6c9;")
        panel.layout_box.addWidget(self.signal_reason)
        self.signal_execution_status = QtWidgets.QLabel("ИСПОЛНЕНИЕ: ожидается сигнал")
        self.signal_execution_status.setWordWrap(True)
        panel.layout_box.addWidget(self.signal_execution_status)
        self._set_signal_execution_status(None)
        panel.layout_box.addStretch(1)
        return panel

    def _market_status_panel(self) -> Panel:
        panel = Panel("Market status")
        grid = QtWidgets.QGridLayout()
        labels = [("Instrument", "market_symbol"), ("Regime", "market_regime"), ("Direction", "market_bias"), ("Alignment", "market_alignment")]
        for col, (title, attr) in enumerate(labels):
            head = QtWidgets.QLabel(title.upper())
            head.setObjectName("MetricTitle")
            value = QtWidgets.QLabel("—")
            value.setStyleSheet("font-weight: 700;")
            setattr(self, attr, value)
            grid.addWidget(head, 0, col)
            grid.addWidget(value, 1, col)
        panel.layout_box.addLayout(grid)
        return panel

    def _build_charts(self):
        _page, layout = self._new_page("Charts", "Charts")
        layout.addWidget(self._market_toolbar())
        panel = Panel("Chart terminal")
        self.full_chart = CandleChart()
        panel.layout_box.addWidget(self.full_chart, 1)
        layout.addWidget(panel, 1)

    def _build_table_page(self, key: str, title: str, source_attr: str):
        _page, layout = self._new_page(key, key)
        tools = QtWidgets.QHBoxLayout()
        subtitle = QtWidgets.QLabel(title)
        subtitle.setObjectName("Section")
        refresh = QtWidgets.QPushButton("Обновить")
        refresh.clicked.connect(lambda: self._sync_tables(force=True))
        tools.addWidget(subtitle)
        tools.addStretch(1)
        tools.addWidget(refresh)
        layout.addLayout(tools)
        table = DataTable()
        layout.addWidget(table, 1)
        self._table_map[key] = (table, source_attr)

    def _build_portfolio(self):
        _page, layout = self._new_page("Portfolio", "Portfolio")
        summary = Panel("Portfolio intelligence")
        top = QtWidgets.QHBoxLayout()
        self.portfolio_summary = QtWidgets.QLabel("PIE ожидает live-решений")
        self.portfolio_summary.setObjectName("Muted")
        refresh = QtWidgets.QPushButton("Обновить")
        refresh.clicked.connect(self.controller._refresh_portfolio_table)
        top.addWidget(self.portfolio_summary)
        top.addStretch(1)
        top.addWidget(refresh)
        summary.layout_box.addLayout(top)
        layout.addWidget(summary)
        self.portfolio_table = DataTable()
        layout.addWidget(self.portfolio_table, 1)

        allocation = Panel("Existing risk allocation")
        self.risk_allocation = QtWidgets.QLabel("")
        self.risk_allocation.setWordWrap(True)
        self.risk_allocation.setObjectName("Muted")
        allocation.layout_box.addWidget(self.risk_allocation)
        layout.addWidget(allocation)

    def _build_strategy_control(self):
        _page, layout = self._new_page("Strategy Control", "Strategy Control")

        top = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("МАТРИЦА ЗАПУСКА · ГЛОБАЛЬНЫЙ РИСК")
        title.setObjectName("Section")
        self.global_freeze = QtWidgets.QCheckBox("ЗАБЛОКИРОВАТЬ НОВЫЙ РИСК")
        self.global_freeze.setChecked(bool(self.controller.s.get("global_risk_manual_freeze", False)))
        self.global_freeze.setStyleSheet(f"color: {RED}; font-weight: 800;")
        self.global_freeze.toggled.connect(self._global_freeze_changed)
        refresh = QtWidgets.QPushButton("Обновить")
        refresh.clicked.connect(self._sync_strategy_control)
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self.global_freeze)
        top.addWidget(refresh)
        layout.addLayout(top)

        metric_row = QtWidgets.QHBoxLayout()
        self.global_risk_metrics = {
            "decision": MetricCard("Решение риска", "ОЖИДАНИЕ", MUTED),
            "daily": MetricCard("Убыток за день", "0.00%", AMBER),
            "weekly": MetricCard("Убыток за неделю", "0.00%", AMBER),
            "session": MetricCard("Убыток сессии", "0.00%", AMBER),
            "open_risk": MetricCard("Открытый риск", "0.00%", PURPLE),
            "margin": MetricCard("Использование маржи", "0.00%", BLUE),
            "exposure": MetricCard("Макс. экспозиция", "0.00 lot", BLUE),
        }
        for card in self.global_risk_metrics.values():
            metric_row.addWidget(card, 1)
        layout.addLayout(metric_row)

        self.global_risk_reason = QtWidgets.QLabel(
            "Risk Kernel ожидает авторизованную сессию. FREEZE блокирует только новый риск и не закрывает позиции."
        )
        self.global_risk_reason.setWordWrap(True)
        self.global_risk_reason.setObjectName("Muted")
        layout.addWidget(self.global_risk_reason)

        tabs = QtWidgets.QTabWidget()
        deployment_tab = QtWidgets.QWidget()
        deployment_box = QtWidgets.QVBoxLayout(deployment_tab)
        deployment_box.setContentsMargins(8, 8, 8, 8)
        deployment_box.setSpacing(8)

        deployment_tools = QtWidgets.QHBoxLayout()
        self.deployment_enabled = QtWidgets.QCheckBox("Матрица активна")
        self.deployment_enabled.setChecked(bool(self.controller.s.get("deployment_matrix_enabled", True)))
        self.deployment_strategy_filter = QtWidgets.QComboBox()
        self.deployment_strategy_filter.addItems(["ВСЕ СТРАТЕГИИ", *VALID_STRATEGIES])
        self.deployment_symbol_filter = QtWidgets.QComboBox()
        self.deployment_symbol_filter.addItems(["ВСЕ ИНСТРУМЕНТЫ", *[str(x) for x in self.controller.s.get("watchlist", [])]])
        self.deployment_tf_filter = QtWidgets.QComboBox()
        self.deployment_tf_filter.addItems(["ВСЕ TF", *SUPPORTED_MTF])
        self.deployment_bulk_mode = QtWidgets.QComboBox()
        self.deployment_bulk_mode.addItems(list(DEPLOYMENT_MODES))
        self.deployment_bulk_mode.setCurrentText("SHADOW")
        bulk = QtWidgets.QPushButton("Назначить выбранным")
        bulk.clicked.connect(self._apply_bulk_deployment_mode)
        save = QtWidgets.QPushButton("Сохранить матрицу")
        save.setObjectName("Primary")
        save.clicked.connect(self._save_deployment_matrix)
        deployment_tools.addWidget(self.deployment_enabled)
        deployment_tools.addSpacing(8)
        deployment_tools.addWidget(self.deployment_strategy_filter)
        deployment_tools.addWidget(self.deployment_symbol_filter)
        deployment_tools.addWidget(self.deployment_tf_filter)
        deployment_tools.addWidget(self.deployment_bulk_mode)
        deployment_tools.addWidget(bulk)
        deployment_tools.addStretch(1)
        deployment_tools.addWidget(save)
        deployment_box.addLayout(deployment_tools)

        self.deployment_table = QtWidgets.QTableWidget()
        self.deployment_table.setColumnCount(4)
        self.deployment_table.setHorizontalHeaderLabels(("Стратегия", "Инструмент", "TF", "Режим"))
        self.deployment_table.setAlternatingRowColors(True)
        self.deployment_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.deployment_table.verticalHeader().setVisible(False)
        header = self.deployment_table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        deployment_box.addWidget(self.deployment_table, 1)
        ladder = QtWidgets.QLabel(
            "OFF — без новых торговых эпизодов · SHADOW — только виртуальная сделка · DEMO — Shadow + DEMO · "
            "REAL — Shadow + DEMO/REAL. REAL всё равно требует REAL-сессию и ручной ARM после каждого запуска. "
            "Понижение режима не прекращает защитное сопровождение уже открытой корзины."
        )
        ladder.setWordWrap(True)
        ladder.setStyleSheet(f"color: {AMBER};")
        deployment_box.addWidget(ladder)
        tabs.addTab(deployment_tab, "Матрица запуска")

        limits_tab = QtWidgets.QWidget()
        limits_box = QtWidgets.QVBoxLayout(limits_tab)
        limits_panel = Panel("Общие лимиты нового риска по счёту")
        form = QtWidgets.QFormLayout()
        limit_specs = [
            ("global_risk_daily_loss_pct", "Дневной убыток, %", 0.0, 100.0, 2),
            ("global_risk_weekly_loss_pct", "Недельный убыток, %", 0.0, 100.0, 2),
            ("global_risk_session_loss_pct", "Убыток сессии, %", 0.0, 100.0, 2),
            ("global_risk_drawdown_stop_pct", "Стоп по просадке счёта, %", 0.0, 100.0, 2),
            ("global_risk_max_open_risk_pct", "Макс. открытый риск, %", 0.0, 100.0, 2),
            ("global_risk_max_total_volume", "Макс. общий объём, lot", 0.0, 10000.0, 2),
            ("global_risk_max_currency_exposure_lots", "Макс. валютная экспозиция, lot", 0.0, 10000.0, 2),
            ("global_risk_margin_brake_pct", "Порог снижения при марже, %", 0.0, 100.0, 2),
            ("global_risk_margin_stop_pct", "Стоп нового риска при марже, %", 0.0, 100.0, 2),
            ("global_risk_consecutive_loss_limit", "Серия убытков стратегии", 0.0, 100.0, 0),
            ("global_risk_loss_cooldown_min", "Пауза стратегии, мин", 0.0, 10080.0, 0),
            ("global_risk_account_consecutive_loss_limit", "Серия убытков счёта (0 = выкл.)", 0.0, 100.0, 0),
            ("global_risk_account_loss_cooldown_min", "Пауза счёта, мин", 0.0, 10080.0, 0),
            ("global_risk_min_multiplier", "Минимальный множитель снижения", 0.0, 1.0, 2),
        ]
        for key, label, minimum, maximum, decimals in limit_specs:
            spin = QtWidgets.QDoubleSpinBox()
            spin.setRange(minimum, maximum)
            spin.setDecimals(decimals)
            spin.setSingleStep(1.0 if decimals == 0 else 0.25)
            spin.setValue(float(self.controller.s.get(key, minimum)))
            spin.setToolTip(setting_help(key, self.controller.s.get(key, minimum)))
            self._risk_limit_editors[key] = spin
            form.addRow(label, spin)
        self.risk_block_missing_stop = QtWidgets.QCheckBox("Блокировать новый риск при позиции без измеримого SL")
        self.risk_block_missing_stop.setChecked(bool(self.controller.s.get("global_risk_block_missing_stop", True)))
        self.risk_freeze_anomaly = QtWidgets.QCheckBox("Блокировать при CRITICAL-аномалии сверки")
        self.risk_freeze_anomaly.setChecked(bool(self.controller.s.get("global_risk_freeze_on_critical_anomaly", True)))
        form.addRow("", self.risk_block_missing_stop)
        form.addRow("", self.risk_freeze_anomaly)
        limits_panel.layout_box.addLayout(form)
        save_limits = QtWidgets.QPushButton("Сохранить лимиты")
        save_limits.setObjectName("Primary")
        save_limits.clicked.connect(self._save_global_risk_limits)
        limits_panel.layout_box.addWidget(save_limits, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        limits_note = QtWidgets.QLabel(
            "Global Risk Kernel не отправляет торговых команд. Он может только сохранить текущий риск, "
            "уменьшить размер новой сделки или запретить новый вход. PIE и GRK объединяются по более строгому решению."
        )
        limits_note.setWordWrap(True)
        limits_note.setObjectName("Muted")
        limits_panel.layout_box.addWidget(limits_note)
        limits_box.addWidget(limits_panel)
        limits_box.addStretch(1)
        tabs.addTab(limits_tab, "Глобальные лимиты")

        layout.addWidget(tabs, 1)
        self._reload_deployment_matrix()

    def _build_shadow_audit(self):
        _page, layout = self._new_page("Shadow & Audit", "Shadow & Audit")
        controls = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("SHADOW MODE · EXECUTION FORENSICS")
        title.setObjectName("Section")
        self.shadow_enabled = QtWidgets.QCheckBox("Shadow Mode")
        self.shadow_enabled.setChecked(bool(self.controller.s.get("shadow_mode_enabled", True)))
        self.shadow_enabled.toggled.connect(self._shadow_mode_changed)
        refresh = QtWidgets.QPushButton("Обновить")
        refresh.clicked.connect(self._refresh_forensic_ui)
        reconcile = QtWidgets.QPushButton("Полная сверка с брокером")
        reconcile.setObjectName("Primary")
        reconcile.clicked.connect(self._reconcile_forensic_period)
        replay = QtWidgets.QPushButton("▶ Воспроизвести эпизод")
        replay.clicked.connect(self._replay_selected_episode)
        controls.addWidget(title); controls.addStretch(1); controls.addWidget(self.shadow_enabled)
        controls.addWidget(refresh); controls.addWidget(reconcile); controls.addWidget(replay)
        layout.addLayout(controls)

        period = history_period(self.controller.s)
        filter_panel = Panel("История и состав данных")
        filter_row = QtWidgets.QHBoxLayout()
        filter_row.addWidget(QtWidgets.QLabel("Период UTC: с"))
        self.audit_date_from = QtWidgets.QDateEdit()
        self.audit_date_from.setCalendarPopup(True)
        self.audit_date_from.setDisplayFormat("dd.MM.yyyy")
        self.audit_date_from.setDate(QtCore.QDate.fromString(period["date_from_iso"], "yyyy-MM-dd"))
        self.audit_date_from.setToolTip("Первый день истории, 00:00:00 UTC")
        filter_row.addWidget(self.audit_date_from)
        filter_row.addWidget(QtWidgets.QLabel("по"))
        self.audit_date_to = QtWidgets.QDateEdit()
        self.audit_date_to.setCalendarPopup(True)
        self.audit_date_to.setDisplayFormat("dd.MM.yyyy")
        self.audit_date_to.setDate(QtCore.QDate.fromString(period["date_to_iso"], "yyyy-MM-dd"))
        self.audit_date_to.setToolTip("Последний день включается целиком, до 23:59:59 UTC")
        filter_row.addWidget(self.audit_date_to)
        self.audit_terminal_only = QtWidgets.QCheckBox("Только сделки MARK 2")
        self.audit_terminal_only.setChecked(bool(period["terminal_only"]))
        self.audit_terminal_only.setToolTip(
            "Включено: только сделки с меткой терминала. Выключено: вся история брокера."
        )
        filter_row.addWidget(self.audit_terminal_only)
        filter_row.addStretch(1)
        apply_filter = QtWidgets.QPushButton("Применить период")
        apply_filter.clicked.connect(self._apply_audit_filters)
        export_excel = QtWidgets.QPushButton("Выгрузить Excel")
        export_excel.setObjectName("Primary")
        export_excel.clicked.connect(self._export_forensic_excel)
        filter_row.addWidget(apply_filter)
        filter_row.addWidget(export_excel)
        filter_panel.layout_box.addLayout(filter_row)
        filter_note = QtWidgets.QLabel(
            "Фильтр применяется к диаграммам, таблицам, полной сверке и Excel. "
            "Shadow-эпизоды всегда создаются терминалом; галочка меняет состав REAL-истории брокера."
        )
        filter_note.setObjectName("Muted")
        filter_note.setWordWrap(True)
        filter_panel.layout_box.addWidget(filter_note)
        layout.addWidget(filter_panel)

        metric_row = QtWidgets.QHBoxLayout()
        self.audit_metrics = {
            "episodes": MetricCard("Episodes", "0", BLUE),
            "shadow": MetricCard("Shadow open / closed", "0 / 0", PURPLE),
            "real": MetricCard("Real closed", "0", GREEN),
            "blocked": MetricCard("PIE blocked", "0", AMBER),
            "recon": MetricCard("Reconciliation", "—", RED),
        }
        for card in self.audit_metrics.values(): metric_row.addWidget(card, 1)
        layout.addLayout(metric_row)

        self.audit_chart_tabs = QtWidgets.QTabWidget()
        real_charts = QtWidgets.QWidget()
        charts = QtWidgets.QHBoxLayout(real_charts)
        charts.setContentsMargins(0, 0, 0, 0)
        pnl_panel = Panel("Общая доходность по стратегиям")
        self.pnl_donut = DonutChart("REAL NET P/L · BROKER HISTORY")
        pnl_panel.layout_box.addWidget(self.pnl_donut)
        deal_panel = Panel("Сделки: прибыльные / убыточные")
        self.deal_donut = DonutChart("REAL DEAL OUTCOMES")
        deal_panel.layout_box.addWidget(self.deal_donut)
        charts.addWidget(pnl_panel, 1); charts.addWidget(deal_panel, 1)
        self.audit_chart_tabs.addTab(real_charts, "REAL · закрытые сделки брокера")

        shadow_charts = QtWidgets.QWidget()
        shadow_layout = QtWidgets.QHBoxLayout(shadow_charts)
        shadow_layout.setContentsMargins(0, 0, 0, 0)
        shadow_pnl_panel = Panel("Shadow: результат по стратегиям")
        self.shadow_pnl_donut = DonutChart("SHADOW NET RESULT · R")
        shadow_pnl_panel.layout_box.addWidget(self.shadow_pnl_donut)
        shadow_deal_panel = Panel("Shadow: прибыльные / убыточные")
        self.shadow_deal_donut = DonutChart("SHADOW DEAL OUTCOMES")
        shadow_deal_panel.layout_box.addWidget(self.shadow_deal_donut)
        shadow_layout.addWidget(shadow_pnl_panel, 1); shadow_layout.addWidget(shadow_deal_panel, 1)
        self.audit_chart_tabs.addTab(shadow_charts, "SHADOW · виртуальные сделки")
        layout.addWidget(self.audit_chart_tabs)

        tabs = QtWidgets.QTabWidget()
        self.shadow_episode_table = DataTable()
        self.shadow_episode_table.doubleClicked.connect(self._replay_selected_episode)
        tabs.addTab(self.shadow_episode_table, "Сигнал → PIE → Shadow/Real → результат")
        blocked_table = DataTable(); tabs.addTab(blocked_table, "Заблокированные сигналы: PIE / GRK")
        recon_table = DataTable(); tabs.addTab(recon_table, "Дубли / потери / сверка")
        broker_closed_table = DataTable(); tabs.addTab(broker_closed_table, "Закрытые сделки брокера")
        self._table_map["Shadow/Episodes"] = (self.shadow_episode_table, "shadow_tree")
        self._table_map["Shadow/Blocked"] = (blocked_table, "blocked_tree")
        self._table_map["Shadow/Reconciliation"] = (recon_table, "reconciliation_tree")
        self._table_map["Shadow/BrokerClosed"] = (broker_closed_table, "broker_closed_tree")
        layout.addWidget(tabs, 1)

        self.audit_status = QtWidgets.QLabel(
            "Shadow Mode изолирован от xAPI execution: виртуальный контур не отправляет торговых команд."
        )
        self.audit_status.setObjectName("Muted"); layout.addWidget(self.audit_status)

    def _build_strategies(self):
        _page, layout = self._new_page("Strategies", "Strategies")
        controls = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("ALGORITHM LIBRARY · .TIALGO")
        title.setObjectName("Section")
        import_btn = QtWidgets.QPushButton("Импортировать")
        import_btn.clicked.connect(self.controller._import_algorithm)
        activate = QtWidgets.QPushButton("Активировать")
        activate.setObjectName("Primary")
        activate.clicked.connect(self._activate_selected_algorithm)
        deactivate = QtWidgets.QPushButton("Отключить")
        deactivate.clicked.connect(self._deactivate_selected_algorithm)
        export = QtWidgets.QPushButton("Экспортировать")
        export.clicked.connect(self._export_selected_algorithm)
        controls.addWidget(title)
        controls.addStretch(1)
        controls.addWidget(import_btn)
        controls.addWidget(activate)
        controls.addWidget(deactivate)
        controls.addWidget(export)
        layout.addLayout(controls)
        self.strategy_table = DataTable()
        layout.addWidget(self.strategy_table, 1)
        enabled_panel = Panel("Strategies in scanner / AUTO")
        enabled_row = QtWidgets.QHBoxLayout()
        enabled_now = set(self.controller.s.get("enabled_strategies", []))
        self.strategy_enabled_checks: dict[str, QtWidgets.QCheckBox] = {}
        for strategy in VALID_STRATEGIES:
            check = QtWidgets.QCheckBox(strategy.replace("_", " "))
            check.setChecked(strategy in enabled_now)
            self.strategy_enabled_checks[strategy] = check
            enabled_row.addWidget(check)
        save_enabled = QtWidgets.QPushButton("Сохранить набор")
        save_enabled.clicked.connect(self._save_enabled_strategies)
        enabled_row.addStretch(1)
        enabled_row.addWidget(save_enabled)
        enabled_panel.layout_box.addLayout(enabled_row)
        layout.addWidget(enabled_panel)

        genome = Panel("HARE Strategy Genome · legacy Luiza profiles")
        row = QtWidgets.QHBoxLayout()
        self.genome_enabled = QtWidgets.QCheckBox("Genome routing")
        self.genome_enabled.setChecked(bool(self.controller.s.get("strategy_genome_enabled", True)))
        self.luiza_style = QtWidgets.QComboBox()
        self.luiza_style.addItems(["AUTO", "AGGRESSIVE", "NEUTRAL", "SLOW"])
        self.luiza_style.setCurrentText(str(self.controller.s.get("genome_luiza_style", "AUTO")))
        apply_btn = QtWidgets.QPushButton("Применить стиль")
        apply_btn.clicked.connect(self._apply_genome)
        self.genome_status = QtWidgets.QLabel("Текущий выбор Genome: —")
        self.genome_status.setObjectName("Muted")
        row.addWidget(self.genome_enabled)
        row.addWidget(QtWidgets.QLabel("HARE profile"))
        row.addWidget(self.luiza_style)
        row.addWidget(apply_btn)
        row.addStretch(1)
        row.addWidget(self.genome_status)
        genome.layout_box.addLayout(row)
        layout.addWidget(genome)

    def _build_market_scan(self):
        _page, layout = self._new_page("Market Scan", "Market Scan")
        row = QtWidgets.QHBoxLayout()
        self.global_bias = QtWidgets.QLabel("GLOBAL BIAS: —")
        self.global_bias.setObjectName("Section")
        scan = QtWidgets.QPushButton("Сканировать watchlist")
        scan.setObjectName("Primary")
        scan.clicked.connect(self.controller.scan_watchlist)
        open_btn = QtWidgets.QPushButton("Открыть на графике")
        open_btn.clicked.connect(self._open_scan_selection)
        row.addWidget(self.global_bias)
        row.addStretch(1)
        row.addWidget(scan)
        row.addWidget(open_btn)
        layout.addLayout(row)
        self.scan_table = DataTable()
        self.scan_table.doubleClicked.connect(self._open_scan_selection)
        layout.addWidget(self.scan_table, 1)

    def _build_research(self, key: str, *, backtest: bool):
        _page, layout = self._new_page(key, key)
        intro = Panel("Backtest Lab" if backtest else "Research 20Y")
        label = QtWidgets.QLabel(
            "Запускает исследовательский модуль для исторической проверки и оптимизации."
            if backtest
            else "Доступ к данным, загрузчику тиков и Research Lab."
        )
        label.setWordWrap(True)
        label.setObjectName("Muted")
        intro.layout_box.addWidget(label)
        buttons = QtWidgets.QHBoxLayout()
        launch = QtWidgets.QPushButton("Открыть Research Lab")
        launch.setObjectName("Primary")
        launch.clicked.connect(self.controller._launch_research_lab)
        download = QtWidgets.QPushButton("Загрузить 20Y ticks")
        download.clicked.connect(self.controller._launch_tick_downloader)
        folder = QtWidgets.QPushButton("Папка данных")
        folder.clicked.connect(self.controller._open_research_data)
        buttons.addWidget(launch)
        buttons.addWidget(download)
        buttons.addWidget(folder)
        buttons.addStretch(1)
        intro.layout_box.addLayout(buttons)
        layout.addWidget(intro)

        safety = Panel("Validation status")
        status = QtWidgets.QLabel(
            "HEURISTIC_UNVALIDATED пакеты остаются исследовательскими. Перед REAL обязателен DEMO forward-test; "
            "правила подтверждения REAL и жесткие риск-ограничения сохранены."
        )
        status.setWordWrap(True)
        status.setStyleSheet(f"color: {AMBER};")
        safety.layout_box.addWidget(status)
        layout.addWidget(safety)
        layout.addStretch(1)

    def _build_logs(self):
        _page, layout = self._new_page("Logs", "Logs")
        tabs = QtWidgets.QTabWidget()
        for title, attr in [("Analytics", "analytics_tree"), ("Events", "alert_tree"), ("Calendar", "cal_tree")]:
            table = DataTable()
            tabs.addTab(table, title)
            self._table_map[f"Logs/{title}"] = (table, attr)
        layout.addWidget(tabs, 1)
        row = QtWidgets.QHBoxLayout()
        sync = QtWidgets.QPushButton("Синхронизировать историю брокера")
        sync.clicked.connect(self.controller._sync_broker_history_ui)
        export = QtWidgets.QPushButton("Экспортировать отчет")
        export.clicked.connect(self.controller._export_detailed_report)
        folder = QtWidgets.QPushButton("Папка отчетов")
        folder.clicked.connect(self.controller._open_report_folder)
        row.addWidget(sync)
        row.addWidget(export)
        row.addWidget(folder)
        row.addStretch(1)
        layout.addLayout(row)

    def _build_settings(self):
        _page, layout = self._new_page("Settings", "Настройки")
        tabs = QtWidgets.QTabWidget()
        tabs.addTab(self._execution_settings(), "Исполнение сигнала")
        tabs.addTab(self._simple_settings(), "Простой режим")
        tabs.addTab(self._mtf_settings(), "Таймфреймы")
        tabs.addTab(self._luiza_settings(), "Стратегия Luiza")
        tabs.addTab(self._interface_settings(), "Интерфейс")
        tabs.addTab(self._advanced_settings(), "Все параметры")
        layout.addWidget(tabs, 1)

    def _execution_settings(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        outer = QtWidgets.QVBoxLayout(page)
        self.execution_readiness_overview = QtWidgets.QLabel()
        self.execution_readiness_overview.setWordWrap(True)
        outer.addWidget(self.execution_readiness_overview)

        columns = QtWidgets.QHBoxLayout()
        columns.setSpacing(10)
        self.execution_checks: dict[str, QtWidgets.QCheckBox] = {}
        self.execution_numbers: dict[str, QtWidgets.QDoubleSpinBox | QtWidgets.QSpinBox] = {}
        self.execution_choices: dict[str, QtWidgets.QComboBox] = {}

        def add_check(form: QtWidgets.QFormLayout, key: str, label: str):
            check = QtWidgets.QCheckBox(label)
            check.setChecked(bool(self.controller.s.get(key, False)))
            check.setToolTip(setting_help(key, self.controller.s.get(key)))
            check.toggled.connect(self._refresh_execution_settings_summary)
            self.execution_checks[key] = check
            form.addRow("", check)

        def add_number(
            form: QtWidgets.QFormLayout, key: str, label: str,
            minimum: float, maximum: float, decimals: int = 2, suffix: str = "",
        ):
            if decimals == 0:
                spin: QtWidgets.QSpinBox | QtWidgets.QDoubleSpinBox = QtWidgets.QSpinBox()
                spin.setRange(int(minimum), int(maximum))
                spin.setValue(int(float(self.controller.s.get(key, minimum))))
            else:
                spin = QtWidgets.QDoubleSpinBox()
                spin.setRange(float(minimum), float(maximum))
                spin.setDecimals(decimals)
                spin.setSingleStep(0.01 if decimals >= 2 else 0.1)
                spin.setValue(float(self.controller.s.get(key, minimum)))
            if suffix:
                spin.setSuffix(suffix)
            spin.setToolTip(setting_help(key, self.controller.s.get(key)))
            self.execution_numbers[key] = spin
            form.addRow(label, spin)

        def add_choice(form: QtWidgets.QFormLayout, key: str, label: str, choices: Sequence[tuple[str, str]]):
            combo = QtWidgets.QComboBox()
            for text, value in choices:
                combo.addItem(text, value)
            current = str(self.controller.s.get(key, choices[0][1]))
            combo.setCurrentIndex(max(0, combo.findData(current)))
            combo.setToolTip(setting_help(key, current))
            combo.currentIndexChanged.connect(self._refresh_execution_settings_summary)
            self.execution_choices[key] = combo
            form.addRow(label, combo)

        # Operator-facing quick controls. These settings already existed in the
        # engine, but v10.4.2 exposes them prominently so an operator does not
        # need to hunt through the advanced parameter table.
        quick = Panel("Быстрые переключатели")
        quick_form = QtWidgets.QFormLayout()
        add_check(quick_form, "notifications_enabled", "Включить системные уведомления")
        add_check(quick_form, "notify_watch_signals", "Уведомления по торговым сигналам")
        add_check(quick_form, "notification_sound", "Звук уведомления")
        add_check(quick_form, "autotrade_require_history", "Блокировать сделки по историческому hit-rate")
        quick.layout_box.addLayout(quick_form)
        quick_note = QtWidgets.QLabel(
            "Если исторический фильтр выключен, MARK продолжает считать и показывать hit-rate, "
            "но низкая историческая срабатываемость больше не блокирует SMART MONEY / OLD MONEY. "
            "Quality, RR, spread, news, PIE, GRK и broker guards продолжают работать."
        )
        quick_note.setWordWrap(True)
        quick_note.setObjectName("Muted")
        quick.layout_box.addWidget(quick_note)

        access = Panel("1. Допуск к исполнению")
        access.setMinimumWidth(310)
        access_form = QtWidgets.QFormLayout()
        add_check(access_form, "autotrade_enabled", "Разрешить модуль AUTO")
        add_check(access_form, "deployment_matrix_enabled", "Использовать матрицу запуска")
        add_choice(access_form, "deployment_default_mode", "Режим по умолчанию", [(value, value) for value in DEPLOYMENT_MODES])
        access.layout_box.addLayout(access_form)
        strategy_title = QtWidgets.QLabel("СТРАТЕГИИ, КОТОРЫЕ МОГУТ ТОРГОВАТЬ")
        strategy_title.setObjectName("MetricTitle")
        access.layout_box.addWidget(strategy_title)
        self.execution_strategy_checks: dict[str, QtWidgets.QCheckBox] = {}
        enabled = set(self.controller.s.get("enabled_strategies", ()))
        for strategy in VALID_STRATEGIES:
            check = QtWidgets.QCheckBox(STRATEGY_NAMES_RU.get(strategy, strategy))
            check.setChecked(strategy in enabled)
            check.toggled.connect(self._refresh_execution_settings_summary)
            self.execution_strategy_checks[strategy] = check
            access.layout_box.addWidget(check)
        symbol_title = QtWidgets.QLabel("ИНСТРУМЕНТЫ AUTO")
        symbol_title.setObjectName("MetricTitle")
        access.layout_box.addWidget(symbol_title)
        symbol_grid = QtWidgets.QGridLayout()
        self.execution_symbol_checks: dict[str, QtWidgets.QCheckBox] = {}
        selected_symbols = {str(value).upper() for value in self.controller.s.get("autotrade_symbols", ())}
        for index, symbol in enumerate(self.controller.s.get("watchlist", ())):
            symbol_name = str(symbol).upper()
            check = QtWidgets.QCheckBox(symbol_name)
            check.setChecked(symbol_name in selected_symbols)
            check.toggled.connect(self._refresh_execution_settings_summary)
            self.execution_symbol_checks[symbol_name] = check
            symbol_grid.addWidget(check, index // 3, index % 3)
        access.layout_box.addLayout(symbol_grid)
        select_buttons = QtWidgets.QHBoxLayout()
        select_all = QtWidgets.QPushButton("Выбрать все")
        select_all.clicked.connect(lambda: self._set_execution_symbols_checked(True))
        clear_all = QtWidgets.QPushButton("Снять все")
        clear_all.clicked.connect(lambda: self._set_execution_symbols_checked(False))
        select_buttons.addWidget(select_all)
        select_buttons.addWidget(clear_all)
        access.layout_box.addLayout(select_buttons)
        columns.addWidget(access, 1)

        filters = Panel("2. Фильтры сигнала")
        filters.setMinimumWidth(330)
        filter_form = QtWidgets.QFormLayout()
        add_number(filter_form, "autotrade_min_quality", "Quality AUTO", 0, 100, 0, "%")
        add_number(filter_form, "autotrade_min_rr", "Минимальный RR", 0, 20, 2)
        add_number(filter_form, "autotrade_min_history_rate", "Порог historical hit-rate", 0, 100, 1, "%")
        add_number(filter_form, "autotrade_min_history_sample", "Мин. исторических наблюдений", 0, 100000, 0)
        add_number(filter_form, "grid_min_quality", "Grid quality", 0, 100, 0, "%")
        add_number(filter_form, "grid_max_spread_pct", "Grid: максимальный spread", 0, 10, 3, "%")
        add_check(filter_form, "grid_pause_news", "Grid: пауза около новостей")
        add_number(filter_form, "hare_min_quality", "HARE quality", 0, 100, 0, "%")
        add_number(filter_form, "hare_max_spread_pct", "HARE: максимальный spread", 0, 10, 3, "%")
        add_check(filter_form, "hare_pause_news", "HARE: пауза около новостей")
        add_number(filter_form, "luiza_min_quality", "Luiza quality", 0, 100, 0, "%")
        add_number(filter_form, "luiza_max_spread_pct", "Luiza: максимальный spread", 0, 10, 3, "%")
        add_check(filter_form, "luiza_pause_news", "Luiza: пауза около новостей")
        add_number(filter_form, "max_spread_pct", "Максимальный spread", 0, 10, 3, "%")
        add_check(filter_form, "autotrade_block_news", "Блокировать около новостей")

        def sync_history_filter_controls(enabled: bool):
            for key in ("autotrade_min_history_rate", "autotrade_min_history_sample"):
                control = self.execution_numbers.get(key)
                if control is not None:
                    control.setEnabled(bool(enabled))

        self.execution_checks["autotrade_require_history"].toggled.connect(sync_history_filter_controls)
        sync_history_filter_controls(self.execution_checks["autotrade_require_history"].isChecked())
        filters.layout_box.addLayout(filter_form)
        filter_note = QtWidgets.QLabel(
            "Quality 100% не означает автоматическое исполнение: RR, history, spread, news, матрица, PIE и GRK проверяются отдельно."
        )
        filter_note.setWordWrap(True)
        filter_note.setObjectName("Muted")
        filters.layout_box.addWidget(filter_note)
        columns.addWidget(filters, 1)

        risk = Panel("3. Объём и риск-блокировки")
        risk.setMinimumWidth(330)
        risk_form = QtWidgets.QFormLayout()
        add_choice(risk_form, "position_sizing", "Расчёт объёма", SETTING_CHOICES_RU["position_sizing"])
        add_number(risk_form, "simple_min_lot", "Минимальный lot", 0.001, 100, 3, " lot")
        add_number(risk_form, "fixed_lot", "Фиксированный lot", 0.001, 100, 3, " lot")
        add_number(risk_form, "portfolio_risk_pct", "Риск портфеля", 0.01, 10, 2, "%")
        add_number(risk_form, "risk_per_trade_pct", "Риск на сделку", 0.01, 10, 2, "%")
        add_number(risk_form, "max_risk_per_trade_pct", "Hard cap риска на сделку", 0.01, 10, 2, "%")
        add_number(risk_form, "max_open_trades", "Max открытых сделок", 0, 1000, 0)
        add_number(risk_form, "max_open_per_symbol", "Max на инструмент", 0, 100, 0)
        add_number(risk_form, "max_open_per_symbol_per_strategy", "Max стратегия/инструмент", 0, 100, 0)
        add_number(risk_form, "max_open_per_symbol_per_strategy_tf", "Max стратегия/инструмент/TF", 0, 100, 0)
        add_number(risk_form, "max_daily_trades", "Max сделок в день", 0, 10000, 0)
        add_number(risk_form, "max_margin_use_pct", "Max margin use", 0, 100, 2, "%")
        add_check(risk_form, "portfolio_intelligence_enabled", "Portfolio Intelligence включён")
        add_check(risk_form, "global_risk_kernel_enabled", "Global Risk Kernel включён")
        add_check(risk_form, "global_risk_manual_freeze", "FREEZE нового риска")
        risk.layout_box.addLayout(risk_form)
        columns.addWidget(risk, 1)

        scroll_body = QtWidgets.QWidget()
        scroll_layout = QtWidgets.QVBoxLayout(scroll_body)
        scroll_layout.setContentsMargins(0, 0, 0, 0)
        scroll_layout.setSpacing(10)
        scroll_layout.addWidget(quick)
        scroll_layout.addLayout(columns, 1)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(scroll_body)
        outer.addWidget(scroll, 1)

        buttons = QtWidgets.QHBoxLayout()
        save = QtWidgets.QPushButton("Сохранить фильтры")
        save.setObjectName("Primary")
        save.clicked.connect(self._save_execution_filters)
        prepare_demo = QtWidgets.QPushButton("Подготовить выбранное к DEMO")
        prepare_demo.clicked.connect(self._prepare_selected_demo_execution)
        prepare_real = QtWidgets.QPushButton("Подготовить выбранное к REAL")
        prepare_real.setObjectName("Stop")
        prepare_real.clicked.connect(self._prepare_selected_real_execution)
        buttons.addWidget(save)
        buttons.addWidget(prepare_demo)
        buttons.addWidget(prepare_real)
        buttons.addStretch(1)
        outer.addLayout(buttons)
        self._refresh_execution_settings_summary()
        return page

    def _simple_settings(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        box = QtWidgets.QVBoxLayout(page)
        panel = Panel("MARK 2 · простой режим")
        form = QtWidgets.QFormLayout()
        self.simple_profile = QtWidgets.QComboBox()
        self.simple_profile.addItems(["Консервативный", "Умеренный", "Агрессивный"])
        self.simple_profile.setCurrentText(str(self.controller.s.get("simple_profile", "Умеренный")))
        self.simple_horizon = QtWidgets.QComboBox()
        self.simple_horizon.addItems(["Краткосрочный", "Универсальный", "Среднесрочный", "Все таймфреймы"])
        self.simple_horizon.setCurrentText(str(self.controller.s.get("simple_horizon", "Все таймфреймы")))
        self.simple_risk = QtWidgets.QComboBox()
        self.simple_risk.addItems(["Низкий", "Средний", "Высокий"])
        self.simple_risk.setCurrentText(str(self.controller.s.get("simple_risk_level", "Средний")))
        self.simple_sizing = QtWidgets.QComboBox()
        for key, label in SIZING_NAMES_RU.items():
            self.simple_sizing.addItem(label, key)
        current_sizing = str(self.controller.s.get("position_sizing", "deposit_auto"))
        if current_sizing != "fixed_lot":
            current_sizing = "deposit_auto"
        self.simple_sizing.setCurrentIndex(max(0, self.simple_sizing.findData(current_sizing)))
        self.simple_min_lot = QtWidgets.QDoubleSpinBox()
        self.simple_min_lot.setRange(0.001, 100.0)
        self.simple_min_lot.setDecimals(3)
        self.simple_min_lot.setSingleStep(0.01)
        self.simple_min_lot.setValue(float(self.controller.s.get("simple_min_lot", 0.01)))
        self.simple_min_lot.setSuffix(" lot")
        self.simple_profile.setToolTip("Выбирает готовый набор риска и защитных ограничений.")
        self.simple_horizon.setToolTip("Выбирает таймфреймы анализа от M5 до D1.")
        self.simple_risk.setToolTip("Масштабирует риск, не ослабляя фильтры качества сигнала.")
        self.simple_sizing.setToolTip(setting_help("position_sizing"))
        self.simple_min_lot.setToolTip(setting_help("simple_min_lot"))
        form.addRow("Торговый профиль", self.simple_profile)
        form.addRow("Горизонт", self.simple_horizon)
        form.addRow("Размер риска", self.simple_risk)
        form.addRow("Расчёт объёма", self.simple_sizing)
        form.addRow("Минимальный объём сделки", self.simple_min_lot)
        panel.layout_box.addLayout(form)

        help_texts = (
            "Профиль задаёт базовый уровень риска и защитные ограничения.",
            "Горизонт выбирает набор таймфреймов, которые будут анализироваться одновременно.",
            "Размер риска масштабирует объём, но не снижает требования к качеству сигнала.",
            "Динамический режим использует риск-бюджет; фиксированный — выбранный лот.",
            "Если динамический расчёт ниже минимума, сделка блокируется: лот вверх не округляется.",
        )
        for text in help_texts:
            hint = QtWidgets.QLabel("• " + text)
            hint.setObjectName("Muted")
            hint.setWordWrap(True)
            panel.layout_box.addWidget(hint)

        strategy_panel = Panel("Стратегии простого режима")
        strategy_row = QtWidgets.QHBoxLayout()
        self.simple_strategy_checks: dict[str, QtWidgets.QCheckBox] = {}
        enabled = set(self.controller.s.get("enabled_strategies", VALID_STRATEGIES))
        for strategy in VALID_STRATEGIES:
            check = QtWidgets.QCheckBox(STRATEGY_NAMES_RU.get(strategy, strategy))
            check.setChecked(strategy in enabled)
            check.setToolTip(
                "Стратегия будет анализировать выбранные таймфреймы. AUTO всё равно требует ручного ARM."
            )
            check.toggled.connect(self._update_simple_strategy_count)
            self.simple_strategy_checks[strategy] = check
            strategy_row.addWidget(check)
        strategy_row.addStretch(1)
        strategy_panel.layout_box.addLayout(strategy_row)
        self.simple_strategy_count = QtWidgets.QLabel()
        self.simple_strategy_count.setObjectName("Muted")
        strategy_panel.layout_box.addWidget(self.simple_strategy_count)
        self._update_simple_strategy_count()
        panel.layout_box.addWidget(strategy_panel)

        apply_btn = QtWidgets.QPushButton("Применить профиль")
        apply_btn.setObjectName("Primary")
        apply_btn.clicked.connect(self._apply_simple)
        panel.layout_box.addWidget(apply_btn, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        note = QtWidgets.QLabel(
            "Настройки применяются только после нажатия кнопки. AUTO разоружается и не включается автоматически. "
            "Luiza сохраняет собственные параметры сетки и объёма."
        )
        note.setObjectName("Muted")
        note.setWordWrap(True)
        panel.layout_box.addWidget(note)
        box.addWidget(panel)
        box.addStretch(1)
        return page

    def _mtf_settings(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        box = QtWidgets.QVBoxLayout(page)
        panel = Panel("Таймфреймы каждой стратегии")
        grid = QtWidgets.QGridLayout()
        grid.addWidget(QtWidgets.QLabel("Стратегия"), 0, 0)
        for column, tf in enumerate(SUPPORTED_MTF, start=1):
            header = QtWidgets.QLabel(tf)
            header.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(header, 0, column)
        self.strategy_mtf_checks: dict[str, dict[str, QtWidgets.QCheckBox]] = {}
        strategy_tfs = self.controller.s.get("strategy_timeframes", {})
        fallback = set(self.controller.s.get("analysis_timeframes", []))
        for row_index, strategy in enumerate(VALID_STRATEGIES, start=1):
            grid.addWidget(QtWidgets.QLabel(STRATEGY_NAMES_RU.get(strategy, strategy)), row_index, 0)
            selected = set(strategy_tfs.get(strategy, fallback)) if isinstance(strategy_tfs, dict) else fallback
            checks: dict[str, QtWidgets.QCheckBox] = {}
            for column, tf in enumerate(SUPPORTED_MTF, start=1):
                check = QtWidgets.QCheckBox()
                check.setChecked(tf in selected)
                check.setToolTip(f"{strategy} · {tf}")
                checks[tf] = check
                grid.addWidget(check, row_index, column, QtCore.Qt.AlignmentFlag.AlignCenter)
            self.strategy_mtf_checks[strategy] = checks
        panel.layout_box.addLayout(grid)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        self.mtf_mode = QtWidgets.QComboBox()
        for label, value in (
            ("Независимый анализ", "INDEPENDENT"),
            ("Подтверждение несколькими TF", "CONFIRMATION"),
            ("Фильтр направления старшего TF", "TREND_FILTER"),
        ):
            self.mtf_mode.addItem(label, value)
        current_mtf_mode = str(self.controller.s.get("mtf_mode", "TREND_FILTER"))
        self.mtf_mode.setCurrentIndex(max(0, self.mtf_mode.findData(current_mtf_mode)))
        row.addWidget(QtWidgets.QLabel("Режим"))
        row.addWidget(self.mtf_mode)
        panel.layout_box.addLayout(row)
        apply_btn = QtWidgets.QPushButton("Применить MTF")
        apply_btn.setObjectName("Primary")
        apply_btn.clicked.connect(self._apply_mtf)
        panel.layout_box.addWidget(apply_btn, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        note = QtWidgets.QLabel(
            "Направленные стратегии могут обрабатывать каждый выбранный TF независимо. "
            "Grid, HARE и Luiza анализируют все выбранные TF, но запускают только самый сильный seed на символ, чтобы несколько таймфреймов не управляли одной корзиной одновременно."
        )
        note.setWordWrap(True)
        note.setObjectName("Muted")
        panel.layout_box.addWidget(note)
        box.addWidget(panel)
        box.addStretch(1)
        return page

    def _luiza_settings(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        box = QtWidgets.QVBoxLayout(page)
        panel = Panel("Luiza · самостоятельная стратегия")
        form = QtWidgets.QFormLayout()
        self.luiza_choices: dict[str, QtWidgets.QComboBox] = {}
        choice_specs = {
            "luiza_profile": [("Медленный", "SLOW"), ("Нейтральный", "NEUTRAL"), ("Агрессивный", "AGGRESSIVE"), ("Пользовательский", "CUSTOM")],
            "luiza_entry_model": [("Автоматически", "AUTO"), ("Полосы Боллинджера", "BOLLINGER"), ("Фракталы", "FRACTAL"), ("Smart Money", "SMART_MONEY"), ("Гибрид", "HYBRID")],
            "luiza_spacing_mode": [("По ATR", "ATR"), ("По Fibonacci", "FIBONACCI"), ("В пунктах", "POINTS")],
            "luiza_volume_mode": [("Линейный", "LINEAR"), ("Ограниченная прогрессия", "PROGRESSIVE")],
            "luiza_capital_source": [("Средства счёта (Equity)", "EQUITY"), ("Баланс счёта", "BALANCE"), ("Фиксированный капитал", "FIXED")],
        }
        labels = {
            "luiza_profile": "Профиль",
            "luiza_entry_model": "Модель входа",
            "luiza_spacing_mode": "Шаг корзины",
            "luiza_volume_mode": "Режим объёма",
            "luiza_capital_source": "Капитал для расчёта",
        }
        for key, values in choice_specs.items():
            combo = QtWidgets.QComboBox()
            for label, value in values:
                combo.addItem(label, value)
            current_value = str(self.controller.s.get(key, values[0][1]))
            combo.setCurrentIndex(max(0, combo.findData(current_value)))
            combo.setToolTip(setting_help(key, current_value))
            self.luiza_choices[key] = combo
            form.addRow(labels[key], combo)

        self.luiza_numbers: dict[str, QtWidgets.QDoubleSpinBox] = {}
        number_specs = [
            ("luiza_deposit_unit", "Единица депозита", 1.0, 1_000_000.0, 2),
            ("luiza_lot_per_unit", "Лот на единицу", 0.001, 100.0, 3),
            ("luiza_fixed_capital", "Фиксированный капитал", 1.0, 100_000_000.0, 2),
            ("luiza_min_quality", "Минимальное качество сигнала", 0.0, 100.0, 0),
            ("luiza_multiplier", "Множитель объёма", 1.0, 1.70, 2),
            ("luiza_max_levels", "Максимум уровней", 1.0, 8.0, 0),
            ("luiza_spacing_atr", "Шаг корзины, ATR", 0.05, 20.0, 2),
            ("luiza_step_points", "Шаг корзины, пункты", 1.0, 1_000_000.0, 0),
            ("luiza_rollback_atr", "Откат для подтверждения, ATR", 0.0, 10.0, 2),
            ("luiza_target_atr", "Цель корзины, ATR", 0.05, 20.0, 2),
            ("luiza_hard_stop_atr", "Жёсткий стоп, ATR", 0.10, 100.0, 2),
            ("luiza_max_lot", "Максимальный лот уровня", 0.001, 100.0, 3),
            ("luiza_max_basket_loss_pct", "Лимит убытка корзины, %", 0.01, 10.0, 2),
            ("luiza_max_margin_use_pct", "Лимит использования маржи, %", 0.1, 100.0, 2),
            ("luiza_max_spread_pct", "Максимальный спред, %", 0.001, 10.0, 3),
        ]
        for key, label, minimum, maximum, decimals in number_specs:
            spin = QtWidgets.QDoubleSpinBox()
            spin.setRange(minimum, maximum)
            spin.setDecimals(decimals)
            spin.setSingleStep(0.01 if decimals else 1.0)
            spin.setValue(float(self.controller.s.get(key, minimum)))
            spin.setToolTip(setting_help(key, self.controller.s.get(key, minimum)))
            self.luiza_numbers[key] = spin
            form.addRow(label, spin)

        self.luiza_checks: dict[str, QtWidgets.QCheckBox] = {}
        for key, label in [
            ("luiza_round_full_units", "Только полные единицы депозита"),
            ("luiza_allow_long", "Разрешить LONG"),
            ("luiza_allow_short", "Разрешить SHORT"),
            ("luiza_allow_countertrend", "Разрешить вход против тренда"),
            ("luiza_rollback_enabled", "Требовать подтверждение отката"),
            ("luiza_rollback_candle", "Требовать разворотную свечу"),
            ("luiza_pause_news", "Пауза около важных новостей"),
        ]:
            check = QtWidgets.QCheckBox(label)
            check.setChecked(bool(self.controller.s.get(key, False)))
            check.setToolTip(setting_help(key, self.controller.s.get(key, False)))
            self.luiza_checks[key] = check
            form.addRow("", check)
        panel.layout_box.addLayout(form)
        warning = QtWidgets.QLabel(
            "По умолчанию: 0.01 lot на каждые полные $100 equity. Примеры: $100 → 0.01, $500 → 0.05, $1000 → 0.10. "
            "Это базовый L0 до нормализации брокера и защитных ограничений; прогрессия может увеличить следующие уровни."
        )
        warning.setWordWrap(True)
        warning.setStyleSheet(f"color: {AMBER};")
        panel.layout_box.addWidget(warning)
        apply_profile = QtWidgets.QPushButton("Загрузить выбранный профиль")
        apply_profile.clicked.connect(self._load_luiza_profile)
        save = QtWidgets.QPushButton("Сохранить Luiza")
        save.setObjectName("Primary")
        save.clicked.connect(self._save_luiza)
        buttons = QtWidgets.QHBoxLayout()
        buttons.addWidget(apply_profile)
        buttons.addWidget(save)
        buttons.addStretch(1)
        panel.layout_box.addLayout(buttons)
        box.addWidget(panel)
        box.addStretch(1)
        return page

    def _interface_settings(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        box = QtWidgets.QVBoxLayout(page)
        panel = Panel("Оформление терминала")
        form = QtWidgets.QFormLayout()
        self.theme_combo = QtWidgets.QComboBox()
        for key, label in THEME_NAMES_RU.items():
            self.theme_combo.addItem(label, key)
        current = str(self.controller.s.get("ui_theme", "BLACK")).upper()
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(current)))
        self.sidebar_start_expanded = QtWidgets.QCheckBox("Запускать терминал с расширенным левым меню")
        self.sidebar_start_expanded.setChecked(bool(self.controller.s.get("sidebar_expanded", True)))
        form.addRow("Цветовая тема", self.theme_combo)
        form.addRow("Левое меню", self.sidebar_start_expanded)
        panel.layout_box.addLayout(form)

        descriptions = QtWidgets.QLabel(
            "Белая — светлый рабочий интерфейс. Зелёная — тёмная тема с зелёным акцентом. "
            "Жёлтая — тёмная тема с золотистым акцентом. Чёрная — базовая контрастная тема MARK 2.\n\n"
            "Тема и ширина меню относятся только к оформлению и не меняют стратегии, заявки или лимиты риска."
        )
        descriptions.setWordWrap(True)
        descriptions.setObjectName("Muted")
        panel.layout_box.addWidget(descriptions)
        apply_btn = QtWidgets.QPushButton("Применить оформление")
        apply_btn.setObjectName("Primary")
        apply_btn.clicked.connect(self._apply_interface_settings)
        panel.layout_box.addWidget(apply_btn, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        box.addWidget(panel)
        box.addStretch(1)
        return page

    def _advanced_settings(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        search = QtWidgets.QLineEdit()
        search.setPlaceholderText("Фильтр параметров…")
        layout.addWidget(search)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        content = QtWidgets.QWidget()
        self.advanced_form = QtWidgets.QFormLayout(content)
        self.advanced_form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        self.advanced_form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop)
        for key in sorted(self.controller.s):
            value = self.controller.s[key]
            editor = self._make_advanced_setting_editor(key, value)
            editor.setProperty("setting_key", key)
            title = setting_title(key)
            help_text = setting_help(key, value)
            label = QtWidgets.QLabel(f"<b>{title}</b><br><span style='font-size:10px'>{help_text}</span>")
            label.setTextFormat(QtCore.Qt.TextFormat.RichText)
            label.setWordWrap(True)
            label.setMinimumWidth(390)
            label.setMaximumWidth(520)
            label.setToolTip(f"Технический ключ: {key}\n{help_text}")
            editor.setToolTip(f"{title}\n{help_text}\nТехнический ключ: {key}")
            self._setting_editors[key] = editor
            self._setting_labels[key] = label
            self._setting_search_text[key] = f"{title} {help_text} {key}".lower()
            self.advanced_form.addRow(label, editor)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        row = QtWidgets.QHBoxLayout()
        apply_btn = QtWidgets.QPushButton("Сохранить настройки")
        apply_btn.setObjectName("Primary")
        apply_btn.clicked.connect(self._save_advanced_settings)
        reset = QtWidgets.QPushButton("Обновить из контроллера")
        reset.clicked.connect(self._reload_advanced_settings)
        row.addWidget(apply_btn)
        row.addWidget(reset)
        row.addStretch(1)
        layout.addLayout(row)
        search.textChanged.connect(self._filter_settings)
        return page

    def _multi_choice_options(self, key: str, value: Sequence[Any]) -> list[tuple[str, str]]:
        if key == "enabled_strategies":
            return [(STRATEGY_NAMES_RU.get(item, item), item) for item in VALID_STRATEGIES]
        if key == "analysis_timeframes":
            return [(item, item) for item in SUPPORTED_MTF]
        if key in {"watchlist", "notification_symbols", "autotrade_symbols"}:
            ordered: list[str] = []
            for item in list(self.controller.s.get("watchlist", ())) + list(value or ()):
                name = str(item).strip().upper()
                if name and name not in ordered:
                    ordered.append(name)
            return [(item, item) for item in ordered]
        return []

    def _make_advanced_setting_editor(self, key: str, value: Any) -> QtWidgets.QWidget:
        if key in STRUCTURED_SETTING_ROUTES:
            return StructuredReadOnlyEditor(value, STRUCTURED_SETTING_ROUTES[key])
        choices = SETTING_CHOICES_RU.get(key)
        if choices:
            combo = QtWidgets.QComboBox()
            for label, option in choices:
                combo.addItem(str(label), option)
            index = combo.findData(value)
            if index < 0:
                combo.addItem(f"Текущее значение: {value}", value)
                index = combo.count() - 1
            combo.setCurrentIndex(index)
            return combo
        if isinstance(value, bool):
            check = QtWidgets.QCheckBox("Включено")
            check.setChecked(value)
            return check
        if isinstance(value, list):
            options = self._multi_choice_options(key, value)
            if options:
                return MultiChoiceEditor(options, value)
            editor = QtWidgets.QLineEdit(json.dumps(value, ensure_ascii=False))
            editor.setPlaceholderText("Список в формате JSON")
            return editor
        if isinstance(value, dict):
            editor = QtWidgets.QLineEdit(json.dumps(value, ensure_ascii=False))
            editor.setPlaceholderText("Словарь в формате JSON")
            return editor
        if isinstance(value, int):
            spin = QtWidgets.QSpinBox()
            spin.setRange(-2_000_000_000, 2_000_000_000)
            spin.setValue(value)
            return spin
        if isinstance(value, float):
            spin = QtWidgets.QDoubleSpinBox()
            spin.setRange(-1_000_000_000_000.0, 1_000_000_000_000.0)
            spin.setDecimals(6)
            spin.setValue(value)
            return spin
        editor = QtWidgets.QLineEdit(str(value))
        return editor

    @staticmethod
    def _advanced_editor_value(editor: QtWidgets.QWidget, original: Any) -> Any:
        if isinstance(editor, StructuredReadOnlyEditor):
            return editor.value()
        if isinstance(editor, MultiChoiceEditor):
            return editor.value()
        if isinstance(editor, QtWidgets.QComboBox):
            return editor.currentData()
        if isinstance(editor, QtWidgets.QCheckBox):
            return editor.isChecked()
        if isinstance(editor, QtWidgets.QSpinBox):
            return int(editor.value())
        if isinstance(editor, QtWidgets.QDoubleSpinBox):
            return float(editor.value())
        if isinstance(editor, QtWidgets.QLineEdit):
            return _parse_number(editor.text(), original)
        return original

    @staticmethod
    def _set_advanced_editor_value(editor: QtWidgets.QWidget, value: Any):
        if isinstance(editor, StructuredReadOnlyEditor):
            editor.set_value(value)
        elif isinstance(editor, MultiChoiceEditor):
            editor.set_value(value or ())
        elif isinstance(editor, QtWidgets.QComboBox):
            index = editor.findData(value)
            if index < 0:
                editor.addItem(f"Текущее значение: {value}", value)
                index = editor.count() - 1
            editor.setCurrentIndex(index)
        elif isinstance(editor, QtWidgets.QCheckBox):
            editor.setChecked(bool(value))
        elif isinstance(editor, QtWidgets.QSpinBox):
            editor.setValue(int(value))
        elif isinstance(editor, QtWidgets.QDoubleSpinBox):
            editor.setValue(float(value))
        elif isinstance(editor, QtWidgets.QLineEdit):
            editor.setText(json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else str(value))

    # ---------- actions ----------
    def open_multi_accounts(self):
        dialog = MultiAccountDialog(self.controller, self)
        dialog.exec()
        self._sync_status()

    def show_page(self, key: str):
        if key not in self._pages:
            return
        self.stack.setCurrentIndex(self._pages[key])
        self.page_title.setText(PAGE_TITLES_RU.get(key, key))
        for button in self._nav_buttons:
            button.setChecked(button.property("page_key") == key)
        self._sync_tables(force=True)

    def open_connection(self):
        if self.controller.connected:
            answer = QtWidgets.QMessageBox.question(self, "xAPI", "Отключиться от текущей xAPI-сессии?")
            if answer == QtWidgets.QMessageBox.StandardButton.Yes:
                self.controller.disconnect_api()
            return
        dialog = ConnectionDialog(self.controller, self)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self._connecting = True
            self.connection_badge.setText("● CONNECTING…")
            self.connection_badge.setStyleSheet(f"color: {AMBER}; padding: 0 7px; font-weight: 700;")
            self.system_status.setText("XAPI AUTHORIZATION IN PROGRESS")
            write_event("xAPI authorization requested", f"mode={dialog.mode.currentText()}")
            try:
                dialog.apply()
            except Exception as exc:
                self.show_runtime_error("xapi-authorization-start", exc)

    def show_runtime_error(self, context: str, error: BaseException):
        path = CRASH_LOG
        if context not in self._runtime_error_contexts:
            path = write_crash(context, error)
            self._runtime_error_contexts.add(context)
        self._connecting = False
        self.connection_badge.setText("● CONNECTION ERROR")
        self.connection_badge.setStyleSheet(f"color: {RED}; padding: 0 7px; font-weight: 700;")
        self.system_status.setText(f"ERROR · LOG: {path}")
        if self._runtime_error_shown:
            return
        self._runtime_error_shown = True
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Icon.Critical)
        box.setWindowTitle("MARK 2 PRO")
        box.setText("Ошибка интерфейса перехвачена — терминал продолжит работу.")
        box.setInformativeText(f"{error}\n\nЖурнал: {path}")
        box.setModal(False)
        box.show()
        self._runtime_error_box = box

    def _symbol_changed(self, value: str):
        if not value:
            return
        self.controller.symbol.set(value)
        if self.controller.connected:
            self.controller.refresh_symbol()

    def _execution_tf_changed(self, value: str):
        self.controller.execution_tf.set(value)
        try:
            self.controller.s["execution_period"] = PERIODS[value]
        except KeyError:
            pass
        if self.controller.connected:
            self.controller.refresh_symbol()

    def _strategy_changed(self, value: str):
        if not value:
            return
        self.controller.strategy.set(value)
        self.controller._strategy_changed()

    def _monitor_changed(self, enabled: bool):
        self.controller.monitor_var.set(bool(enabled))
        self.controller._monitor_changed()

    def _reload_deployment_matrix(self):
        rows = deployment_rows(self.controller.s)
        self._deployment_mode_widgets.clear()
        self.deployment_table.setUpdatesEnabled(False)
        self.deployment_table.clearContents()
        self.deployment_table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            for column, key in enumerate(("strategy", "symbol", "timeframe")):
                item = QtWidgets.QTableWidgetItem(str(row[key]))
                item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
                self.deployment_table.setItem(row_index, column, item)
            mode = QtWidgets.QComboBox()
            mode.addItems(list(DEPLOYMENT_MODES))
            mode.setCurrentText(str(row["mode"]))
            mode.setProperty("deployment_key", str(row["key"]))
            mode.setProperty("strategy", str(row["strategy"]))
            mode.setProperty("symbol", str(row["symbol"]))
            mode.setProperty("timeframe", str(row["timeframe"]))
            self.deployment_table.setCellWidget(row_index, 3, mode)
            self._deployment_mode_widgets[str(row["key"])] = mode
        self.deployment_table.setUpdatesEnabled(True)

    def _apply_bulk_deployment_mode(self):
        strategy = self.deployment_strategy_filter.currentText()
        symbol = self.deployment_symbol_filter.currentText()
        timeframe = self.deployment_tf_filter.currentText()
        mode = self.deployment_bulk_mode.currentText()
        changed = 0
        for combo in self._deployment_mode_widgets.values():
            if strategy != "ВСЕ СТРАТЕГИИ" and combo.property("strategy") != strategy:
                continue
            if symbol != "ВСЕ ИНСТРУМЕНТЫ" and combo.property("symbol") != symbol:
                continue
            if timeframe != "ВСЕ TF" and combo.property("timeframe") != timeframe:
                continue
            combo.setCurrentText(mode)
            changed += 1
        self.statusBar().showMessage(
            f"Режим {mode} назначен строкам: {changed}. Нажмите «Сохранить матрицу».", 5000
        )

    def _save_deployment_matrix(self):
        enabled = self.deployment_enabled.isChecked()
        if not enabled:
            answer = QtWidgets.QMessageBox.question(
                self,
                "Deployment Matrix",
                "Отключение матрицы вернет legacy-поведение без потолка OFF/SHADOW/DEMO. Продолжить?",
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                self.deployment_enabled.setChecked(True)
                return
        matrix = sanitize_matrix({key: combo.currentText() for key, combo in self._deployment_mode_widgets.items()})
        self.controller.s["deployment_matrix_enabled"] = enabled
        self._push_setting_to_legacy("deployment_matrix_enabled", enabled)
        try:
            self.controller.apply_deployment_matrix(matrix)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Deployment Matrix", f"Матрица не сохранена: {exc}")
            return
        self._reload_advanced_settings()
        self.statusBar().showMessage("Матрица сохранена; AUTO разоружен", 4500)

    def _global_freeze_changed(self, frozen: bool):
        try:
            self.controller.set_global_risk_freeze(bool(frozen))
        except Exception as exc:
            self.global_freeze.blockSignals(True)
            self.global_freeze.setChecked(not frozen)
            self.global_freeze.blockSignals(False)
            QtWidgets.QMessageBox.warning(self, "Global Risk", f"FREEZE не изменен: {exc}")
            return
        self._reload_advanced_settings()
        self._sync_strategy_control()
        self.statusBar().showMessage(
            "FREEZE активен: новый риск заблокирован; открытые позиции продолжают сопровождаться"
            if frozen else "FREEZE снят; AUTO остается разоружен",
            6000,
        )

    def _save_global_risk_limits(self):
        brake = self._risk_limit_editors["global_risk_margin_brake_pct"].value()
        stop = self._risk_limit_editors["global_risk_margin_stop_pct"].value()
        if stop > 0 and brake > stop:
            QtWidgets.QMessageBox.warning(self, "Global Risk", "Margin brake не может быть выше margin stop.")
            return
        values: dict[str, Any] = {}
        integer_keys = {"global_risk_consecutive_loss_limit", "global_risk_loss_cooldown_min", "global_risk_account_consecutive_loss_limit", "global_risk_account_loss_cooldown_min"}
        for key, editor in self._risk_limit_editors.items():
            values[key] = int(editor.value()) if key in integer_keys else float(editor.value())
        values["global_risk_block_missing_stop"] = self.risk_block_missing_stop.isChecked()
        values["global_risk_freeze_on_critical_anomaly"] = self.risk_freeze_anomaly.isChecked()
        self.controller.s.update(values)
        for key, value in values.items():
            self._push_setting_to_legacy(key, value)
        self.controller.global_risk_kernel.invalidate()
        try:
            self.controller.save_settings()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Global Risk", f"Лимиты не сохранены: {exc}")
            return
        self._reload_advanced_settings()
        self.statusBar().showMessage("Глобальные лимиты сохранены; AUTO разоружен", 4500)

    def _update_simple_strategy_count(self):
        if not hasattr(self, "simple_strategy_checks") or not hasattr(self, "simple_strategy_count"):
            return
        enabled = [name for name, check in self.simple_strategy_checks.items() if check.isChecked()]
        names = ", ".join(STRATEGY_NAMES_RU.get(name, name) for name in enabled) or "не выбраны"
        self.simple_strategy_count.setText(f"Выбрано стратегий: {len(enabled)} · {names}")

    def _apply_interface_settings(self):
        theme_key = str(self.theme_combo.currentData() or "BLACK")
        expanded = self.sidebar_start_expanded.isChecked()
        self._set_ui_theme(theme_key)
        self._set_sidebar_expanded(expanded)
        persist_settings(self.controller.s)
        self._reload_advanced_settings()
        self.statusBar().showMessage(
            f"Оформление сохранено: {THEME_NAMES_RU.get(theme_key, theme_key)} тема", 4000
        )

    def _apply_simple(self):
        enabled = [name for name, check in self.simple_strategy_checks.items() if check.isChecked()]
        if not enabled:
            QtWidgets.QMessageBox.warning(self, "Простой режим", "Выберите хотя бы одну стратегию.")
            return
        self.controller.simple_profile_var.set(self.simple_profile.currentText())
        self.controller.simple_horizon_var.set(self.simple_horizon.currentText())
        self.controller.simple_risk_var.set(self.simple_risk.currentText())
        self.controller._apply_simple_profile()
        minimum_lot = float(self.simple_min_lot.value())
        sizing = str(self.simple_sizing.currentData() or "deposit_auto")
        self.controller.s["enabled_strategies"] = enabled
        self.controller.s["multi_strategy_enabled"] = True
        self.controller.s["simple_min_lot"] = minimum_lot
        self.controller.s["fixed_lot"] = minimum_lot
        self.controller.s["position_sizing"] = sizing
        if sizing == "fixed_lot":
            self.controller.s["auto_risk_from_deposit"] = False
            self.controller.s["grid_risk_from_deposit"] = False
            self.controller.s["grid_base_lot"] = minimum_lot
            self.controller.s["hare_risk_from_deposit"] = False
            self.controller.s["hare_base_lot"] = minimum_lot
        else:
            self.controller.s["auto_risk_from_deposit"] = True
            self.controller.s["grid_risk_from_deposit"] = True
            self.controller.s["hare_risk_from_deposit"] = True
        if str(self.controller.s.get("active_strategy")) not in enabled:
            self.controller.s["active_strategy"] = enabled[0]
            self._push_setting_to_legacy("active_strategy", enabled[0])
        self._push_setting_to_legacy("enabled_strategies", enabled)
        self._push_setting_to_legacy("multi_strategy_enabled", True)
        self._push_setting_to_legacy("position_sizing", sizing)
        self._push_setting_to_legacy("fixed_lot", minimum_lot)
        for key in (
            "auto_risk_from_deposit",
            "grid_risk_from_deposit",
            "grid_base_lot",
            "hare_risk_from_deposit",
            "hare_base_lot",
        ):
            self._push_setting_to_legacy(key, self.controller.s[key])
        try:
            self.controller.save_settings()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Простой режим", f"Настройки не сохранены: {exc}")
            return
        selected = set(self.controller.s.get("analysis_timeframes", []))
        for checks in self.strategy_mtf_checks.values():
            for tf, check in checks.items():
                check.setChecked(tf in selected)
        self._reload_advanced_settings()
        self.statusBar().showMessage(
            f"Профиль применён · стратегий: {len(enabled)} · минимум {minimum_lot:.3f} lot · AUTO разоружен",
            5000,
        )

    def _apply_mtf(self):
        matrix: dict[str, list[str]] = {}
        for strategy, checks in self.strategy_mtf_checks.items():
            matrix[strategy] = [tf for tf, check in checks.items() if check.isChecked()]
            if not matrix[strategy]:
                QtWidgets.QMessageBox.warning(self, "MTF", f"Выберите хотя бы один таймфрейм для {strategy}.")
                return
        selected = [tf for tf in SUPPORTED_MTF if any(tf in values for values in matrix.values())]
        for tf, var in self.controller.mtf_tf_vars.items():
            var.set(tf in selected)
        mtf_mode = str(self.mtf_mode.currentData() or "TREND_FILTER")
        self.controller.mtf_mode_var.set(mtf_mode)
        self.controller.s["analysis_timeframes"] = selected
        self.controller.s["strategy_timeframes"] = matrix
        self.controller.s["mtf_mode"] = mtf_mode
        self._push_setting_to_legacy("analysis_timeframes", selected)
        self._push_setting_to_legacy("strategy_timeframes", matrix)
        self._push_setting_to_legacy("mtf_mode", mtf_mode)
        self.controller.save_settings()
        self._reload_advanced_settings()

    def _save_luiza(self):
        values: dict[str, Any] = {
            key: str(combo.currentData() or combo.currentText()) for key, combo in self.luiza_choices.items()
        }
        for key, spin in self.luiza_numbers.items():
            current = self.controller.s.get(key)
            values[key] = int(spin.value()) if isinstance(current, int) and not isinstance(current, bool) else float(spin.value())
        values.update({key: check.isChecked() for key, check in self.luiza_checks.items()})
        self.controller.s.update(values)
        for key, value in values.items():
            self._push_setting_to_legacy(key, value)
        try:
            self.controller.save_settings()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Luiza", f"Настройки не сохранены: {exc}")
            return
        self._reload_advanced_settings()
        self.statusBar().showMessage("Настройки Luiza сохранены; AUTO разоружен", 4000)

    def _load_luiza_profile(self):
        profile = str(self.luiza_choices["luiza_profile"].currentData() or "CUSTOM")
        profiles = {
            "SLOW": {
                "luiza_volume_mode": "LINEAR", "luiza_min_quality": 82,
                "luiza_multiplier": 1.0, "luiza_max_levels": 3,
                "luiza_spacing_atr": 1.25, "luiza_rollback_atr": 0.20,
                "luiza_target_atr": 0.45, "luiza_hard_stop_atr": 5.0,
                "luiza_max_lot": 0.20, "luiza_max_basket_loss_pct": 1.25,
                "luiza_max_margin_use_pct": 10.0,
            },
            "NEUTRAL": {
                "luiza_volume_mode": "PROGRESSIVE", "luiza_min_quality": 78,
                "luiza_multiplier": 1.30, "luiza_max_levels": 4,
                "luiza_spacing_atr": 1.0, "luiza_rollback_atr": 0.15,
                "luiza_target_atr": 0.55, "luiza_hard_stop_atr": 5.5,
                "luiza_max_lot": 0.50, "luiza_max_basket_loss_pct": 2.25,
                "luiza_max_margin_use_pct": 15.0,
            },
            "AGGRESSIVE": {
                "luiza_volume_mode": "PROGRESSIVE", "luiza_min_quality": 70,
                "luiza_multiplier": 1.50, "luiza_max_levels": 5,
                "luiza_spacing_atr": 0.75, "luiza_rollback_atr": 0.10,
                "luiza_target_atr": 0.65, "luiza_hard_stop_atr": 6.5,
                "luiza_max_lot": 1.0, "luiza_max_basket_loss_pct": 3.75,
                "luiza_max_margin_use_pct": 25.0,
            },
        }
        values = profiles.get(profile)
        if not values:
            return
        for key, value in values.items():
            if key in self.luiza_numbers:
                self.luiza_numbers[key].setValue(float(value))
            elif key in self.luiza_choices:
                index = self.luiza_choices[key].findData(str(value))
                if index >= 0:
                    self.luiza_choices[key].setCurrentIndex(index)
        self.luiza_checks["luiza_allow_countertrend"].setChecked(False)
        self.statusBar().showMessage(f"Профиль {profile} загружен в форму; нажмите Сохранить Luiza", 5000)

    def _set_execution_symbols_checked(self, checked: bool):
        for control in self.execution_symbol_checks.values():
            control.blockSignals(True)
            control.setChecked(bool(checked))
            control.blockSignals(False)
        self._refresh_execution_settings_summary()

    def _execution_filter_values(self) -> dict[str, Any]:
        values: dict[str, Any] = {
            key: bool(control.isChecked()) for key, control in self.execution_checks.items()
        }
        for key, control in self.execution_numbers.items():
            original = self.controller.s.get(key)
            value = control.value()
            values[key] = int(value) if isinstance(original, int) and not isinstance(original, bool) else float(value)
        for key, control in self.execution_choices.items():
            values[key] = str(control.currentData())
        values["enabled_strategies"] = [
            strategy for strategy, control in self.execution_strategy_checks.items() if control.isChecked()
        ]
        values["autotrade_symbols"] = [
            symbol for symbol, control in self.execution_symbol_checks.items() if control.isChecked()
        ]
        return values

    def _refresh_execution_settings_summary(self, *_args):
        if not hasattr(self, "execution_readiness_overview"):
            return
        enabled = [name for name, control in self.execution_strategy_checks.items() if control.isChecked()]
        symbols = [name for name, control in self.execution_symbol_checks.items() if control.isChecked()]
        blockers = []
        notes = []
        if not bool(getattr(self.controller, "connected", False)):
            blockers.append("нет подключения xAPI")
        if not self.execution_checks["autotrade_enabled"].isChecked():
            blockers.append("модуль AUTO выключен")
        if not bool(getattr(self.controller, "autotrade_armed", False)):
            blockers.append("не нажат START AUTO")
        if not enabled:
            blockers.append("не выбрана ни одна стратегия")
        if not symbols:
            blockers.append("не выбран ни один инструмент AUTO")
        if self.execution_checks["global_risk_manual_freeze"].isChecked():
            blockers.append("включён FREEZE нового риска")

        history_gate = self.execution_checks.get("autotrade_require_history")
        notes.append(
            "historical gate: " + ("ON" if history_gate is not None and history_gate.isChecked() else "OFF")
        )
        master_notifications = self.execution_checks.get("notifications_enabled")
        signal_notifications = self.execution_checks.get("notify_watch_signals")
        notify_on = bool(
            master_notifications is not None and master_notifications.isChecked()
            and signal_notifications is not None and signal_notifications.isChecked()
        )
        notes.append("signal alerts: " + ("ON" if notify_on else "OFF"))

        # Preview the exact selected AUTO scope instead of judging execution by
        # deployment_default_mode alone.  The default may remain SHADOW while
        # explicitly selected strategy/symbol/TF rows are REAL/DEMO-enabled.
        preview = dict(self.controller.s)
        preview.update(self._execution_filter_values())
        target_account = str(
            getattr(self.controller, "connected_mode", None)
            or getattr(getattr(self.controller, "mode", None), "get", lambda: preview.get("mode", "demo"))()
            or preview.get("mode", "demo")
        ).lower()
        scope = deployment_scope_summary(preview, target_account, strategies=enabled, symbols=symbols)
        if self.execution_checks["deployment_matrix_enabled"].isChecked() and scope["total"] > 0:
            target = target_account.upper()
            if scope["executable"] <= 0:
                modes = ", ".join(f"{name}={count}" for name, count in sorted(scope["modes"].items()))
                blockers.append(f"матрица: 0/{scope['total']} строк разрешают {target} ({modes})")
            elif scope["blocked"] > 0:
                notes.append(f"матрица {target}: разрешено {scope['executable']}/{scope['total']} строк")
            else:
                notes.append(f"матрица {target}: разрешено {scope['executable']}/{scope['total']} строк")

        suffix = (" · " + "; ".join(notes)) if notes else ""
        if blockers:
            text = "ИСПОЛНЕНИЕ СЕЙЧАС МОЖЕТ БЫТЬ ЗАБЛОКИРОВАНО: " + "; ".join(blockers) + suffix
            color = RED
        else:
            text = (
                f"КОНФИГУРАЦИЯ ГОТОВА К ПРОВЕРКЕ: стратегий {len(enabled)}, инструментов {len(symbols)}{suffix}. "
                "После сохранения всё равно нужны xAPI, START AUTO, PIE/GRK ALLOW и broker guards."
            )
            color = GREEN
        self.execution_readiness_overview.setText(text)
        self.execution_readiness_overview.setStyleSheet(
            f"color: {color}; background: {PANEL_2}; border: 1px solid {color}; "
            "border-radius: 6px; padding: 9px; font-weight: 700;"
        )

    def _save_execution_filters(self, *_args, show_message: bool = True) -> bool:
        values = self._execution_filter_values()
        if not values["enabled_strategies"]:
            QtWidgets.QMessageBox.warning(self, "Исполнение сигнала", "Выберите хотя бы одну стратегию.")
            return False
        if bool(values.get("autotrade_enabled")) and not values["autotrade_symbols"]:
            QtWidgets.QMessageBox.warning(self, "Исполнение сигнала", "Для AUTO выберите хотя бы один инструмент.")
            return False
        previous = dict(self.controller.s)
        try:
            self.controller.s.update(values)
            for key, value in values.items():
                self._push_setting_to_legacy(key, value)
            if hasattr(self.controller, "global_risk_kernel"):
                self.controller.global_risk_kernel.invalidate()
            self.controller.save_settings()
        except Exception as exc:
            self.controller.s.clear()
            self.controller.s.update(previous)
            for key, value in previous.items():
                self._push_setting_to_legacy(key, value)
            QtWidgets.QMessageBox.warning(self, "Исполнение сигнала", f"Не удалось сохранить фильтры:\n{exc}")
            return False
        self._reload_deployment_matrix()
        self._refresh_execution_settings_summary()
        if show_message:
            QtWidgets.QMessageBox.information(
                self,
                "Исполнение сигнала",
                "Фильтры сохранены. AUTO разоружён; для запуска снова нажмите START AUTO.",
            )
        return True

    def _prepare_selected_demo_execution(self):
        strategies = [name for name, control in self.execution_strategy_checks.items() if control.isChecked()]
        symbols = [name for name, control in self.execution_symbol_checks.items() if control.isChecked()]
        if not strategies or not symbols:
            QtWidgets.QMessageBox.warning(
                self, "Подготовка DEMO", "Выберите хотя бы одну стратегию и один инструмент AUTO."
            )
            return
        answer = QtWidgets.QMessageBox.question(
            self,
            "Подготовка DEMO",
            "Включить модуль AUTO и установить режим DEMO для выбранных стратегий, инструментов и их таймфреймов?\n\n"
            "Это НЕ запускает AUTO и НЕ разрешает REAL. После сохранения потребуется отдельная кнопка START AUTO.",
        )
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self.execution_checks["autotrade_enabled"].setChecked(True)
        self.execution_checks["deployment_matrix_enabled"].setChecked(True)
        if not self._save_execution_filters(show_message=False):
            return
        matrix = sanitize_matrix(self.controller.s.get("deployment_matrix"))
        strategy_tfs = self.controller.s.get("strategy_timeframes", {})
        for strategy in strategies:
            timeframes = strategy_tfs.get(strategy, self.controller.s.get("analysis_timeframes", SUPPORTED_MTF))
            for symbol in symbols:
                for timeframe in timeframes:
                    matrix[deployment_key(strategy, symbol, timeframe)] = "DEMO"
        self.controller.s["deployment_matrix_enabled"] = True
        self._push_setting_to_legacy("deployment_matrix_enabled", True)
        self.controller.apply_deployment_matrix(matrix)
        self._reload_deployment_matrix()
        self._refresh_execution_settings_summary()
        QtWidgets.QMessageBox.information(
            self,
            "Подготовка DEMO завершена",
            f"DEMO разрешён для {len(strategies)} стратегий и {len(symbols)} инструментов.\n"
            "Теперь подключитесь к DEMO и нажмите START AUTO. Все PIE/GRK и broker-фильтры продолжают действовать.",
        )

    def _prepare_selected_real_execution(self):
        strategies = [name for name, control in self.execution_strategy_checks.items() if control.isChecked()]
        symbols = [name for name, control in self.execution_symbol_checks.items() if control.isChecked()]
        if not strategies or not symbols:
            QtWidgets.QMessageBox.warning(
                self, "Подготовка REAL", "Выберите хотя бы одну стратегию и один инструмент AUTO."
            )
            return
        answer = QtWidgets.QMessageBox.warning(
            self,
            "Подготовка REAL",
            "Вы переводите выбранный AUTO scope в режим REAL. Это сохраняет постоянное разрешение матрицы "
            "для выбранных стратегий, инструментов и их таймфреймов.\n\n"
            "Сделка сейчас НЕ отправляется. Для фактической торговли всё равно нужны REAL xAPI-сессия, "
            "отдельный START AUTO с кодовой фразой, PIE/GRK ALLOW и все broker/strategy guards.\n\n"
            "Продолжить?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self.execution_checks["autotrade_enabled"].setChecked(True)
        self.execution_checks["deployment_matrix_enabled"].setChecked(True)
        if not self._save_execution_filters(show_message=False):
            return
        matrix, changed, total = set_deployment_scope_mode(
            self.controller.s, "REAL", strategies=strategies, symbols=symbols,
        )
        self.controller.s["deployment_matrix_enabled"] = True
        self._push_setting_to_legacy("deployment_matrix_enabled", True)
        self.controller.apply_deployment_matrix(matrix)
        self._reload_deployment_matrix()
        self._refresh_execution_settings_summary()
        QtWidgets.QMessageBox.information(
            self,
            "Подготовка REAL завершена",
            f"REAL разрешён для выбранного AUTO scope: {total} строк; изменено {changed}.\n"
            "Теперь подключитесь к REAL и нажмите START AUTO. START AUTO отдельно подтвердит реальную торговлю.",
        )

    def _filter_settings(self, term: str):
        needle = term.strip().lower()
        for key, editor in self._setting_editors.items():
            visible = not needle or needle in self._setting_search_text.get(key, key.lower())
            editor.setVisible(visible)
            label = self._setting_labels.get(key)
            if label is not None:
                label.setVisible(visible)

    def _reload_advanced_settings(self):
        for key, editor in self._setting_editors.items():
            value = self.controller.s.get(key)
            self._set_advanced_editor_value(editor, value)

    def _save_advanced_settings(self):
        parsed: dict[str, Any] = {}
        try:
            for key, editor in self._setting_editors.items():
                original = self.controller.s.get(key, "")
                parsed[key] = self._advanced_editor_value(editor, original)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Настройки", f"Некорректное значение: {exc}")
            return
        previous = dict(self.controller.s)
        try:
            self.controller.s.update(parsed)
            for key, value in parsed.items():
                self._push_setting_to_legacy(key, value)
            self.controller.save_settings()
        except Exception as exc:
            self.controller.s.clear()
            self.controller.s.update(previous)
            for key, value in previous.items():
                self._push_setting_to_legacy(key, value)
            self._reload_advanced_settings()
            QtWidgets.QMessageBox.warning(self, "Настройки", f"Настройки не сохранены:\n{exc}")
            return
        self._set_ui_theme(str(self.controller.s.get("ui_theme", "BLACK")))
        self._set_sidebar_expanded(bool(self.controller.s.get("sidebar_expanded", True)))
        if hasattr(self, "theme_combo"):
            self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(str(self.controller.s.get("ui_theme", "BLACK")))))
        self.statusBar().showMessage("Настройки сохранены", 3000)

    def _push_setting_to_legacy(self, key: str, value: Any):
        for mapping_name in ("setting_vars", "text_vars", "bool_vars", "choice_vars"):
            mapping = getattr(self.controller, mapping_name, {})
            if key in mapping:
                try:
                    mapping[key].set(value)
                except Exception:
                    pass
        if key == "watchlist" and hasattr(self.controller, "watch"):
            self.controller.watch.set(", ".join(str(v) for v in value))
        elif key == "notification_symbols" and hasattr(self.controller, "notify_symbols"):
            self.controller.notify_symbols.set(", ".join(str(v) for v in value))
        elif key == "autotrade_symbols" and hasattr(self.controller, "trade_symbols"):
            self.controller.trade_symbols.set(", ".join(str(v) for v in value))
        elif key == "demo_url" and hasattr(self.controller, "demo_url_var"):
            self.controller.demo_url_var.set(value)
        elif key == "real_url" and hasattr(self.controller, "real_url_var"):
            self.controller.real_url_var.set(value)
        elif key == "enabled_strategies":
            enabled = set(value)
            for strategy, var in getattr(self.controller, "strategy_enabled_vars", {}).items():
                var.set(strategy in enabled)
        elif key == "strategy_risk_weights":
            for strategy, var in getattr(self.controller, "strategy_weight_vars", {}).items():
                if strategy in value:
                    var.set(value[strategy])
        elif key == "analysis_timeframes":
            selected = set(value)
            for tf, var in getattr(self.controller, "mtf_tf_vars", {}).items():
                var.set(tf in selected)
        elif key == "mtf_mode" and hasattr(self.controller, "mtf_mode_var"):
            self.controller.mtf_mode_var.set(value)
        elif key == "mode":
            self.controller.mode.set(value)
        elif key == "active_strategy":
            self.controller.strategy.set(value)
        elif key in {"macro_period", "context_period", "execution_period"}:
            target = {
                "macro_period": self.controller.macro_tf,
                "context_period": self.controller.context_tf,
                "execution_period": self.controller.execution_tf,
            }[key]
            period = next((name for name, minutes in PERIODS.items() if int(minutes) == int(value)), None)
            if period:
                target.set(period)
        elif key == "simple_profile" and hasattr(self.controller, "simple_profile_var"):
            self.controller.simple_profile_var.set(value)
        elif key == "simple_horizon" and hasattr(self.controller, "simple_horizon_var"):
            self.controller.simple_horizon_var.set(value)
        elif key == "simple_risk_level" and hasattr(self.controller, "simple_risk_var"):
            self.controller.simple_risk_var.set(value)

    def _select_legacy_algorithm(self) -> bool:
        row = self.strategy_table.currentRow()
        if row < 0:
            QtWidgets.QMessageBox.information(self, "Алгоритмы", "Выберите алгоритм в таблице.")
            return False
        first = self.strategy_table.item(row, 0)
        if not first:
            return False
        package_id = first.text()
        tree = self.controller.algo_tree
        for item_id in tree.get_children():
            values = tree.item(item_id, "values")
            if values and str(values[0]) == package_id:
                tree.selection_set(item_id)
                tree.focus(item_id)
                return True
        return False

    def _activate_selected_algorithm(self):
        if self._select_legacy_algorithm():
            self.controller._activate_algorithm()
            self._sync_tables(force=True)

    def _deactivate_selected_algorithm(self):
        if self._select_legacy_algorithm():
            self.controller._deactivate_algorithm()
            self._sync_tables(force=True)

    def _export_selected_algorithm(self):
        if self._select_legacy_algorithm():
            self.controller._export_current_algorithm()

    def _apply_genome(self):
        self.controller.s["strategy_genome_enabled"] = self.genome_enabled.isChecked()
        self.controller.s["genome_luiza_style"] = self.luiza_style.currentText()
        if hasattr(self.controller, "genome_style_var"):
            self.controller.genome_style_var.set(self.luiza_style.currentText())
        self._push_setting_to_legacy("strategy_genome_enabled", self.genome_enabled.isChecked())
        self._push_setting_to_legacy("genome_luiza_style", self.luiza_style.currentText())
        self.controller.save_settings()
        self.controller._preview_genome()

    def _save_enabled_strategies(self):
        enabled = [name for name, check in self.strategy_enabled_checks.items() if check.isChecked()]
        if not enabled:
            QtWidgets.QMessageBox.warning(self, "Strategies", "Выберите хотя бы одну стратегию.")
            return
        self.controller.s["enabled_strategies"] = enabled
        self._push_setting_to_legacy("enabled_strategies", enabled)
        try:
            self.controller.save_settings()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Strategies", str(exc))
            return
        self.statusBar().showMessage("Набор стратегий сохранен; AUTO разоружен", 4000)

    def _open_scan_selection(self, *_args):
        row_index = self.scan_table.currentRow()
        tree = self.controller.scan_tree
        children = list(tree.get_children())
        if row_index < 0 or row_index >= len(children):
            return
        item_id = children[row_index]
        tree.selection_set(item_id)
        self.controller._scanner_open(None)
        self.show_page("Charts")

    def _shadow_mode_changed(self, checked: bool):
        self.controller.s["shadow_mode_enabled"] = bool(checked)
        if "shadow_mode_enabled" in self.controller.bool_vars:
            self.controller.bool_vars["shadow_mode_enabled"].set(bool(checked))
        try:
            self.controller.save_settings()
            self.statusBar().showMessage(
                "Shadow Mode включен" if checked else "Shadow Mode выключен", 3500
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Shadow Mode", str(exc))

    def _refresh_forensic_ui(self):
        self._apply_audit_filters(show_status=False)

    def _apply_audit_filters(self, *_args, show_status: bool = True) -> bool:
        date_from = self.audit_date_from.date()
        date_to = self.audit_date_to.date()
        if date_from > date_to:
            QtWidgets.QMessageBox.warning(
                self, "Shadow и аудит", "Дата начала не может быть позже даты окончания."
            )
            return False
        self.controller.s["audit_history_date_from"] = date_from.toString("yyyy-MM-dd")
        self.controller.s["audit_history_date_to"] = date_to.toString("yyyy-MM-dd")
        self.controller.s["audit_terminal_trades_only"] = bool(self.audit_terminal_only.isChecked())
        # Analytics-only preferences are persisted directly: applying a report
        # filter must never arm, disarm or otherwise alter live execution state.
        persist_settings(self.controller.s)
        self._last_forensic_sync_ms = 0
        self.controller._refresh_forensic_tables()
        self._sync_tables(force=True)
        self._sync_forensic()
        if show_status:
            scope = "только MARK 2" if self.audit_terminal_only.isChecked() else "все сделки брокера"
            self.statusBar().showMessage(
                f"История: {date_from.toString('dd.MM.yyyy')}–{date_to.toString('dd.MM.yyyy')} UTC · {scope}",
                5000,
            )
        return True

    def _reconcile_forensic_period(self, *_args):
        if self._apply_audit_filters(show_status=False):
            self.controller._reconcile_forensic_ui()

    def _export_forensic_excel(self, *_args):
        if not self._apply_audit_filters(show_status=False):
            return
        date_from = self.audit_date_from.date().toString("yyyy-MM-dd")
        date_to = self.audit_date_to.date().toString("yyyy-MM-dd")
        report_dir = Path(self.controller.analytics.db_path).parent / "reports"
        report_dir.mkdir(parents=True, exist_ok=True)
        default_path = report_dir / f"MARK2_AUDIT_{date_from}_{date_to}.xlsx"
        path, _selected = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Выгрузить детализированный отчёт",
            str(default_path),
            "Excel (*.xlsx)",
        )
        if not path:
            return
        if Path(path).suffix.lower() != ".xlsx":
            path += ".xlsx"
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        try:
            meta = self.controller.export_forensic_excel(path)
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Экспорт Excel", f"Не удалось создать отчёт:\n{exc}")
            return
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        QtWidgets.QMessageBox.information(
            self,
            "Экспорт Excel",
            f"Отчёт создан:\n{path}\n\nREAL-сделок: {meta.get('real_trades', 0)}\n"
            f"Shadow-эпизодов: {meta.get('shadow_episodes', 0)}",
        )

    def _replay_selected_episode(self, *_args):
        row = self.shadow_episode_table.currentRow()
        if row < 0:
            QtWidgets.QMessageBox.information(self, "Replay", "Выберите торговый эпизод в первой таблице.")
            return
        item = self.shadow_episode_table.item(row, 0)
        episode_id = item.text().strip() if item else ""
        if not episode_id:
            return
        payload = self.controller.forensic_episode_payload(episode_id)
        if not payload.get("episode"):
            QtWidgets.QMessageBox.warning(self, "Replay", "Эпизод не найден в журнале.")
            return
        dialog = EpisodeReplayDialog(payload, self)
        dialog.exec()

    def _connect_shortcuts(self):
        QtGui.QShortcut(QtGui.QKeySequence("F5"), self, activated=self.controller.refresh_symbol)
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+K"), self, activated=self.controller.scan_watchlist)
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+L"), self, activated=self.open_connection)

    # ---------- synchronization ----------
    def sync(self):
        self.clock.setText(QtCore.QDateTime.currentDateTime().toString("HH:mm:ss"))
        chart_candles = list(getattr(self.controller.chart, "candles", []) or [])
        chart_signals = list(getattr(self.controller.chart, "signals", []) or [])
        last_candle = chart_candles[-1] if chart_candles else None
        last_signal = chart_signals[-1] if chart_signals else None
        signature = (
            self.controller.connected,
            self.controller.autotrade_armed,
            len(chart_candles),
            getattr(last_candle, "time_ms", None),
            getattr(last_candle, "close", None),
            len(chart_signals),
            getattr(last_signal, "side", None),
            getattr(last_signal, "score", None),
            getattr(self.controller.chart, "symbol", ""),
            getattr(self.controller.chart, "bias", ""),
            _tk_value(self.controller.symbol, ""),
            _tk_value(self.controller.strategy, ""),
            getattr(self.controller.last_analysis, "alignment", None),
            len(getattr(self.controller.scan_tree, "get_children", lambda: [])()),
            len(getattr(self.controller.trade_tree, "get_children", lambda: [])()),
        )
        if signature != self._last_signature:
            self._last_signature = signature
            self._sync_all(force=True)
        else:
            self._sync_status()
            self._sync_strategy_control()
            self._sync_forensic()

    def _sync_all(self, force: bool = False):
        self._sync_status()
        self._sync_chart()
        self._sync_signal()
        self.controller._refresh_forensic_tables()
        self._sync_tables(force=force)
        self._sync_portfolio()
        self._sync_strategy_control()
        self._sync_forensic()

    def _sync_status(self):
        connected = bool(self.controller.connected)
        degraded = bool(getattr(self.controller, "_connection_degraded", False))
        mode = _tk_value(self.controller.mode, "demo").upper()
        self.mode_badge.setText(mode)
        if degraded:
            self._connecting = False
            remaining = max(
                0,
                int(math.ceil(float(getattr(self.controller, "_reconnect_next_at", 0) or 0)
                              - QtCore.QDateTime.currentSecsSinceEpoch())),
            )
            suffix = f" · повтор через {remaining} сек." if remaining else " · подключение…"
            self.connection_badge.setText("● RECONNECTING")
            self.connection_badge.setStyleSheet(f"color: {AMBER}; padding: 0 7px; font-weight: 700;")
            self.system_status.setText("XAPI ВРЕМЕННО НЕДОСТУПЕН · НОВЫЕ ЗАЯВКИ ПРИОСТАНОВЛЕНЫ" + suffix)
            account_text = _text(self.controller.account_lbl.cget("text"), "Account —").replace("Аккаунт: ", "")
            self.side_account.setText(f"XAPI-{mode} · RECONNECTING\n{account_text}")
        elif connected:
            if not self._last_connection_state:
                write_event("xAPI authorization completed", f"mode={mode.lower()}")
            self._connecting = False
            self.connection_badge.setText("● CONNECTED")
            self.connection_badge.setStyleSheet(f"color: {GREEN}; padding: 0 7px; font-weight: 700;")
            self.system_status.setText("ALL SYSTEMS OPERATIONAL · XAPI CONNECTED")
            self.side_account.setText(f"XAPI-{mode}  ·  LIVE\n{_text(self.controller.account_lbl.cget('text')).replace('Аккаунт: ', '')}")
        else:
            if self._connecting:
                self.connection_badge.setText("● CONNECTING…")
                self.connection_badge.setStyleSheet(f"color: {AMBER}; padding: 0 7px; font-weight: 700;")
                self.system_status.setText("XAPI AUTHORIZATION IN PROGRESS")
            else:
                self.connection_badge.setText("● OFFLINE")
                self.connection_badge.setStyleSheet(f"color: {MUTED}; padding: 0 7px; font-weight: 700;")
                self.system_status.setText("SYSTEM READY · SAMPLE DATA")
            self.side_account.setText("XAPI  ·  OFFLINE\nAccount —")
        secondary = self.controller.multi_accounts.snapshots() if hasattr(self.controller, "multi_accounts") else []
        total_connected = (1 if connected else 0) + sum(1 for row in secondary if row.get("connected"))
        if hasattr(self, "account_count_badge"):
            armed_count = (1 if self.controller.autotrade_armed else 0) + sum(1 for row in secondary if row.get("armed"))
            self.account_count_badge.setText(f"ACCOUNTS {total_connected} · ARMED {armed_count}")
            self.account_count_badge.setStyleSheet(f"color: {GREEN if total_connected else MUTED}; padding: 0 7px; font-weight: 700;")
        if secondary and hasattr(self, "side_account"):
            lines = [self.side_account.text()]
            for row in secondary:
                if row.get("connected"):
                    state = "ARMED" if row.get("armed") else "LIVE"
                    if row.get("degraded"): state = "DEGRADED"
                    lines.append(f"{row.get('account_id')} {row.get('label')} · {state} · {row.get('mode','').upper()} · {row.get('equity',0):,.0f}")
            self.side_account.setText("\n".join(lines[:5]))
        self._last_connection_state = connected
        self.monitor_check.blockSignals(True)
        self.monitor_check.setChecked(bool(_tk_value(self.controller.monitor_var, False)))
        self.monitor_check.blockSignals(False)

        account = _text(self.controller.account_lbl.cget("text"), "")
        equity_match = re.search(r"Equity\s+([\d ,.]+)", account)
        equity = equity_match.group(1).strip() if equity_match else "—"
        account_state = "RECONNECTING" if degraded else "CONNECTED" if connected else "NO LIVE SESSION"
        self.metrics["account"].set_value(mode if connected else "SAMPLE", account_state, AMBER if degraded else GREEN if connected else BLUE)
        self.metrics["equity"].set_value(equity, "LAST ACCOUNT EQUITY" if degraded else "ACCOUNT EQUITY" if connected else "LIVE VALUE AFTER CONNECTION")
        if degraded:
            self.metrics["auto"].set_value("PAUSED", "NEW ORDERS BLOCKED UNTIL RECONCILIATION", AMBER)
        else:
            self.metrics["auto"].set_value("ON" if self.controller.autotrade_armed else "OFF", "NEW ORDERS ENABLED" if self.controller.autotrade_armed else "NEW ORDERS BLOCKED", GREEN if self.controller.autotrade_armed else RED)
        self._refresh_execution_settings_summary()

    def _sync_chart(self):
        source_chart = self.controller.chart
        candles = list(getattr(source_chart, "candles", []) or [])
        signals = list(getattr(source_chart, "signals", []) or [])
        selected_symbol = _tk_value(self.controller.symbol, "EURUSD")
        symbol = getattr(source_chart, "symbol", "") or selected_symbol
        tf = getattr(source_chart, "execution_tf", "") or _tk_value(self.controller.execution_tf, "M15")
        bias = getattr(source_chart, "bias", "RANGE")
        regime = getattr(source_chart, "regime", "")
        levels = getattr(source_chart, "levels", {})
        max_bars = int(self.controller.s.get("chart_bars", 130))
        for chart in (self.dashboard_chart, self.full_chart):
            chart.set_market_data(candles, signals, symbol, tf, bias, regime, levels, max_bars)
        for combo in self._symbol_combos:
            combo.blockSignals(True)
            if combo.findText(selected_symbol) < 0:
                combo.addItem(selected_symbol)
            combo.setCurrentText(selected_symbol)
            combo.blockSignals(False)
        strategy = _tk_value(self.controller.strategy, "SMART_MONEY")
        for combo in self._strategy_combos:
            combo.blockSignals(True)
            combo.setCurrentText(strategy)
            combo.blockSignals(False)
        for group in self._tf_button_groups:
            for name, button in group.items():
                button.blockSignals(True)
                button.setChecked(name == tf)
                button.blockSignals(False)

    @staticmethod
    def _readiness_symbol_matches(left: Any, right: Any) -> bool:
        a = str(left or "").strip().upper()
        b = str(right or "").strip().upper()
        return bool(a and b) and (
            a == b or a.startswith(b + ".") or a.startswith(b + "_")
            or b.startswith(a + ".") or b.startswith(a + "_")
        )

    def _readiness_for_signal(self, strategy: str, symbol: str, timeframe: str) -> Mapping[str, Any] | None:
        payloads = getattr(self.controller, "execution_readiness", {})
        if isinstance(payloads, Mapping):
            exact = payloads.get(readiness_key(strategy, symbol, timeframe))
            if isinstance(exact, Mapping):
                return exact
            for payload in reversed(list(payloads.values())):
                if not isinstance(payload, Mapping):
                    continue
                if (
                    str(payload.get("strategy", "")).upper() == str(strategy).upper()
                    and str(payload.get("timeframe", "")).upper() == str(timeframe).upper()
                    and self._readiness_symbol_matches(payload.get("symbol"), symbol)
                ):
                    return payload
        latest = getattr(self.controller, "last_execution_readiness", None)
        if isinstance(latest, Mapping) and (
            str(latest.get("strategy", "")).upper() == str(strategy).upper()
            and str(latest.get("timeframe", "")).upper() == str(timeframe).upper()
            and self._readiness_symbol_matches(latest.get("symbol"), symbol)
        ):
            return latest
        return None

    def _set_signal_execution_status(self, payload: Mapping[str, Any] | None):
        self._visible_readiness_payload = dict(payload) if isinstance(payload, Mapping) else None
        if not payload:
            text = "ИСПОЛНЕНИЕ: ожидается сигнал"
            color = MUTED
            tooltip = "После появления сигнала здесь будет показан каждый допуск к заявке."
        else:
            status = str(payload.get("status", "BLOCKED")).upper()
            summary = readiness_summary(payload, 4)
            if status == "ORDER_ACCEPTED":
                text = f"ЗАЯВКА ПРИНЯТА: {payload.get('summary', '')}".strip()
                color = GREEN
            elif status == "READY":
                text = "ГОТОВО К ИСПОЛНЕНИЮ: все известные фильтры разрешают заявку"
                color = GREEN
            elif status in {"ORDER_REJECTED", "ERROR"}:
                text = f"ИСПОЛНЕНИЕ НЕ УДАЛОСЬ: {payload.get('summary', status)}"
                color = RED
            else:
                text = "СИГНАЛ НЕ ИСПОЛНЕН:\n" + summary
                color = RED
            checks = payload.get("checks", ()) or ()
            tooltip = "\n".join(
                f"{'✓' if item.get('allowed') else '✕'} {item.get('label')}: {item.get('detail')}"
                for item in checks if isinstance(item, Mapping)
            ) or str(payload.get("summary", ""))
        self.signal_execution_status.setText(text)
        self.signal_execution_status.setToolTip(tooltip)
        self.signal_execution_status.setStyleSheet(
            f"color: {color}; background: {PANEL_2}; border: 1px solid {color}; "
            "border-radius: 6px; padding: 7px; font-size: 10px; font-weight: 700;"
        )

    def _sync_signal(self):
        source_chart = self.controller.chart
        source_candles = getattr(source_chart, "candles", [])
        analysis = self.controller.last_analysis if source_candles is self.controller.last_candles else None
        current = list(getattr(source_chart, "signals", []) or [])
        strategy = _tk_value(self.controller.strategy, "SMART_MONEY")
        self.signal_strategy.setText(strategy.replace("_", " "))
        alignment = int(getattr(analysis, "alignment", getattr(current[-1], "mtf_alignment", 0) if current else 0) or 0)
        bias = getattr(analysis, "consensus", getattr(source_chart, "bias", "RANGE"))
        regime = getattr(analysis, "regime", getattr(source_chart, "regime", ""))
        self.metrics["alignment"].set_value(f"{alignment}%" if (analysis or current) else "—", bias or "NO ANALYSIS", GREEN if alignment >= 70 else AMBER)
        self.metrics["risk"].set_value(f"{float(self.controller.s.get('portfolio_risk_pct', 0)):.2f}%", "PORTFOLIO LIMIT", AMBER)
        self.market_symbol.setText(_tk_value(self.controller.symbol, "—"))
        self.market_regime.setText(regime or "—")
        self.market_bias.setText(bias or "—")
        self.market_alignment.setText(f"{alignment}%" if (analysis or current) else "—")
        if not current:
            self.signal_side.setText("NO SETUP")
            self.signal_side.setObjectName("SignalWait")
            self.signal_side.setStyleSheet(f"color: {MUTED}; font-size: 25px; font-weight: 800;")
            self.signal_quality.setValue(0)
            self.metrics["quality"].set_value("0%", "WAITING FOR SETUP", MUTED)
            self.signal_detail.setText("Ждем подтвержденный сигнал выбранной стратегии.")
            self.signal_reason.setText(getattr(analysis, "context_text", getattr(source_chart, "context_text", "")) if (analysis or source_chart) else "")
            self._set_signal_execution_status(None)
            return
        signal = current[-1]
        side = str(signal.side).upper()
        color = GREEN if side == "LONG" else RED
        self.signal_side.setText("BUY" if side == "LONG" else "SELL")
        self.signal_side.setStyleSheet(f"color: {color}; font-size: 25px; font-weight: 800;")
        quality = int(signal.quality_pct)
        self.signal_quality.setValue(quality)
        self.metrics["quality"].set_value(f"{quality}%", f"GRADE {signal.grade}", color)
        decimals = 5 if abs(float(signal.entry)) < 100 else 2
        self.signal_detail.setText(
            f"TF {signal.timeframe}  ·  {signal.regime}  ·  RR 1:{signal.rr:.2f}\n"
            f"Entry {signal.entry:.{decimals}f}  ·  SL {signal.stop:.{decimals}f}  ·  TP {signal.target:.{decimals}f}"
        )
        factors = list(getattr(signal, "quality_factors", ()) or ())[:5]
        self.signal_reason.setText("\n".join(f"✓ {factor}" for factor in factors) or _text(getattr(signal, "reason", ""), ""))
        symbol = _tk_value(self.controller.symbol, getattr(source_chart, "symbol", ""))
        self._set_signal_execution_status(
            self._readiness_for_signal(strategy, symbol, str(getattr(signal, "timeframe", "")))
        )

    def _sync_tables(self, force: bool = False):
        del force
        trade_headers = _tree_headers(self.controller.trade_tree)
        trade_rows = _tree_rows(self.controller.trade_tree, 15)
        signal_headers = _tree_headers(self.controller.log_tree)
        signal_rows = _tree_rows(self.controller.log_tree, 15)
        self.dashboard_trades.replace(trade_headers, trade_rows, 8)
        self.dashboard_signals.replace(signal_headers, signal_rows, 8)
        for _key, (table, source_attr) in self._table_map.items():
            source = getattr(self.controller, source_attr, None)
            table.replace(_tree_headers(source), _tree_rows(source))
        self.portfolio_table.replace(_tree_headers(self.controller.portfolio_tree), _tree_rows(self.controller.portfolio_tree))
        self.strategy_table.replace(_tree_headers(self.controller.algo_tree), _tree_rows(self.controller.algo_tree))
        self.scan_table.replace(_tree_headers(self.controller.scan_tree), _tree_rows(self.controller.scan_tree))
        self.global_bias.setText(_text(self.controller.mtf_global_lbl.cget("text"), "GLOBAL BIAS: —"))

    def _sync_portfolio(self):
        self.portfolio_summary.setText(_text(self.controller.portfolio_summary_lbl.cget("text"), "PIE ожидает live-решений"))
        weights = self.controller.s.get("strategy_risk_weights", {})
        enabled = self.controller.s.get("enabled_strategies", [])
        parts = [f"{name.replace('_', ' ')} ×{float(weights.get(name, 1.0)):.2f}" for name in enabled]
        self.risk_allocation.setText(
            f"Portfolio risk {float(self.controller.s.get('portfolio_risk_pct', 0)):.2f}%  ·  "
            f"Hard cap {float(self.controller.s.get('portfolio_risk_hard_cap_pct', 0)):.2f}%\n" + "  ·  ".join(parts)
        )
        self.genome_status.setText(_text(getattr(self.controller, "genome_preview_lbl", None).cget("text") if hasattr(self.controller, "genome_preview_lbl") else "", "Текущий выбор Genome: —"))

    def _sync_strategy_control(self):
        try:
            snapshot = dict(self.controller.global_risk_snapshot() or {})
        except Exception:
            snapshot = {}
        metrics = dict(snapshot.get("metrics") or {})
        frozen = bool(self.controller.s.get("global_risk_manual_freeze", False))
        decision = "BLOCK" if frozen else str(snapshot.get("decision") or "WAIT").upper()
        multiplier = 0.0 if frozen else float(snapshot.get("risk_multiplier") or 0.0)
        color = GREEN if decision == "ALLOW" else AMBER if decision == "REDUCE" else RED if decision == "BLOCK" else MUTED
        self.global_risk_metrics["decision"].set_value(decision, f"RISK × {multiplier:.2f}", color)
        self.global_risk_metrics["daily"].set_value(
            f"{float(metrics.get('daily_loss_pct', 0)):.2f}%",
            f"LIMIT {float(self.controller.s.get('global_risk_daily_loss_pct', 0)):.2f}%",
        )
        self.global_risk_metrics["weekly"].set_value(
            f"{float(metrics.get('weekly_loss_pct', 0)):.2f}%",
            f"LIMIT {float(self.controller.s.get('global_risk_weekly_loss_pct', 0)):.2f}%",
        )
        self.global_risk_metrics["session"].set_value(
            f"{float(metrics.get('session_loss_pct', 0)):.2f}%",
            f"LIMIT {float(self.controller.s.get('global_risk_session_loss_pct', 0)):.2f}%",
        )
        self.global_risk_metrics["open_risk"].set_value(
            f"{float(metrics.get('open_risk_pct', 0)):.2f}%",
            f"{int(metrics.get('open_trades', 0))} OPEN",
        )
        self.global_risk_metrics["margin"].set_value(
            f"{float(metrics.get('margin_use_pct', 0)):.2f}%",
            f"STOP {float(self.controller.s.get('global_risk_margin_stop_pct', 0)):.2f}%",
        )
        exposure_name = str(metrics.get("largest_exposure_name") or "—")
        self.global_risk_metrics["exposure"].set_value(
            f"{float(metrics.get('largest_exposure_lots', 0)):.2f} lot", exposure_name,
        )
        reason = "Manual FREEZE is active" if frozen else str(snapshot.get("reason") or "Risk Kernel ожидает авторизованную сессию")
        anomalies = int(metrics.get("critical_anomalies", 0) or 0)
        cooldown = float(metrics.get("loss_cooldown_left_sec", 0) or 0) / 60.0
        suffix = f" · CRITICAL anomalies: {anomalies} · cooldown: {cooldown:.0f} min"
        self.global_risk_reason.setText(reason + suffix)
        self.global_freeze.blockSignals(True)
        self.global_freeze.setChecked(frozen)
        self.global_freeze.blockSignals(False)

    def _sync_forensic(self):
        now_ms = QtCore.QDateTime.currentMSecsSinceEpoch()
        if now_ms - self._last_forensic_sync_ms < 2000:
            return
        self._last_forensic_sync_ms = now_ms
        try:
            dashboard = self.controller.forensic_dashboard()
        except Exception:
            dashboard = {}
        blocked_total = sum(int(row.get("count", 0)) for row in dashboard.get("blocked_reasons", []))
        blocked_total += sum(int(row.get("count", 0)) for row in dashboard.get("risk_blocked_reasons", []))
        latest = dashboard.get("latest_reconciliation") or {}
        issue_count = int(latest.get("issues", 0) or 0)
        self.audit_metrics["episodes"].set_value(str(int(dashboard.get("episodes", 0))), "END-TO-END CHAINS")
        self.audit_metrics["shadow"].set_value(
            f"{int(dashboard.get('open_shadow',0))} / {int(dashboard.get('closed_shadow',0))}",
            f"ΣR {float(dashboard.get('shadow_net_r',0)):+.2f}", PURPLE,
        )
        broker_closed = int(dashboard.get("broker_history_closed", 0) or 0)
        fallback_closed = int(dashboard.get("episode_real_fallback", 0) or 0)
        self.audit_metrics["real"].set_value(
            str(int(dashboard.get("closed_real", 0))),
            f"NET {float(dashboard.get('real_net_profit',0)):+.2f} · broker {broker_closed} + audit {fallback_closed}",
            GREEN,
        )
        self.audit_metrics["blocked"].set_value(str(blocked_total), "PIE + GLOBAL RISK", AMBER)
        self.audit_metrics["recon"].set_value(
            str(issue_count) if latest else "—", "ISSUES" if issue_count else "MATCHED" if latest else "NOT RUN",
            RED if issue_count else GREEN if latest else MUTED,
        )
        palette = [BLUE, GREEN, AMBER, PURPLE, "#2ec4b6", "#ef476f", "#8ac926"]
        pnl = dashboard.get("pnl_by_strategy") or {}
        pnl_segments = [
            (STRATEGY_NAMES_RU.get(name, name.replace("_", " ")), abs(float(value)), GREEN if float(value) >= 0 else RED, f"{float(value):+.2f}")
            for name, value in pnl.items()
        ]
        # Give distinct colors to profitable strategies while retaining red for losses.
        pnl_segments = [
            (label, value, (palette[i % len(palette)] if not display.startswith("-") else RED), display)
            for i, (label, value, _color, display) in enumerate(pnl_segments)
        ]
        self.pnl_donut.set_data(
            pnl_segments,
            f"{float(dashboard.get('real_net_profit',0)):+.2f}",
            "Закрытые сделки за выбранный период ещё не загружены. Нажмите «Полная сверка с брокером».",
        )
        outcomes = dashboard.get("real_outcomes") or {}
        deal_segments = [
            ("Прибыльные", float(outcomes.get("WIN", 0)), GREEN, str(int(outcomes.get("WIN", 0)))),
            ("Убыточные", float(outcomes.get("LOSS", 0)), RED, str(int(outcomes.get("LOSS", 0)))),
            ("Без результата", float(outcomes.get("FLAT", 0)), MUTED, str(int(outcomes.get("FLAT", 0)))),
        ]
        total = sum(int(outcomes.get(k, 0)) for k in ("WIN", "LOSS", "FLAT"))
        self.deal_donut.set_data(
            deal_segments,
            str(total),
            "Нет закрытых REAL-сделок в синхронизированной истории брокера.",
        )

        shadow_by_strategy = dashboard.get("shadow_r_by_strategy") or {}
        shadow_pnl_segments = [
            (
                STRATEGY_NAMES_RU.get(name, name.replace("_", " ")),
                abs(float(value)),
                GREEN if float(value) >= 0 else RED,
                f"{float(value):+.2f}R",
            )
            for name, value in shadow_by_strategy.items()
        ]
        shadow_pnl_segments = [
            (label, value, (palette[i % len(palette)] if not display.startswith("-") else RED), display)
            for i, (label, value, _color, display) in enumerate(shadow_pnl_segments)
        ]
        self.shadow_pnl_donut.set_data(
            shadow_pnl_segments,
            f"{float(dashboard.get('shadow_net_r',0)):+.2f}R",
            "Нет закрытых виртуальных сделок. Shadow-эпизод закроется после достижения SL или TP.",
        )
        shadow_outcomes = dashboard.get("shadow_outcomes") or {}
        shadow_deal_segments = [
            ("Прибыльные", float(shadow_outcomes.get("WIN", 0)), GREEN, str(int(shadow_outcomes.get("WIN", 0)))),
            ("Убыточные", float(shadow_outcomes.get("LOSS", 0)), RED, str(int(shadow_outcomes.get("LOSS", 0)))),
            ("Без результата", float(shadow_outcomes.get("FLAT", 0)), MUTED, str(int(shadow_outcomes.get("FLAT", 0)))),
        ]
        shadow_total = sum(int(shadow_outcomes.get(k, 0)) for k in ("WIN", "LOSS", "FLAT"))
        self.shadow_deal_donut.set_data(
            shadow_deal_segments,
            str(shadow_total),
            "Пока нет закрытых Shadow-сделок.",
        )
        self.audit_chart_tabs.setTabText(0, f"REAL · {total} закрытых")
        self.audit_chart_tabs.setTabText(1, f"SHADOW · {shadow_total} закрытых")

        source = str(dashboard.get("real_data_source") or "NO_CLOSED_REAL_DATA")
        if total:
            source_text = (
                f"REAL: {total} закрытых · источник {source} · "
                f"дубликатов исключено {int(dashboard.get('real_duplicates_avoided',0))}."
            )
        elif latest:
            source_text = "Сверка выполнена, но закрытые сделки не найдены в выбранной истории брокера."
        else:
            source_text = "Для загрузки закрытых сделок нажмите «Полная сверка с брокером»."
        if latest:
            source_text += (
                f" Последняя сверка {latest.get('utc','')} · matched {latest.get('matched',0)} · issues {issue_count}."
            )
        period_from = str(dashboard.get("period_start_utc") or "")[:10]
        period_to_exclusive = str(dashboard.get("period_end_utc_exclusive") or "")[:10]
        scope = "только MARK 2" if dashboard.get("terminal_only", True) else "все сделки брокера"
        period_text = f" Период UTC: {period_from} — {self.audit_date_to.date().toString('yyyy-MM-dd')} · {scope}."
        self.audit_status.setText(source_text + period_text + " Shadow-контур не отправляет торговых команд.")

    def closeEvent(self, event: QtGui.QCloseEvent):
        try:
            self.controller._on_close()
        except Exception:
            try:
                self.controller.destroy()
            except Exception:
                pass
        event.accept()


@dataclass
class Runtime:
    qt: QtWidgets.QApplication
    controller: HeadlessController
    window: ProWindow
    pump_timer: QtCore.QTimer
    sync_timer: QtCore.QTimer


def _create_controller() -> HeadlessController:
    return HeadlessController()


def _install_qt_dialog_bridge(window: ProWindow):
    """Route all legacy dialogs through Qt; no Tk interpreter is constructed."""
    import app as legacy_module

    def show_message(icon, title=None, message=None, **_options):
        text = _text(message, "")
        if icon == QtWidgets.QMessageBox.Icon.Critical:
            log_text = text
            for value in (
                _tk_value(window.controller.user, ""),
                _tk_value(window.controller.password, ""),
            ):
                if value:
                    log_text = log_text.replace(str(value), "<redacted>")
            write_event("xAPI/controller error", log_text)
            window._connecting = False
        box = QtWidgets.QMessageBox(icon, _text(title, "MARK 2 PRO"), text, parent=window)
        runtime = getattr(window, "_runtime", None)
        pump = getattr(runtime, "pump_timer", None)
        restart_pump = bool(pump and pump.isActive())
        if restart_pump:
            pump.stop()
        try:
            return box.exec()
        finally:
            if restart_pump and not getattr(window.controller, "_closing", False):
                pump.start()

    legacy_module.messagebox.showerror = lambda title=None, message=None, **options: show_message(
        QtWidgets.QMessageBox.Icon.Critical, title, message, **options
    )
    legacy_module.messagebox.showwarning = lambda title=None, message=None, **options: show_message(
        QtWidgets.QMessageBox.Icon.Warning, title, message, **options
    )
    legacy_module.messagebox.showinfo = lambda title=None, message=None, **options: show_message(
        QtWidgets.QMessageBox.Icon.Information, title, message, **options
    )

    def ask_yes_no(title=None, message=None, **_options):
        answer = QtWidgets.QMessageBox.question(window, _text(title, "MARK 2 PRO"), _text(message, ""))
        return answer == QtWidgets.QMessageBox.StandardButton.Yes

    legacy_module.messagebox.askyesno = ask_yes_no

    def file_filter(options: dict[str, Any]) -> str:
        groups = []
        for label, pattern in options.get("filetypes", ()):
            groups.append(f"{label} ({pattern})")
        return ";;".join(groups) or "Все файлы (*)"

    def initial_path(options: dict[str, Any]) -> str:
        directory = _text(options.get("initialdir"), "")
        filename = _text(options.get("initialfile"), "")
        return str(Path(directory) / filename) if filename else directory

    def ask_open_filename(**options):
        path, _selected = QtWidgets.QFileDialog.getOpenFileName(
            window,
            _text(options.get("title"), "Открыть файл"),
            initial_path(options),
            file_filter(options),
        )
        return path

    def ask_save_filename(**options):
        path, _selected = QtWidgets.QFileDialog.getSaveFileName(
            window,
            _text(options.get("title"), "Сохранить файл"),
            initial_path(options),
            file_filter(options),
        )
        if path and options.get("defaultextension") and not Path(path).suffix:
            path += str(options["defaultextension"])
        return path

    def ask_string(title=None, prompt=None, **options):
        echo = (
            QtWidgets.QLineEdit.EchoMode.Password
            if options.get("show")
            else QtWidgets.QLineEdit.EchoMode.Normal
        )
        value, accepted = QtWidgets.QInputDialog.getText(
            window,
            _text(title, "MARK 2 PRO"),
            _text(prompt, ""),
            echo,
        )
        return value if accepted else None

    legacy_module.filedialog.askopenfilename = ask_open_filename
    legacy_module.filedialog.asksaveasfilename = ask_save_filename
    legacy_module.simpledialog.askstring = ask_string


def launch() -> int:
    install_exception_hooks()
    qt = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    qt.setApplicationName("MARK 2 PRO")
    qt.setApplicationVersion(VERSION)
    qt.setStyle("Fusion")

    license_info = ensure_activated()
    if license_info is None:
        return 3

    controller = _create_controller()
    qt.setStyleSheet(apply_theme_palette(str(controller.s.get("ui_theme", "BLACK"))))
    window = ProWindow(controller)
    _install_qt_dialog_bridge(window)
    write_event("Qt-only headless controller initialized")

    pump_timer = QtCore.QTimer()
    pump_timer.setInterval(40)

    def pump_controller():
        try:
            controller.run_pending()
        except Exception as exc:
            pump_timer.stop()
            if not getattr(controller, "_closing", False):
                window.show_runtime_error("controller-event-pump", exc)

    pump_timer.timeout.connect(pump_controller)
    pump_timer.start()

    sync_timer = QtCore.QTimer()
    sync_timer.setInterval(350)

    def safe_sync():
        try:
            window.sync()
        except Exception as exc:
            window.show_runtime_error("qt-state-sync", exc)

    sync_timer.timeout.connect(safe_sync)
    sync_timer.start()

    # Keep timers and controller strongly referenced for the full Qt lifecycle.
    window._runtime = Runtime(qt, controller, window, pump_timer, sync_timer)
    window.show()
    exit_code = qt.exec()
    write_event("MARK 2 PRO runtime stopped", f"exit_code={exit_code}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(launch())
