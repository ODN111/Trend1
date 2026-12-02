from __future__ import annotations

"""Tick-aware research / backtest engine for TechnoInvest Trading Lab 8.0.

Design goals:
- consume external bid/ask tick CSV files without loading every tick into RAM;
- build strategy bars from ticks;
- generate signals with higher-timeframe context using only data available at the signal time;
- use a second streaming tick pass for exact chronological Entry/SL/TP evaluation;
- keep Grid Martingale bounded and simulate its basket logic separately;
- return research metrics in R, not a promise of future profitability.

The engine intentionally separates *parameter search* from *tick validation*. Searching thousands
of parameter combinations directly against decades of every tick is needlessly expensive. The
recommended workflow is bar-screening -> walk-forward validation -> exact tick validation of the
best robust candidates.
"""

import bisect
import csv
import gzip
import json
import math
import random
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

from models import Candle, Signal, MTFAnalysis
from smc_engine import atr, detect_signals, market_bias, signal_outcome
from strategy_engines import detect_grid_seed_signals, detect_old_money_signals
from herman_recovery import detect_herman_recovery_signals, recovery_as_grid_settings
from luiza_strategy import detect_luiza_signals, luiza_as_hare_settings


TF_MINUTES = {"M1":1, "M5":5, "M15":15, "M30":30, "H1":60, "H4":240, "D1":1440}


@dataclass
class Tick:
    timestamp_ms: int
    bid: float
    ask: float
    bid_volume: float = 0.0
    ask_volume: float = 0.0


@dataclass
class BacktestTrade:
    strategy: str
    side: str
    signal_time_ms: int
    entry_time_ms: int
    exit_time_ms: int
    entry: float
    exit: float
    stop: float
    target: float
    outcome: str
    r_multiple: float
    quality: int
    levels: int = 1
    note: str = ""


@dataclass
class BacktestMetrics:
    trades: int = 0
    wins: int = 0
    losses: int = 0
    horizon_exits: int = 0
    win_rate: float = 0.0
    expectancy_r: float = 0.0
    average_win_r: float = 0.0
    average_loss_r: float = 0.0
    profit_factor: float = 0.0
    net_r: float = 0.0
    max_drawdown_r: float = 0.0
    recovery_factor: float = 0.0
    max_consecutive_losses: int = 0
    avg_levels: float = 1.0


@dataclass
class ResearchResult:
    symbol: str
    strategy: str
    timeframe: str
    start_ms: int
    end_ms: int
    bars: int
    ticks_seen: int
    candidate_signals: int
    metrics: BacktestMetrics
    trades: List[BacktestTrade] = field(default_factory=list)
    settings: Dict[str, object] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)


class TickDataError(RuntimeError):
    pass


def _open_text(path: Path):
    if path.suffix.lower() == ".gz":
        return gzip.open(path, "rt", encoding="utf-8-sig", newline="")
    return path.open("r", encoding="utf-8-sig", newline="")


def _parse_ts(value: str) -> int:
    v = str(value).strip()
    try:
        x = float(v)
        if x > 10_000_000_000:  # milliseconds
            return int(x)
        if x > 1_000_000_000:   # seconds
            return int(x * 1000)
    except Exception:
        pass
    txt = v.replace("Z", "+00:00")
    dt = datetime.fromisoformat(txt)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def iter_ticks(paths: Sequence[str | Path], start_ms: Optional[int] = None,
               end_ms: Optional[int] = None) -> Iterator[Tick]:
    """Read dukascopy-node tick CSV or a compatible CSV.

    Accepted headers include timestamp + askPrice/bidPrice, or timestamp + ask/bid.
    Files should be supplied chronologically. Rows are streamed; no whole-file load occurs.
    """
    last_ts = -1
    for raw_path in sorted(Path(x) for x in paths):
        with _open_text(raw_path) as fh:
            reader = csv.DictReader(fh)
            if not reader.fieldnames:
                continue
            names = {str(x).strip().lower(): x for x in reader.fieldnames}
            ts_col = names.get("timestamp") or names.get("time") or names.get("timestamp_ms")
            ask_col = names.get("askprice") or names.get("ask")
            bid_col = names.get("bidprice") or names.get("bid")
            av_col = names.get("askvolume") or names.get("ask_volume")
            bv_col = names.get("bidvolume") or names.get("bid_volume")
            if not (ts_col and ask_col and bid_col):
                raise TickDataError(f"{raw_path}: expected timestamp + askPrice/ask + bidPrice/bid columns")
            for row in reader:
                try:
                    ts = _parse_ts(row[ts_col])
                    if start_ms is not None and ts < start_ms:
                        continue
                    if end_ms is not None and ts >= end_ms:
                        return
                    bid = float(row[bid_col]); ask = float(row[ask_col])
                    if bid <= 0 or ask <= 0 or ask < bid:
                        continue
                    # Keep chronological order; duplicate timestamps are allowed.
                    if ts < last_ts:
                        continue
                    last_ts = ts
                    yield Tick(
                        ts, bid, ask,
                        float(row.get(bv_col, 0) or 0) if bv_col else 0.0,
                        float(row.get(av_col, 0) or 0) if av_col else 0.0,
                    )
                except Exception:
                    continue


def discover_tick_files(root: str | Path, symbol: str) -> List[Path]:
    base = Path(root)
    aliases = {symbol.lower(), symbol.upper()}
    candidates: List[Path] = []
    for ext in ("*.csv", "*.csv.gz"):
        for p in base.rglob(ext):
            n = p.name.lower().replace(".", "")
            if any(a.lower().replace(".", "") in n for a in aliases):
                candidates.append(p)
    return sorted(set(candidates))


def _tf_bucket(ts_ms: int, minutes: int) -> int:
    width = int(minutes) * 60_000
    return (ts_ms // width) * width


def build_bars(paths: Sequence[str | Path], periods: Sequence[str] = ("M15", "H4", "D1"),
               start_ms: Optional[int] = None, end_ms: Optional[int] = None,
               price: str = "bid") -> Tuple[Dict[str, List[Candle]], int]:
    builders: Dict[str, Dict[str, float]] = {}
    out: Dict[str, List[Candle]] = {tf: [] for tf in periods}
    ticks = 0
    for t in iter_ticks(paths, start_ms, end_ms):
        ticks += 1
        px = t.bid if price == "bid" else (t.bid + t.ask) / 2.0
        vol = max(0.0, t.bid_volume + t.ask_volume)
        for tf in periods:
            mins = TF_MINUTES[tf]
            bucket = _tf_bucket(t.timestamp_ms, mins)
            b = builders.get(tf)
            if b is None or int(b["time_ms"]) != bucket:
                if b is not None:
                    out[tf].append(Candle(int(b["time_ms"]), b["open"], b["high"], b["low"], b["close"], b["volume"]))
                builders[tf] = {"time_ms": bucket, "open": px, "high": px, "low": px, "close": px, "volume": vol}
            else:
                b["high"] = max(b["high"], px); b["low"] = min(b["low"], px); b["close"] = px; b["volume"] += vol
    for tf, b in builders.items():
        if b is not None:
            out[tf].append(Candle(int(b["time_ms"]), b["open"], b["high"], b["low"], b["close"], b["volume"]))
    return out, ticks


def _idx_at_or_before(candles: Sequence[Candle], ts_ms: int) -> int:
    times = [c.time_ms for c in candles]
    return bisect.bisect_right(times, ts_ms) - 1


def _historical_bias(candles: Sequence[Candle], idx: int, swing_left: int, swing_right: int,
                     cache: Dict[int, str], lookback: int = 360) -> str:
    if idx < 0:
        return "RANGE"
    if idx in cache:
        return cache[idx]
    start = max(0, idx - lookback + 1)
    b = market_bias(list(candles[start:idx+1]), swing_left, swing_right)
    cache[idx] = b
    return b


def historical_mtf_context(signal_ts: int, frames: Mapping[str, List[Candle]], settings: Mapping[str, object]) -> Tuple[str, int, str]:
    """No-lookahead D1/H4 context for a historical signal timestamp."""
    sl = int(settings.get("swing_left", 3)); sr = int(settings.get("swing_right", 3))
    votes = []
    detail = []
    caches = getattr(historical_mtf_context, "_caches", None)
    if caches is None:
        caches = {}; setattr(historical_mtf_context, "_caches", caches)
    for tf, weight in (("D1", 4), ("H4", 3)):
        cs = frames.get(tf, [])
        idx = _idx_at_or_before(cs, signal_ts)
        cache = caches.setdefault((id(cs), sl, sr), {})
        b = _historical_bias(cs, idx, sl, sr, cache)
        detail.append(f"{tf}:{b}")
        if b == "BULLISH": votes.append((1, weight))
        elif b == "BEARISH": votes.append((-1, weight))
    score = sum(v*w for v, w in votes)
    denom = sum(w for _, w in votes)
    if score > 0:
        consensus = "BULLISH"
    elif score < 0:
        consensus = "BEARISH"
    else:
        consensus = "RANGE"
    alignment = int(round(100 * abs(score) / denom)) if denom else 0
    return consensus, alignment, " • ".join(detail)


def _adjust_historical_context(signals: List[Signal], frames: Mapping[str, List[Candle]], settings: Mapping[str, object],
                               strategy: str) -> List[Signal]:
    out: List[Signal] = []
    exec_tf = str(settings.get("research_execution_tf", "M15"))
    exec_cs = frames[exec_tf]
    atr_period = int(settings.get("atr_period", 14))
    exec_atr = atr(exec_cs, atr_period)
    recovery_auto = (
        strategy == "HERMAN_RECOVERY" and str(settings.get("hare_entry_model", "AUTO")).upper() == "AUTO"
    ) or (
        strategy == "LUIZA" and str(settings.get("luiza_entry_model", "AUTO")).upper() == "AUTO"
    )

    def historical_regime(idx: int, consensus: str, align: int):
        cur = exec_atr[idx] if 0 <= idx < len(exec_atr) else None
        vals = [float(x) for x in exec_atr[max(0, idx-79):idx+1] if x is not None and x > 0]
        vol = (float(cur) / median(vals)) if cur is not None and cur > 0 and vals and median(vals) > 0 else 1.0
        if vol >= 1.65:
            return "HIGH_VOL", vol
        if consensus == "RANGE" or align < 60:
            return "RANGE", vol
        return "TREND", vol

    for s in signals:
        if s.entry_idx >= len(exec_cs):
            continue
        ts = exec_cs[s.entry_idx].time_ms
        consensus, align, detail = historical_mtf_context(ts, frames, settings)
        regime, vol = historical_regime(s.entry_idx, consensus, align)
        expected = "BULLISH" if s.side == "LONG" else "BEARISH"
        if strategy in ("SMART_MONEY", "OLD_MONEY") and consensus not in (expected, "RANGE"):
            continue
        if strategy == "GRID_MARTINGALE" and not bool(settings.get("grid_allow_countertrend", False)) and consensus not in (expected, "RANGE"):
            continue
        if strategy == "HERMAN_RECOVERY" and not bool(settings.get("hare_allow_countertrend", False)) and consensus not in (expected, "RANGE"):
            continue
        if strategy == "LUIZA" and not bool(settings.get("luiza_allow_countertrend", False)) and consensus not in (expected, "RANGE"):
            continue

        if strategy in ("SMART_MONEY", "OLD_MONEY"):
            if consensus == expected:
                s.score = min(100, s.score + (9 if align >= 60 else 5))
                s.quality_factors = tuple(list(s.quality_factors) + [f"Historical MTF aligned {align}%"])
        elif strategy == "GRID_MARTINGALE":
            if consensus == expected:
                s.score = max(0, s.score - 4)
        elif strategy in ("HERMAN_RECOVERY", "LUIZA"):
            # If AUTO is being researched, route each historical signal to the entry model
            # that would have been selected using only information available at that timestamp.
            if recovery_auto:
                reason = str(s.reason).upper()
                wanted = "HYBRID" if regime == "HIGH_VOL" else "SMART MONEY" if regime == "TREND" else "BOLLINGER"
                if wanted not in reason:
                    continue
            factors = list(s.quality_factors)
            if regime == "RANGE":
                s.score = min(100, s.score + 6); factors.append("Historical RANGE recovery bonus")
            elif regime == "HIGH_VOL":
                s.score = max(0, s.score - 10); factors.append("Historical HIGH_VOL penalty")
            elif regime == "TREND" and consensus == expected:
                s.score = min(100, s.score + 5); factors.append("Historical trend aligned")
            elif regime == "TREND":
                s.score = max(0, s.score - 8); factors.append("Historical countertrend penalty")
            s.quality_factors = tuple(factors)

        s.context_text = f"{detail} • regime:{regime} • vol:{vol:.2f}x"
        s.mtf_alignment = align
        s.timeframe = exec_tf
        s.regime = regime
        out.append(s)
    return out


def generate_historical_signals(frames: Mapping[str, List[Candle]], strategy: str,
                                settings: Mapping[str, object]) -> List[Signal]:
    strategy = str(strategy).upper()
    exec_tf = str(settings.get("research_execution_tf", "M15"))
    candles = list(frames.get(exec_tf, []))
    if strategy == "SMART_MONEY":
        sigs = detect_signals(
            candles, "RANGE",
            swing_left=int(settings.get("swing_left", 3)), swing_right=int(settings.get("swing_right", 3)),
            atr_period=int(settings.get("atr_period", 14)), displacement_atr=float(settings.get("displacement_atr", 1.15)),
            stop_buffer_atr=float(settings.get("stop_buffer_atr", .15)),
            max_retrace_bars=int(settings.get("max_retrace_bars", 20)), min_rr=float(settings.get("min_rr", 1.6)),
        )
        threshold = int(settings.get("min_quality_score", 60))
    elif strategy == "OLD_MONEY":
        sigs = detect_old_money_signals(candles, "RANGE", dict(settings))
        threshold = int(settings.get("old_min_quality", 70))
    elif strategy == "GRID_MARTINGALE":
        sigs = detect_grid_seed_signals(candles, "RANGE", dict(settings))
        threshold = int(settings.get("grid_min_quality", 72))
    elif strategy == "HERMAN_RECOVERY":
        # Generate under neutral context and apply timestamp-correct D1/H4/regime below.
        neutral = MTFAnalysis({exec_tf:"RANGE"}, "RANGE", 0, "NEUTRAL", 1.0, exec_tf, f"{exec_tf}:RANGE")
        local = dict(settings)
        requested_model = str(local.get("hare_entry_model", "AUTO")).upper()
        if requested_model == "AUTO":
            sigs = []
            for model in ("BOLLINGER", "SMART_MONEY", "HYBRID"):
                one = dict(local); one["hare_entry_model"] = model
                sigs.extend(detect_herman_recovery_signals(candles, neutral, one))
        else:
            sigs = detect_herman_recovery_signals(candles, neutral, local)
        threshold = int(settings.get("hare_min_quality", 78))
    elif strategy == "LUIZA":
        neutral = MTFAnalysis({exec_tf:"RANGE"}, "RANGE", 0, "NEUTRAL", 1.0, exec_tf, f"{exec_tf}:RANGE")
        local = dict(settings)
        requested_model = str(local.get("luiza_entry_model", "AUTO")).upper()
        if requested_model == "AUTO":
            sigs = []
            for model in ("BOLLINGER", "SMART_MONEY", "HYBRID"):
                one = dict(local); one["luiza_entry_model"] = model
                sigs.extend(detect_luiza_signals(candles, neutral, one))
        else:
            sigs = detect_luiza_signals(candles, neutral, local)
        threshold = int(settings.get("luiza_min_quality", 78))
    else:
        raise ValueError(f"Unsupported strategy: {strategy}")
    sigs = _adjust_historical_context(list(sigs), frames, settings, strategy)
    return [s for s in sigs if int(s.score) >= threshold]


def _signal_schedule(signal: Signal, candles: Sequence[Candle], tf_minutes: int, strategy: str) -> Tuple[int, int, str]:
    start_bar = candles[signal.entry_idx].time_ms
    end_bar = start_bar + tf_minutes * 60_000
    if strategy == "SMART_MONEY":
        return start_bar, end_bar, "LIMIT"
    return end_bar, end_bar + tf_minutes * 60_000, "MARKET"


def exact_tick_trades(paths: Sequence[str | Path], candles: Sequence[Candle], signals: Sequence[Signal],
                      strategy: str, tf: str, max_holding_bars: int = 80,
                      slippage_points: float = 0.0) -> List[BacktestTrade]:
    """Single-position sequential tick execution for SMART_MONEY / OLD_MONEY.

    Spread is naturally included because long entries use ask and exits use bid; short entries use bid and exits use ask.
    slippage_points is an optional absolute price add-on, not broker points/pips.
    """
    if not signals:
        return []
    mins = TF_MINUTES[tf]
    scheduled = []
    for s in signals:
        start, expiry, mode = _signal_schedule(s, candles, mins, strategy)
        scheduled.append((start, expiry, mode, s))
    scheduled.sort(key=lambda x: x[0])
    si = 0
    pending = None
    active = None
    trades: List[BacktestTrade] = []
    last_tick: Optional[Tick] = None

    first_ts = scheduled[0][0]
    last_ts = scheduled[-1][0] + max_holding_bars * mins * 60_000 + 2 * mins * 60_000
    for tick in iter_ticks(paths, first_ts, last_ts):
        last_tick = tick
        while active is None and pending is None and si < len(scheduled) and scheduled[si][0] <= tick.timestamp_ms:
            pending = scheduled[si]; si += 1
        if active is None and pending is not None:
            start, expiry, mode, sig = pending
            if tick.timestamp_ms > expiry:
                pending = None
                continue
            fill = False
            if mode == "MARKET":
                fill = tick.timestamp_ms >= start
            elif sig.side == "LONG":
                fill = tick.ask <= sig.entry
            else:
                fill = tick.bid >= sig.entry
            if fill:
                entry_px = (tick.ask + slippage_points) if sig.side == "LONG" else (tick.bid - slippage_points)
                risk = abs(entry_px - sig.stop)
                if risk <= 0:
                    pending = None
                    continue
                active = {
                    "sig": sig, "entry_time": tick.timestamp_ms, "entry": entry_px,
                    "deadline": tick.timestamp_ms + max_holding_bars * mins * 60_000,
                    "risk": risk,
                }
                pending = None
        if active is None:
            continue
        sig = active["sig"]
        exit_px = None; outcome = None
        if sig.side == "LONG":
            if tick.bid <= sig.stop:
                exit_px = tick.bid - slippage_points; outcome = "LOSS"
            elif tick.bid >= sig.target:
                exit_px = tick.bid - slippage_points; outcome = "WIN"
        else:
            if tick.ask >= sig.stop:
                exit_px = tick.ask + slippage_points; outcome = "LOSS"
            elif tick.ask <= sig.target:
                exit_px = tick.ask + slippage_points; outcome = "WIN"
        if outcome is None and tick.timestamp_ms >= active["deadline"]:
            exit_px = tick.bid if sig.side == "LONG" else tick.ask
            outcome = "HORIZON"
        if outcome is not None:
            pnl = (exit_px - active["entry"]) if sig.side == "LONG" else (active["entry"] - exit_px)
            r = pnl / active["risk"]
            trades.append(BacktestTrade(
                strategy, sig.side,
                candles[sig.entry_idx].time_ms, active["entry_time"], tick.timestamp_ms,
                active["entry"], exit_px, sig.stop, sig.target, outcome, r, sig.quality_pct,
                note=sig.context_text,
            ))
            active = None
            # Drop signals that appeared while the previous position was open; live max-per-strategy=1 behaves similarly.
            while si < len(scheduled) and scheduled[si][0] <= tick.timestamp_ms:
                si += 1
    return trades


def _grid_levels(seed_entry: float, seed_idx: int, candles: Sequence[Candle], settings: Mapping[str, object], side: str) -> Tuple[List[float], float, float]:
    at = atr(list(candles), int(settings.get("atr_period", 14)))
    a = at[seed_idx] if 0 <= seed_idx < len(at) else None
    if a is None or a <= 0:
        return [], 0.0, 0.0
    a = float(a)
    levels = [seed_entry]
    max_levels = max(1, int(settings.get("grid_max_levels", 4)))
    mode = str(settings.get("grid_spacing_mode", "ATR")).upper()
    if mode == "FIBONACCI":
        ratios = []
        for x in str(settings.get("grid_fib_ratios", "0.236,0.382,0.618,0.786")).replace(";", ",").split(","):
            try:
                v = float(x.strip())
                if v > 0: ratios.append(v)
            except Exception:
                pass
        lookback = max(10, int(settings.get("grid_fib_lookback", 96)))
        rows = candles[max(0, seed_idx-lookback+1):seed_idx+1]
        rng = (max(c.high for c in rows) - min(c.low for c in rows)) if rows else 0.0
        for ratio in ratios[:max_levels-1]:
            levels.append(seed_entry - ratio*rng if side == "LONG" else seed_entry + ratio*rng)
    else:
        spacing = float(settings.get("grid_spacing_atr", .9)) * a
        for level in range(1, max_levels):
            levels.append(seed_entry - level*spacing if side == "LONG" else seed_entry + level*spacing)
    hard = seed_entry - float(settings.get("grid_hard_stop_atr", 6.0))*a if side == "LONG" else seed_entry + float(settings.get("grid_hard_stop_atr", 6.0))*a
    target_dist = float(settings.get("grid_target_atr", .55))*a
    return levels, hard, target_dist


def exact_grid_trades(paths: Sequence[str | Path], candles: Sequence[Candle], seeds: Sequence[Signal], tf: str,
                      settings: Mapping[str, object], max_holding_bars: int = 240) -> List[BacktestTrade]:
    """Tick-sequential bounded grid simulation.

    This mirrors the v5/v6 bounded basket concept using a fixed seed ATR / Fibonacci reference for each basket.
    It includes bid/ask spread but not broker-specific commission, swap, stop-out mechanics or slippage gaps.
    """
    if not seeds:
        return []
    mins = TF_MINUTES[tf]
    schedule = []
    for s in seeds:
        start = candles[s.entry_idx].time_ms + mins*60_000
        schedule.append((start, s))
    schedule.sort(key=lambda x: x[0])
    si = 0; basket = None; trades: List[BacktestTrade] = []
    first = schedule[0][0]; last = schedule[-1][0] + max_holding_bars*mins*60_000
    for tick in iter_ticks(paths, first, last):
        if basket is None:
            while si < len(schedule) and schedule[si][0] <= tick.timestamp_ms:
                start, seed = schedule[si]; si += 1
                side = seed.side
                entry0 = tick.ask if side == "LONG" else tick.bid
                levels, hard, target_dist = _grid_levels(entry0, seed.entry_idx, candles, settings, side)
                if not levels:
                    continue
                mult = min(float(settings.get("grid_multiplier",1.4)), float(settings.get("grid_multiplier_hard_cap",2.0)))
                volumes = [mult**i for i in range(len(levels))]
                basket = {
                    "seed":seed, "side":side, "start":tick.timestamp_ms, "entries":[(entry0,volumes[0])],
                    "levels":levels, "volumes":volumes, "next":1, "hard":hard, "target_dist":target_dist,
                    "deadline":tick.timestamp_ms+max_holding_bars*mins*60_000,
                }
                break
        if basket is None:
            continue
        side = basket["side"]
        # Add adverse levels before exit test, matching the concept of an already configured ladder.
        while basket["next"] < len(basket["levels"]):
            trigger = basket["levels"][basket["next"]]
            ready = tick.ask <= trigger if side == "LONG" else tick.bid >= trigger
            if not ready:
                break
            px = tick.ask if side == "LONG" else tick.bid
            basket["entries"].append((px, basket["volumes"][basket["next"]]))
            basket["next"] += 1
        total_v = sum(v for _,v in basket["entries"])
        weighted = sum(px*v for px,v in basket["entries"]) / total_v
        target = weighted + basket["target_dist"] if side == "LONG" else weighted - basket["target_dist"]
        exit_px = None; outcome = None
        if side == "LONG":
            if tick.bid <= basket["hard"]:
                exit_px=tick.bid; outcome="LOSS"
            elif tick.bid >= target:
                exit_px=tick.bid; outcome="WIN"
        else:
            if tick.ask >= basket["hard"]:
                exit_px=tick.ask; outcome="LOSS"
            elif tick.ask <= target:
                exit_px=tick.ask; outcome="WIN"
        if outcome is None and tick.timestamp_ms >= basket["deadline"]:
            exit_px=tick.bid if side=="LONG" else tick.ask; outcome="HORIZON"
        if outcome is not None:
            pnl = sum(((exit_px-px) if side=="LONG" else (px-exit_px))*v for px,v in basket["entries"])
            worst = sum((abs(basket["hard"]-px))*v for px,v in basket["entries"])
            r = pnl/worst if worst>0 else 0.0
            seed=basket["seed"]
            trades.append(BacktestTrade(
                "GRID_MARTINGALE", side, candles[seed.entry_idx].time_ms, basket["start"], tick.timestamp_ms,
                weighted, exit_px, basket["hard"], target, outcome, r, seed.quality_pct,
                levels=len(basket["entries"]), note=seed.context_text,
            ))
            basket=None
            while si < len(schedule) and schedule[si][0] <= tick.timestamp_ms:
                si += 1
    return trades



def exact_hare_trades(paths: Sequence[str | Path], candles: Sequence[Candle], seeds: Sequence[Signal], tf: str,
                      settings: Mapping[str, object], max_holding_bars: int = 240) -> List[BacktestTrade]:
    """Tick-sequential Herman Adaptive Recovery basket simulation.

    It models bounded ATR/Fibonacci levels, linear/progressive sizing, rollback distance,
    dynamic basket TP and a fixed hard stop.  When `hare_rollback_candle` is enabled,
    confirmation is evaluated on the completed execution-timeframe bar before adding a level.
    """
    if not seeds:
        return []
    mins = TF_MINUTES[tf]
    mapped = recovery_as_grid_settings(dict(settings))
    schedule = sorted((candles[x.entry_idx].time_ms + mins*60_000, x) for x in seeds)
    si = 0; basket = None; trades: List[BacktestTrade] = []
    first = schedule[0][0]; last = schedule[-1][0] + max_holding_bars*mins*60_000
    bar_ms = mins * 60_000

    def target_distance(level_count, seed_atr):
        base = float(settings.get("hare_target_atr", .55))
        decay = max(0.0, float(settings.get("hare_target_decay_per_level", .08)))
        floor = max(.05, float(settings.get("hare_min_target_atr", .20)))
        return max(floor, base*(1.0-decay*max(0, level_count-1))) * seed_atr

    for tick in iter_ticks(paths, first, last):
        mid = (tick.bid + tick.ask) / 2.0
        if basket is None:
            while si < len(schedule) and schedule[si][0] <= tick.timestamp_ms:
                _, seed = schedule[si]; si += 1
                side = seed.side
                entry0 = tick.ask if side == "LONG" else tick.bid
                levels, hard, _ = _grid_levels(entry0, seed.entry_idx, candles, mapped, side)
                if not levels:
                    continue
                av = atr(list(candles), int(settings.get("atr_period",14)))
                seed_atr = av[seed.entry_idx] if seed.entry_idx < len(av) else None
                if seed_atr is None or seed_atr <= 0:
                    continue
                mult = float(mapped.get("grid_multiplier",1.0))
                volumes = [mult**i for i in range(len(levels))]
                bstart = (tick.timestamp_ms // bar_ms) * bar_ms
                basket = {
                    "seed":seed,"side":side,"start":tick.timestamp_ms,"entries":[(entry0,volumes[0])],
                    "levels":levels,"volumes":volumes,"next":1,"hard":hard,"seed_atr":float(seed_atr),
                    "deadline":tick.timestamp_ms+max_holding_bars*bar_ms,
                    "armed":False,"extreme":None,"bounce":False,
                    "bar_start":bstart,"bar_open":mid,"bar_last":mid,
                }
                break
        if basket is None:
            continue
        side=basket["side"]
        # Hard stop always has priority. This prevents adding after the basket should already be dead.
        hard_hit = tick.bid <= basket["hard"] if side=="LONG" else tick.ask >= basket["hard"]
        if hard_hit:
            exit_px=tick.bid if side=="LONG" else tick.ask; outcome="LOSS"
        else:
            exit_px=None; outcome=None

        # Completed-bar rollback-candle check.
        new_bar = (tick.timestamp_ms // bar_ms) * bar_ms
        if new_bar != basket["bar_start"]:
            prev_bull = basket["bar_last"] > basket["bar_open"]
            prev_bear = basket["bar_last"] < basket["bar_open"]
            if basket["bounce"] and (not bool(settings.get("hare_rollback_candle",True)) or (prev_bull if side=="LONG" else prev_bear)):
                if basket["next"] < len(basket["levels"]):
                    px=tick.ask if side=="LONG" else tick.bid
                    basket["entries"].append((px,basket["volumes"][basket["next"]])); basket["next"]+=1
                basket["armed"]=False; basket["extreme"]=None; basket["bounce"]=False
            basket["bar_start"]=new_bar; basket["bar_open"]=mid
        basket["bar_last"]=mid

        if outcome is None and basket["next"] < len(basket["levels"]):
            trigger=basket["levels"][basket["next"]]
            adverse = tick.ask <= trigger if side=="LONG" else tick.bid >= trigger
            if adverse:
                basket["armed"]=True
                px=tick.ask if side=="LONG" else tick.bid
                if basket["extreme"] is None: basket["extreme"]=px
                basket["extreme"] = min(basket["extreme"],px) if side=="LONG" else max(basket["extreme"],px)
            if basket["armed"]:
                px=tick.ask if side=="LONG" else tick.bid
                rb=max(0.0,float(settings.get("hare_rollback_atr",.15)))*basket["seed_atr"]
                bounced = px >= basket["extreme"]+rb if side=="LONG" else px <= basket["extreme"]-rb
                if bounced:
                    if bool(settings.get("hare_rollback_candle",True)):
                        basket["bounce"]=True
                    else:
                        basket["entries"].append((px,basket["volumes"][basket["next"]])); basket["next"]+=1
                        basket["armed"]=False; basket["extreme"]=None; basket["bounce"]=False

        total_v=sum(v for _,v in basket["entries"])
        weighted=sum(px*v for px,v in basket["entries"])/total_v
        td=target_distance(len(basket["entries"]),basket["seed_atr"])
        target=weighted+td if side=="LONG" else weighted-td
        if outcome is None:
            target_hit=tick.bid>=target if side=="LONG" else tick.ask<=target
            if target_hit:
                exit_px=tick.bid if side=="LONG" else tick.ask; outcome="WIN"
        if outcome is None and tick.timestamp_ms >= basket["deadline"]:
            exit_px=tick.bid if side=="LONG" else tick.ask; outcome="HORIZON"
        if outcome is not None:
            pnl=sum(((exit_px-px) if side=="LONG" else (px-exit_px))*v for px,v in basket["entries"])
            worst=sum(abs(basket["hard"]-px)*v for px,v in basket["entries"])
            r=pnl/worst if worst>0 else 0.0
            seed=basket["seed"]
            trades.append(BacktestTrade(
                "HERMAN_RECOVERY",side,candles[seed.entry_idx].time_ms,basket["start"],tick.timestamp_ms,
                weighted,exit_px,basket["hard"],target,outcome,r,seed.quality_pct,
                levels=len(basket["entries"]),note=seed.context_text,
            ))
            basket=None
            while si < len(schedule) and schedule[si][0] <= tick.timestamp_ms:
                si+=1
    return trades

def metrics_from_trades(trades: Sequence[BacktestTrade]) -> BacktestMetrics:
    m = BacktestMetrics(trades=len(trades))
    if not trades:
        return m
    rs = [float(t.r_multiple) for t in trades]
    m.wins = sum(1 for t in trades if t.r_multiple > 0 and t.outcome == "WIN")
    m.losses = sum(1 for t in trades if t.r_multiple < 0 and t.outcome == "LOSS")
    m.horizon_exits = sum(1 for t in trades if t.outcome == "HORIZON")
    m.win_rate = 100.0 * sum(1 for r in rs if r > 0) / len(rs)
    m.expectancy_r = sum(rs)/len(rs)
    pos=[r for r in rs if r>0]; neg=[r for r in rs if r<0]
    m.average_win_r = sum(pos)/len(pos) if pos else 0.0
    m.average_loss_r = sum(neg)/len(neg) if neg else 0.0
    gross_win=sum(pos); gross_loss=abs(sum(neg))
    m.profit_factor = gross_win/gross_loss if gross_loss>0 else (math.inf if gross_win>0 else 0.0)
    m.net_r = sum(rs)
    equity=0.0; peak=0.0; maxdd=0.0; streak=0; maxstreak=0
    for r in rs:
        equity += r; peak=max(peak,equity); maxdd=max(maxdd,peak-equity)
        if r<0: streak+=1; maxstreak=max(maxstreak,streak)
        else: streak=0
    m.max_drawdown_r=maxdd
    m.recovery_factor=m.net_r/maxdd if maxdd>0 else (math.inf if m.net_r>0 else 0.0)
    m.max_consecutive_losses=maxstreak
    m.avg_levels=sum(t.levels for t in trades)/len(trades)
    return m


def run_tick_backtest(paths: Sequence[str | Path], symbol: str, strategy: str, settings: Mapping[str, object],
                      execution_tf: str = "M15", start_ms: Optional[int] = None,
                      end_ms: Optional[int] = None) -> ResearchResult:
    if execution_tf not in TF_MINUTES:
        raise ValueError(f"Unsupported research timeframe {execution_tf}")
    local = dict(settings); local["research_execution_tf"] = execution_tf
    frames, ticks = build_bars(paths, periods=(execution_tf,"H4","D1"), start_ms=start_ms, end_ms=end_ms)
    candles=frames[execution_tf]
    if len(candles)<300:
        raise TickDataError("Not enough bars after tick aggregation")
    signals=generate_historical_signals(frames,strategy,local)
    if strategy.upper()=="GRID_MARTINGALE":
        trades=exact_grid_trades(paths,candles,signals,execution_tf,local,int(local.get("research_grid_horizon_bars",240)))
    elif strategy.upper() in ("HERMAN_RECOVERY", "LUIZA"):
        exact_settings = luiza_as_hare_settings(local) if strategy.upper() == "LUIZA" else local
        trades=exact_hare_trades(paths,candles,signals,execution_tf,exact_settings,int(local.get("research_grid_horizon_bars",240)))
        if strategy.upper() == "LUIZA":
            for trade in trades:
                trade.strategy = "LUIZA"
    else:
        trades=exact_tick_trades(paths,candles,signals,strategy.upper(),execution_tf,int(local.get("backtest_horizon_bars",80)),float(local.get("research_slippage_price",0.0)))
    metrics=metrics_from_trades(trades)
    return ResearchResult(
        symbol=symbol, strategy=strategy.upper(), timeframe=execution_tf,
        start_ms=candles[0].time_ms, end_ms=candles[-1].time_ms,
        bars=len(candles), ticks_seen=ticks, candidate_signals=len(signals),
        metrics=metrics, trades=trades, settings=local,
        notes=[
            "Tick execution uses Bid/Ask chronology from the supplied dataset.",
            "Broker-specific commissions, swaps, financing, execution latency and gap slippage require separate calibration to TechnoInvest/XOH live records.",
            "Research metrics are historical, not a probability guarantee.",
        ],
    )


def bar_screen_metrics(candles: Sequence[Candle], signals: Sequence[Signal], max_bars: int = 80) -> BacktestMetrics:
    rows=[]
    for s in signals:
        o=signal_outcome(list(candles),s,max_bars)
        if o=="WIN": r=s.rr
        elif o=="LOSS": r=-1.0
        else: continue
        rows.append(BacktestTrade("SCREEN",s.side,0,0,0,s.entry,s.target if r>0 else s.stop,s.stop,s.target,o,r,s.quality_pct))
    return metrics_from_trades(rows)


def robust_score(m: BacktestMetrics) -> float:
    """Conservative research score; discourages tiny samples and deep drawdowns."""
    if m.trades < 30:
        return -999.0 + m.trades
    pf=min(4.0,m.profit_factor if math.isfinite(m.profit_factor) else 4.0)
    return 20.0*m.expectancy_r + 3.0*pf + 0.15*min(m.trades,500) - 2.0*m.max_drawdown_r - 0.5*m.max_consecutive_losses


def save_research_result(result: ResearchResult, output_dir: str | Path) -> Path:
    out=Path(output_dir); out.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now().strftime("%Y%m%d_%H%M%S")
    root=out/f"{result.symbol}_{result.strategy}_{result.timeframe}_{stamp}"
    root.mkdir(parents=True,exist_ok=True)
    summary={
        "symbol":result.symbol,"strategy":result.strategy,"timeframe":result.timeframe,
        "start_ms":result.start_ms,"end_ms":result.end_ms,"bars":result.bars,"ticks_seen":result.ticks_seen,
        "candidate_signals":result.candidate_signals,"metrics":asdict(result.metrics),"settings":result.settings,"notes":result.notes,
    }
    (root/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    with (root/"trades.csv").open("w",encoding="utf-8-sig",newline="") as fh:
        fields=list(BacktestTrade.__dataclass_fields__.keys())
        w=csv.DictWriter(fh,fieldnames=fields); w.writeheader()
        for t in result.trades: w.writerow(asdict(t))
    return root
