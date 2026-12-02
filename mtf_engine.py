from __future__ import annotations

from statistics import median
from typing import Dict, Iterable, List, Mapping, Sequence

from market_context import analyze_timeframes
from models import Candle, MTFAnalysis, Signal
from smc_engine import atr, market_bias
from xapi_client import PERIODS

SUPPORTED_MTF = ("M5", "M15", "M30", "H1", "H4", "D1")
DEFAULT_MTF_WEIGHTS = {"M5": 5.0, "M15": 10.0, "M30": 15.0, "H1": 20.0, "H4": 25.0, "D1": 25.0}
VALID_MTF_MODES = ("INDEPENDENT", "CONFIRMATION", "TREND_FILTER")


def sanitize_timeframes(values: Iterable[str] | str | None) -> List[str]:
    if isinstance(values, str):
        values = [x.strip().upper() for x in values.split(",") if x.strip()]
    out: List[str] = []
    for tf in values or []:
        name = str(tf).upper()
        if name in SUPPORTED_MTF and name not in out:
            out.append(name)
    out.sort(key=lambda x: PERIODS[x])
    return out or ["M15", "M30", "H1", "H4"]


def _weights(settings: Mapping[str, object]) -> Dict[str, float]:
    raw = settings.get("mtf_tf_weights", DEFAULT_MTF_WEIGHTS)
    out = dict(DEFAULT_MTF_WEIGHTS)
    if isinstance(raw, Mapping):
        for tf in SUPPORTED_MTF:
            try:
                out[tf] = max(0.0, float(raw.get(tf, out[tf])))
            except Exception:
                pass
    return out


def _weighted_consensus(biases: Mapping[str, str], tfs: Sequence[str], settings: Mapping[str, object]):
    wmap = _weights(settings)
    bull = bear = 0.0
    bull_n = bear_n = 0
    for tf in tfs:
        b = str(biases.get(tf, "RANGE")).upper()
        w = float(wmap.get(tf, 1.0))
        if b == "BULLISH":
            bull += w; bull_n += 1
        elif b == "BEARISH":
            bear += w; bear_n += 1
    if bull == bear:
        return "RANGE", 0, bull_n, bear_n
    consensus = "BULLISH" if bull > bear else "BEARISH"
    alignment = int(round(100.0 * max(bull, bear) / max(1e-9, bull + bear)))
    return consensus, alignment, bull_n, bear_n


def build_execution_analysis(frames: Dict[str, List[Candle]], execution_tf: str, settings: Mapping[str, object]) -> MTFAnalysis:
    """Create an execution-timeframe context from a user-selected M5..D1 basket.

    INDEPENDENT: every TF trades its own bias.
    CONFIRMATION: all selected TFs vote using configurable weights.
    TREND_FILTER: the execution TF plus all selected higher TFs vote. This is the
    default because it lets lower TFs find entries while higher TFs control direction.
    """
    execution_tf = str(execution_tf).upper()
    base = analyze_timeframes(
        frames, execution_tf,
        int(settings.get("swing_left", 3)), int(settings.get("swing_right", 3)), int(settings.get("atr_period", 14)),
    )
    mode = str(settings.get("mtf_mode", "TREND_FILTER")).upper()
    if mode not in VALID_MTF_MODES:
        mode = "TREND_FILTER"

    if mode == "INDEPENDENT":
        consensus = base.biases.get(execution_tf, "RANGE")
        alignment = 100 if consensus in ("BULLISH", "BEARISH") else 0
        used = [execution_tf]
    elif mode == "CONFIRMATION":
        used = sanitize_timeframes(frames.keys())
        consensus, alignment, _, _ = _weighted_consensus(base.biases, used, settings)
    else:
        p = PERIODS.get(execution_tf, 15)
        used = [tf for tf in sanitize_timeframes(frames.keys()) if PERIODS.get(tf, 0) >= p]
        if not used:
            used = [execution_tf]
        consensus, alignment, _, _ = _weighted_consensus(base.biases, used, settings)

    ordered = sorted(base.biases.items(), key=lambda kv: PERIODS.get(kv[0], 0), reverse=True)
    context = " • ".join(f"{tf}:{bias}" for tf, bias in ordered)
    context += f" • MODE:{mode}"
    base.consensus = consensus
    base.alignment = alignment
    base.context_text = context
    base.execution_tf = execution_tf
    return base


def filter_directional_signals(signals: List[Signal], analysis: MTFAnalysis, settings: Mapping[str, object]) -> List[Signal]:
    """Hard MTF gate for directional engines only.

    Recovery/grid engines use their own regime controls and are intentionally not
    passed through this filter.
    """
    mode = str(settings.get("mtf_mode", "TREND_FILTER")).upper()
    if mode == "INDEPENDENT":
        return signals
    min_align = int(settings.get("mtf_confirmation_min_alignment", 60) or 60)
    min_conf = max(1, int(settings.get("mtf_min_confirmations", 2) or 2))
    expected = {"LONG": "BULLISH", "SHORT": "BEARISH"}
    out: List[Signal] = []
    for s in signals:
        if analysis.consensus != expected.get(s.side, ""):
            continue
        if analysis.alignment < min_align:
            continue
        if mode == "CONFIRMATION":
            aligned = sum(1 for b in analysis.biases.values() if b == analysis.consensus)
            if aligned < min_conf:
                continue
        out.append(s)
    return out



def timeframe_risk_share(timeframe: str, selected_tfs: Sequence[str], settings: Mapping[str, object]) -> float:
    """Share one strategy risk budget across its active directional timeframes.

    The shares sum to 1.0, preventing six simultaneous TF signals from each using the
    full per-strategy risk allocation. Configured MTF weights define the distribution.
    """
    tfs = sanitize_timeframes(selected_tfs)
    tf = str(timeframe).upper()
    wmap = _weights(settings)
    total = sum(max(0.0, wmap.get(x, 0.0)) for x in tfs)
    if total <= 0:
        return 1.0 / max(1, len(tfs))
    return max(0.0, wmap.get(tf, 0.0)) / total if tf in tfs else 0.0

def global_bias(rows: Sequence[Mapping[str, object]]) -> tuple[str, int]:
    """Aggregate scanner rows into one readable MTF bias percentage."""
    bull = bear = 0.0
    for row in rows:
        a = row.get("analysis")
        if a is None:
            continue
        weight = max(1.0, PERIODS.get(getattr(a, "execution_tf", "M15"), 15) ** 0.35)
        c = str(getattr(a, "consensus", "RANGE"))
        if c == "BULLISH": bull += weight
        elif c == "BEARISH": bear += weight
    if bull == bear:
        return "RANGE", 0
    side = "LONG" if bull > bear else "SHORT"
    pct = int(round(100 * max(bull, bear) / max(1e-9, bull + bear)))
    return side, pct
