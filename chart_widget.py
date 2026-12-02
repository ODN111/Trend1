from __future__ import annotations

import tkinter as tk
from datetime import datetime
from typing import Dict, List

from models import Candle, Signal, Zone

BG = "#071423"
GRID = "#17314b"
TEXT = "#b9c7d5"
WHITE = "#f4f7fb"
GREEN = "#24c875"
RED = "#f05a67"
BLUE = "#2d8cff"
GOLD = "#d2a85d"
PURPLE = "#8e70dc"


class CandleChart(tk.Canvas):
    def __init__(self, parent, **kw):
        super().__init__(parent, bg=BG, highlightthickness=0, **kw)
        self.candles: List[Candle] = []
        self.signals: List[Signal] = []
        self.bias = "RANGE"
        self.symbol = ""
        self.execution_tf = "M15"
        self.context_text = ""
        self.regime = ""
        self.levels: Dict[str, float] = {}
        self.max_bars = 150
        self.bind("<Configure>", lambda e: self.redraw())

    def set_data(self, candles: List[Candle], signals: List[Signal], symbol: str, bias: str,
                 levels: Dict[str, float] | None = None, max_bars: int = 150,
                 execution_tf: str = "M15", context_text: str = "", regime: str = ""):
        self.candles = candles
        self.signals = signals
        self.symbol = symbol
        self.bias = bias
        self.levels = levels or {}
        self.max_bars = max(60, int(max_bars))
        self.execution_tf = execution_tf
        self.context_text = context_text
        self.regime = regime
        self.redraw()

    def _price_y(self, p, lo, hi, top, bottom):
        return top + (hi - p) / (hi - lo) * (bottom - top) if hi > lo else (top + bottom) / 2

    def redraw(self):
        self.delete("all")
        w = max(240, self.winfo_width())
        h = max(220, self.winfo_height())
        self.create_rectangle(0, 0, w, h, fill=BG, outline="")
        if not self.candles:
            self.create_text(w / 2, h / 2, text="Подключитесь к xAPI или включите пример", fill=TEXT,
                             font=("Segoe UI", 12))
            return

        bars = min(self.max_bars, max(60, int((w - 100) / 5.5)))
        cs = self.candles[-bars:]
        base_idx = len(self.candles) - len(cs)
        top = 54
        bottom = h - 38
        left = 18
        right = max(left + 120, w - 78)
        lo = min(c.low for c in cs)
        hi = max(c.high for c in cs)
        pad = (hi - lo) * .08 or max(abs(hi) * 0.001, 1e-5)
        lo -= pad
        hi += pad

        for k in range(6):
            y = top + (bottom - top) * k / 5
            price = hi - (hi - lo) * k / 5
            self.create_line(left, y, right, y, fill=GRID, width=1)
            decimals = 5 if abs(price) < 100 else 2
            self.create_text(right + 7, y, text=f"{price:.{decimals}f}", anchor="w", fill=TEXT,
                             font=("Segoe UI", 8))
        for k in range(7):
            x = left + (right - left) * k / 6
            self.create_line(x, top, x, bottom, fill="#10283e", width=1)

        self.create_text(left, 17, text=f"{self.symbol}  •  {self.execution_tf}", anchor="w", fill=WHITE,
                         font=("Segoe UI Semibold", 12))
        bcol = GREEN if self.bias == "BULLISH" else RED if self.bias == "BEARISH" else GOLD
        self.create_text(left, 36, text=f"MTF: {self.bias}" + (f"  •  {self.regime}" if self.regime else ""),
                         anchor="w", fill=bcol, font=("Segoe UI Semibold", 9))
        if self.context_text and w > 720:
            text = self.context_text if len(self.context_text) <= 90 else self.context_text[:87] + "..."
            self.create_text(right, 17, text=text, anchor="e", fill=TEXT, font=("Segoe UI", 7))

        n = len(cs)
        dx = (right - left) / max(n, 1)
        body = max(1.6, min(7, dx * .62))

        def x_at(global_idx):
            return left + (global_idx - base_idx + .5) * dx

        level_colors = {"PDH": BLUE, "PDL": BLUE, "PWH": GOLD, "PWL": GOLD}
        for name, val in self.levels.items():
            if not (lo <= val <= hi):
                continue
            yy = self._price_y(val, lo, hi, top, bottom)
            self.create_line(left, yy, right, yy, fill=level_colors.get(name, TEXT), dash=(3, 4), width=1)
            self.create_text(left + 4, yy - 7, text=name, anchor="w", fill=level_colors.get(name, TEXT),
                             font=("Segoe UI Semibold", 7))

        for s in self.signals[-5:]:
            if s.entry_idx < base_idx:
                continue
            x0 = x_at(max(base_idx, s.signal_idx - 2))
            x1 = right
            if s.fvg:
                self._zone(s.fvg, x0, x1, lo, hi, top, bottom, BLUE, "FVG")
            if s.order_block:
                self._zone(s.order_block, x0, x1, lo, hi, top, bottom, GOLD, "OB")
            ly = self._price_y(s.liquidity_level, lo, hi, top, bottom)
            self.create_line(left, ly, right, ly, fill=PURPLE, dash=(5, 4), width=1)
            self.create_text(left + 4, ly + 8, text="LIQ", anchor="w", fill=PURPLE,
                             font=("Segoe UI", 7))

            xe = x_at(s.entry_idx)
            ye = self._price_y(s.entry, lo, hi, top, bottom)
            col = GREEN if s.side == "LONG" else RED
            pts = [xe, ye - 11, xe - 8, ye + 6, xe + 8, ye + 6] if s.side == "LONG" else [xe, ye + 11, xe - 8, ye - 6, xe + 8, ye - 6]
            self.create_polygon(*pts, fill=col, outline="")
            self.create_text(xe + 10, ye, text=f"{s.side} {s.grade} {s.quality_pct}%", anchor="w", fill=col,
                             font=("Segoe UI Semibold", 8))
            for val, label, color, dash in ((s.stop, "SL", RED, (6, 4)), (s.target, "TP", GREEN, (2, 3))):
                yy = self._price_y(val, lo, hi, top, bottom)
                self.create_line(xe, yy, right, yy, fill=color, dash=dash, width=1)
                decimals = 5 if abs(val) < 100 else 2
                self.create_text(right - 3, yy - 7, text=f"{label} {val:.{decimals}f}", anchor="e", fill=color,
                                 font=("Segoe UI", 7))

        for j, c in enumerate(cs):
            x = left + (j + .5) * dx
            yo = self._price_y(c.open, lo, hi, top, bottom)
            yc = self._price_y(c.close, lo, hi, top, bottom)
            yh = self._price_y(c.high, lo, hi, top, bottom)
            yl = self._price_y(c.low, lo, hi, top, bottom)
            col = GREEN if c.close >= c.open else RED
            self.create_line(x, yh, x, yl, fill=col, width=1)
            self.create_rectangle(x - body / 2, min(yo, yc), x + body / 2, max(yo, yc) + 1,
                                  fill=col, outline=col)

        label_count = 4 if w < 760 else 5 if w < 1000 else 6
        for k in range(label_count):
            j = min(n - 1, int(k * (n - 1) / max(1, label_count - 1)))
            dt = datetime.fromtimestamp(cs[j].time_ms / 1000)
            self.create_text(left + (j + .5) * dx, bottom + 16, text=dt.strftime("%d.%m %H:%M"), fill=TEXT,
                             font=("Segoe UI", 7))

    def _zone(self, z: Zone, x0, x1, lo, hi, top, bottom, color, label):
        y1 = self._price_y(z.high, lo, hi, top, bottom)
        y2 = self._price_y(z.low, lo, hi, top, bottom)
        self.create_rectangle(x0, y1, x1, y2, outline=color, width=1, stipple="gray25")
        self.create_text(x1 - 7, (y1 + y2) / 2, text=label, anchor="e", fill=color,
                         font=("Segoe UI Semibold", 7))
