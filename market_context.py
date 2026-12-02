from __future__ import annotations
from statistics import median
from typing import Dict, List, Tuple

from models import Candle, MTFAnalysis, Signal
from smc_engine import atr, market_bias
from xapi_client import PERIODS


def _tf_weight(tf: str) -> int:
    p = PERIODS.get(tf, 15)
    if p >= 1440:
        return 4
    if p >= 240:
        return 3
    if p >= 60:
        return 2
    return 1


def _volatility_ratio(candles: List[Candle], atr_period: int = 14) -> float:
    if len(candles) < atr_period * 3:
        return 1.0
    vals = [x for x in atr(candles, atr_period) if x is not None and x > 0]
    if len(vals) < 10:
        return 1.0
    recent = vals[-1]
    base = median(vals[-min(80, len(vals)):])
    return recent / base if base else 1.0


def analyze_timeframes(frames: Dict[str, List[Candle]], execution_tf: str,
                       swing_left: int = 3, swing_right: int = 3,
                       atr_period: int = 14) -> MTFAnalysis:
    """Build a transparent multi-timeframe market context.

    The result is deliberately deterministic: each timeframe contributes a weighted
    bullish/bearish vote. RANGE contributes no directional vote. The execution
    timeframe is also used to classify volatility/regime.
    """
    biases: Dict[str, str] = {}
    bull = bear = total_dir = 0
    for tf, candles in frames.items():
        b = market_bias(candles, swing_left, swing_right) if candles else "RANGE"
        biases[tf] = b
        w = _tf_weight(tf)
        if b == "BULLISH":
            bull += w; total_dir += w
        elif b == "BEARISH":
            bear += w; total_dir += w

    if total_dir == 0 or bull == bear:
        consensus = "RANGE"
        alignment = 0
    elif bull > bear:
        consensus = "BULLISH"
        alignment = int(round(100 * bull / max(1, bull + bear)))
    else:
        consensus = "BEARISH"
        alignment = int(round(100 * bear / max(1, bull + bear)))

    exec_candles = frames.get(execution_tf) or next((c for c in frames.values() if c), [])
    vol_ratio = _volatility_ratio(exec_candles, atr_period)
    if vol_ratio >= 1.65:
        regime = "HIGH_VOL"
    elif consensus == "RANGE" or alignment < 60:
        regime = "RANGE"
    else:
        regime = "TREND"

    ordered = sorted(biases.items(), key=lambda kv: PERIODS.get(kv[0], 0), reverse=True)
    context_text = " • ".join(f"{tf}:{bias}" for tf, bias in ordered)
    return MTFAnalysis(
        biases=biases,
        consensus=consensus,
        alignment=alignment,
        regime=regime,
        volatility_ratio=vol_ratio,
        execution_tf=execution_tf,
        context_text=context_text,
    )


def adaptive_parameters(regime: str, displacement_atr: float, stop_buffer_atr: float,
                        min_rr: float, max_retrace_bars: int) -> Tuple[float, float, float, int]:
    """Adapt entry strictness to the current regime without changing the core SMC rules."""
    if regime == "HIGH_VOL":
        return (
            max(displacement_atr, displacement_atr * 1.15),
            stop_buffer_atr * 1.30,
            max(min_rr, min_rr + 0.15),
            max(5, int(max_retrace_bars * 0.80)),
        )
    if regime == "RANGE":
        return (
            max(displacement_atr, displacement_atr * 1.10),
            stop_buffer_atr,
            max(min_rr, min_rr + 0.20),
            max_retrace_bars,
        )
    return displacement_atr, stop_buffer_atr, min_rr, max_retrace_bars


def apply_mtf_quality(signals: List[Signal], analysis: MTFAnalysis, symbol: str = "") -> List[Signal]:
    """Apply a small quality modifier for actual cross-timeframe agreement.

    Quality remains a confluence score. It is not converted into a probability.
    """
    for s in signals:
        factors = list(s.quality_factors)
        expected = "BULLISH" if s.side == "LONG" else "BEARISH"
        delta = 0
        if analysis.consensus == expected:
            if analysis.alignment >= 85:
                delta += 7; factors.append("Strong MTF alignment >= 85%")
            elif analysis.alignment >= 70:
                delta += 4; factors.append("MTF alignment >= 70%")
            else:
                delta += 2; factors.append("MTF directional alignment")
        elif analysis.consensus == "RANGE":
            delta -= 2; factors.append("Range regime: lower directional confidence")
        else:
            delta -= 10; factors.append("Signal conflicts with MTF consensus")

        if analysis.regime == "HIGH_VOL":
            delta -= 3; factors.append("High volatility regime")
        elif analysis.regime == "TREND" and analysis.consensus == expected:
            delta += 2; factors.append("Trend regime supports direction")

        s.score = max(0, min(100, s.score + delta))
        s.quality_factors = tuple(factors)
        s.timeframe = analysis.execution_tf
        s.context_text = analysis.context_text
        s.regime = analysis.regime
        s.mtf_alignment = analysis.alignment
        s.symbol = symbol
    return signals
