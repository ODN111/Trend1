from __future__ import annotations

"""Additional deterministic strategy engines for TechnoInvest Smart Money v5.

The product now supports three selectable modes:
- SMART_MONEY: existing SMC engine in smc_engine.py
- OLD_MONEY: a conservative trend/pullback model defined by this project
- GRID_MARTINGALE: bounded mean-reversion seed signals used by grid_martingale.py

Important: "Old Money" is not a standardized technical-analysis strategy name.
For v5 it is explicitly defined as a slow trend + pullback + momentum-recovery model.
That definition is intentionally transparent and configurable rather than presented
as an industry standard.
"""

import math
from statistics import pstdev
from typing import List, Optional, Sequence, Tuple

from models import Candle, Signal
from smc_engine import atr


def ema(values: Sequence[float], period: int) -> List[Optional[float]]:
    period = max(1, int(period))
    out: List[Optional[float]] = [None] * len(values)
    if len(values) < period:
        return out
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    alpha = 2.0 / (period + 1.0)
    prev = seed
    for i in range(period, len(values)):
        prev = alpha * values[i] + (1.0 - alpha) * prev
        out[i] = prev
    return out


def sma(values: Sequence[float], period: int) -> List[Optional[float]]:
    period = max(1, int(period))
    out: List[Optional[float]] = [None] * len(values)
    if len(values) < period:
        return out
    total = sum(values[:period])
    out[period - 1] = total / period
    for i in range(period, len(values)):
        total += values[i] - values[i - period]
        out[i] = total / period
    return out


def rolling_std(values: Sequence[float], period: int) -> List[Optional[float]]:
    period = max(2, int(period))
    out: List[Optional[float]] = [None] * len(values)
    for i in range(period - 1, len(values)):
        window = values[i - period + 1:i + 1]
        out[i] = pstdev(window) if len(window) >= 2 else 0.0
    return out


def rsi(candles: Sequence[Candle], period: int = 14) -> List[Optional[float]]:
    period = max(2, int(period))
    n = len(candles)
    out: List[Optional[float]] = [None] * n
    if n <= period:
        return out
    gains = []
    losses = []
    for i in range(1, period + 1):
        ch = candles[i].close - candles[i - 1].close
        gains.append(max(0.0, ch))
        losses.append(max(0.0, -ch))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    rs = avg_gain / avg_loss if avg_loss > 0 else math.inf
    out[period] = 100.0 - 100.0 / (1.0 + rs)
    for i in range(period + 1, n):
        ch = candles[i].close - candles[i - 1].close
        gain = max(0.0, ch)
        loss = max(0.0, -ch)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        rs = avg_gain / avg_loss if avg_loss > 0 else math.inf
        out[i] = 100.0 - 100.0 / (1.0 + rs)
    return out


def _recent_low(candles: Sequence[Candle], i: int, lookback: int) -> float:
    start = max(0, i - max(2, lookback) + 1)
    return min(c.low for c in candles[start:i + 1])


def _recent_high(candles: Sequence[Candle], i: int, lookback: int) -> float:
    start = max(0, i - max(2, lookback) + 1)
    return max(c.high for c in candles[start:i + 1])


def detect_old_money_signals(candles: List[Candle], context_bias: str, settings: dict) -> List[Signal]:
    """Conservative trend/pullback strategy used as the v5 definition of OLD_MONEY.

    LONG core:
      slow trend up + fast EMA above slow EMA + pullback near pullback EMA +
      RSI recovery + bullish close / local break.
    SHORT is symmetric and can be disabled.
    """
    fast_p = int(settings.get("old_fast_ema", 50))
    slow_p = int(settings.get("old_slow_ema", 200))
    pull_p = int(settings.get("old_pullback_ema", 20))
    rsi_p = int(settings.get("old_rsi_period", 14))
    atr_p = int(settings.get("atr_period", 14))
    slope_bars = max(2, int(settings.get("old_slope_bars", 8)))
    lookback = max(3, int(settings.get("old_swing_lookback", 10)))
    long_trigger = float(settings.get("old_rsi_long_trigger", 45.0))
    short_trigger = float(settings.get("old_rsi_short_trigger", 55.0))
    pullback_atr = float(settings.get("old_pullback_atr", 0.60))
    stop_atr = float(settings.get("old_stop_atr", 1.20))
    min_rr = float(settings.get("old_min_rr", 2.0))
    allow_short = bool(settings.get("old_allow_short", True))

    closes = [c.close for c in candles]
    fast = ema(closes, fast_p)
    slow = ema(closes, slow_p)
    pull = ema(closes, pull_p)
    rs = rsi(candles, rsi_p)
    av = atr(candles, atr_p)
    start = max(slow_p + slope_bars, rsi_p + 3, atr_p + 3, lookback + 2)
    result: List[Signal] = []

    for i in range(start, len(candles)):
        if any(x is None for x in (fast[i], slow[i], pull[i], rs[i], rs[i - 1], av[i])):
            continue
        a = float(av[i] or 0)
        if a <= 0:
            continue
        c = candles[i]
        prev = candles[i - 1]
        slow_prev = slow[i - slope_bars]
        if slow_prev is None:
            continue

        # LONG definition.
        trend_up = c.close > float(slow[i]) and float(fast[i]) > float(slow[i]) and float(slow[i]) > float(slow_prev)
        bias_ok_long = context_bias in ("BULLISH", "RANGE")
        near_pull_long = c.low <= float(pull[i]) + pullback_atr * a and c.close >= float(pull[i])
        rsi_recover_long = (float(rs[i - 1]) <= long_trigger < float(rs[i])) or (
            long_trigger <= float(rs[i]) <= 62 and c.close > c.open and c.close > prev.high
        )
        if trend_up and bias_ok_long and near_pull_long and rsi_recover_long:
            entry = c.close
            structural = _recent_low(candles, i, lookback)
            stop = min(structural, float(pull[i]) - stop_atr * a)
            risk = entry - stop
            if risk > 0:
                recent_high = _recent_high(candles, i, max(lookback * 2, 20))
                target = max(entry + min_rr * risk, recent_high)
                rr = (target - entry) / risk
                score = 45
                factors = ["Slow trend is rising", "Fast EMA > slow EMA", "Pullback recovered above EMA"]
                if context_bias == "BULLISH":
                    score += 14; factors.append("MTF bias aligned")
                else:
                    score += 5; factors.append("MTF neutral/range")
                if c.close > prev.high:
                    score += 10; factors.append("Local bullish breakout")
                if float(rs[i - 1]) <= long_trigger < float(rs[i]):
                    score += 12; factors.append("RSI recovery cross")
                else:
                    score += 7; factors.append("RSI recovery zone")
                distance = abs(entry - float(pull[i])) / a
                if distance <= 0.30:
                    score += 9; factors.append("Tight pullback to mean")
                elif distance <= 0.60:
                    score += 6; factors.append("Controlled pullback")
                if rr >= 3.0:
                    score += 8; factors.append("RR >= 3")
                elif rr >= 2.0:
                    score += 5; factors.append("RR >= 2")
                result.append(Signal(
                    "LONG", i, i, entry, stop, target, rr, min(100, score),
                    float(pull[i]), structural, None, None,
                    f"OLD_MONEY LONG: trend + pullback + RSI recovery; RR={rr:.2f}",
                    displacement_ratio=abs(c.close - c.open) / a,
                    quality_factors=tuple(factors),
                ))

        # SHORT definition.
        if not allow_short:
            continue
        trend_down = c.close < float(slow[i]) and float(fast[i]) < float(slow[i]) and float(slow[i]) < float(slow_prev)
        bias_ok_short = context_bias in ("BEARISH", "RANGE")
        near_pull_short = c.high >= float(pull[i]) - pullback_atr * a and c.close <= float(pull[i])
        rsi_recover_short = (float(rs[i - 1]) >= short_trigger > float(rs[i])) or (
            38 <= float(rs[i]) <= short_trigger and c.close < c.open and c.close < prev.low
        )
        if trend_down and bias_ok_short and near_pull_short and rsi_recover_short:
            entry = c.close
            structural = _recent_high(candles, i, lookback)
            stop = max(structural, float(pull[i]) + stop_atr * a)
            risk = stop - entry
            if risk > 0:
                recent_low = _recent_low(candles, i, max(lookback * 2, 20))
                target = min(entry - min_rr * risk, recent_low)
                rr = (entry - target) / risk
                score = 45
                factors = ["Slow trend is falling", "Fast EMA < slow EMA", "Pullback rejected below EMA"]
                if context_bias == "BEARISH":
                    score += 14; factors.append("MTF bias aligned")
                else:
                    score += 5; factors.append("MTF neutral/range")
                if c.close < prev.low:
                    score += 10; factors.append("Local bearish breakout")
                if float(rs[i - 1]) >= short_trigger > float(rs[i]):
                    score += 12; factors.append("RSI recovery cross")
                else:
                    score += 7; factors.append("RSI recovery zone")
                distance = abs(entry - float(pull[i])) / a
                if distance <= 0.30:
                    score += 9; factors.append("Tight pullback to mean")
                elif distance <= 0.60:
                    score += 6; factors.append("Controlled pullback")
                if rr >= 3.0:
                    score += 8; factors.append("RR >= 3")
                elif rr >= 2.0:
                    score += 5; factors.append("RR >= 2")
                result.append(Signal(
                    "SHORT", i, i, entry, stop, target, rr, min(100, score),
                    float(pull[i]), structural, None, None,
                    f"OLD_MONEY SHORT: trend + pullback + RSI recovery; RR={rr:.2f}",
                    displacement_ratio=abs(c.close - c.open) / a,
                    quality_factors=tuple(factors),
                ))

    # Avoid multiple consecutive bars representing the same pullback event.
    dedup: List[Signal] = []
    for sig in result:
        if dedup and sig.side == dedup[-1].side and sig.entry_idx - dedup[-1].entry_idx <= 3:
            if sig.score > dedup[-1].score:
                dedup[-1] = sig
        else:
            dedup.append(sig)
    return dedup


def detect_grid_seed_signals(candles: List[Candle], context_bias: str, settings: dict) -> List[Signal]:
    """Bounded grid-martingale seed detector.

    This only decides when a NEW basket may start. Additional martingale levels are
    managed by GridMartingaleController based on adverse ATR distance.
    """
    boll_p = int(settings.get("grid_boll_period", 20))
    boll_k = float(settings.get("grid_boll_std", 2.0))
    rsi_p = int(settings.get("grid_rsi_period", 14))
    long_rsi = float(settings.get("grid_rsi_long", 30.0))
    short_rsi = float(settings.get("grid_rsi_short", 70.0))
    atr_p = int(settings.get("atr_period", 14))
    target_atr = float(settings.get("grid_target_atr", 0.55))
    hard_stop_atr = float(settings.get("grid_hard_stop_atr", 6.0))
    countertrend = bool(settings.get("grid_allow_countertrend", False))

    closes = [c.close for c in candles]
    mid = sma(closes, boll_p)
    std = rolling_std(closes, boll_p)
    rs = rsi(candles, rsi_p)
    av = atr(candles, atr_p)
    start = max(boll_p, rsi_p + 2, atr_p + 2)
    result: List[Signal] = []

    for i in range(start, len(candles)):
        if any(x is None for x in (mid[i], std[i], rs[i], av[i])):
            continue
        a = float(av[i] or 0)
        sd = float(std[i] or 0)
        if a <= 0 or sd <= 0:
            continue
        c = candles[i]
        m = float(mid[i])
        lower = m - boll_k * sd
        upper = m + boll_k * sd
        z = (c.close - m) / sd

        long_allowed = countertrend or context_bias != "BEARISH"
        short_allowed = countertrend or context_bias != "BULLISH"
        long_seed = long_allowed and c.close < lower and float(rs[i]) <= long_rsi
        short_seed = short_allowed and c.close > upper and float(rs[i]) >= short_rsi

        if long_seed:
            entry = c.close
            stop = entry - hard_stop_atr * a
            target = min(m, entry + target_atr * a) if m > entry else entry + target_atr * a
            risk = entry - stop
            reward = target - entry
            rr = reward / risk if risk > 0 else 0.0
            score = 55
            factors = ["Price below lower Bollinger band", f"RSI <= {long_rsi:g}"]
            if z <= -(boll_k + 0.5):
                score += 12; factors.append("Deep statistical deviation")
            elif z <= -boll_k:
                score += 7; factors.append("Confirmed deviation")
            if context_bias == "RANGE":
                score += 12; factors.append("Range context suits mean reversion")
            elif context_bias == "BULLISH":
                score += 8; factors.append("Long direction not against MTF")
            if c.close > c.low + 0.55 * max(1e-12, c.high - c.low):
                score += 7; factors.append("Intrabar rejection from lows")
            result.append(Signal(
                "LONG", i, i, entry, stop, target, rr, min(100, score),
                lower, c.low, None, None,
                f"GRID seed LONG: mean-reversion extreme z={z:.2f}, RSI={float(rs[i]):.1f}",
                displacement_ratio=abs(c.close - c.open) / a,
                quality_factors=tuple(factors),
            ))

        if short_seed:
            entry = c.close
            stop = entry + hard_stop_atr * a
            target = max(m, entry - target_atr * a) if m < entry else entry - target_atr * a
            risk = stop - entry
            reward = entry - target
            rr = reward / risk if risk > 0 else 0.0
            score = 55
            factors = ["Price above upper Bollinger band", f"RSI >= {short_rsi:g}"]
            if z >= boll_k + 0.5:
                score += 12; factors.append("Deep statistical deviation")
            elif z >= boll_k:
                score += 7; factors.append("Confirmed deviation")
            if context_bias == "RANGE":
                score += 12; factors.append("Range context suits mean reversion")
            elif context_bias == "BEARISH":
                score += 8; factors.append("Short direction not against MTF")
            if c.close < c.low + 0.45 * max(1e-12, c.high - c.low):
                score += 7; factors.append("Intrabar rejection from highs")
            result.append(Signal(
                "SHORT", i, i, entry, stop, target, rr, min(100, score),
                upper, c.high, None, None,
                f"GRID seed SHORT: mean-reversion extreme z={z:.2f}, RSI={float(rs[i]):.1f}",
                displacement_ratio=abs(c.close - c.open) / a,
                quality_factors=tuple(factors),
            ))

    # One seed per excursion; keep the strongest of consecutive same-side extremes.
    dedup: List[Signal] = []
    for sig in result:
        if dedup and sig.side == dedup[-1].side and sig.entry_idx - dedup[-1].entry_idx <= 4:
            if sig.score > dedup[-1].score:
                dedup[-1] = sig
        else:
            dedup.append(sig)
    return dedup


def strategy_label(strategy: str) -> str:
    return {
        "SMART_MONEY": "Smart Money",
        "OLD_MONEY": "Old Money",
        "GRID_MARTINGALE": "Grid Martingale",
        "HERMAN_RECOVERY": "Herman Adaptive Recovery",
        "LUIZA": "Luiza Strategy",
    }.get(str(strategy).upper(), str(strategy))
