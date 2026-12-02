from __future__ import annotations

"""Walk-forward parameter search for v8 Research Lab.

This is intentionally a robustness optimizer rather than a historical-profit maximizer.
It first screens candidates on OHLC bars generated from raw ticks, scores train and
validation periods separately, then tick-validates only the best candidates on the
out-of-sample period.  The resulting .tialgo package contains the research metadata.
"""

import copy
import json
import math
import random
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from algorithm_packages import package_from_settings, save_package
from research_engine import (
    BacktestMetrics, BacktestTrade, TF_MINUTES, bar_screen_metrics, build_bars,
    exact_grid_trades, exact_hare_trades, exact_tick_trades, generate_historical_signals,
    metrics_from_trades, robust_score,
)
from smc_engine import signal_outcome
from luiza_strategy import luiza_as_hare_settings


@dataclass
class CandidateResult:
    rank_score: float
    settings: Dict[str, object]
    train: BacktestMetrics
    validation: BacktestMetrics
    test_bar: BacktestMetrics
    test_tick: Optional[BacktestMetrics] = None
    test_tick_trades: int = 0


def _choice(rng: random.Random, values):
    return values[rng.randrange(len(values))]


def mutate_settings(base: Mapping[str, object], strategy: str, rng: random.Random) -> Dict[str, object]:
    s=copy.deepcopy(dict(base))
    st=strategy.upper()
    if st=="SMART_MONEY":
        s.update({
            "swing_left":_choice(rng,[2,3,4,5]),
            "swing_right":_choice(rng,[2,3,4,5]),
            "displacement_atr":_choice(rng,[1.00,1.10,1.20,1.35,1.50,1.70]),
            "stop_buffer_atr":_choice(rng,[0.08,0.12,0.15,0.20,0.28]),
            "max_retrace_bars":_choice(rng,[8,12,16,20,28,36]),
            "min_rr":_choice(rng,[1.4,1.6,1.8,2.0,2.3,2.6]),
            "min_quality_score":_choice(rng,[55,60,65,70,75,80]),
        })
    elif st=="OLD_MONEY":
        fast=_choice(rng,[20,30,40,50,60]); slow=_choice(rng,[100,150,200,250])
        if fast>=slow: fast=min(60,slow//3)
        s.update({
            "old_fast_ema":fast,"old_slow_ema":slow,
            "old_pullback_ema":_choice(rng,[10,15,20,30,40]),
            "old_rsi_period":_choice(rng,[8,10,14,18,21]),
            "old_rsi_long_trigger":_choice(rng,[38.0,42.0,45.0,48.0]),
            "old_rsi_short_trigger":_choice(rng,[52.0,55.0,58.0,62.0]),
            "old_pullback_atr":_choice(rng,[0.35,0.50,0.65,0.80,1.00]),
            "old_stop_atr":_choice(rng,[0.8,1.0,1.2,1.5,1.8]),
            "old_min_rr":_choice(rng,[1.5,1.8,2.0,2.3,2.6,3.0]),
            "old_min_quality":_choice(rng,[55,60,65,70,75,80]),
            "old_slope_bars":_choice(rng,[4,6,8,12,16]),
            "old_swing_lookback":_choice(rng,[6,10,14,20]),
        })
    elif st=="GRID_MARTINGALE":
        mode=_choice(rng,["ATR","FIBONACCI"])
        s.update({
            "grid_spacing_mode":mode,
            "grid_boll_period":_choice(rng,[14,20,24,30]),
            "grid_boll_std":_choice(rng,[1.7,2.0,2.2,2.5,2.8]),
            "grid_rsi_period":_choice(rng,[8,10,14,18]),
            "grid_rsi_long":_choice(rng,[22.0,25.0,28.0,30.0,33.0]),
            "grid_rsi_short":_choice(rng,[67.0,70.0,72.0,75.0,78.0]),
            "grid_min_quality":_choice(rng,[60,65,70,75,80]),
            "grid_multiplier":_choice(rng,[1.0,1.15,1.25,1.4,1.55,1.7]),
            "grid_max_levels":_choice(rng,[2,3,4,5]),
            "grid_spacing_atr":_choice(rng,[0.55,0.75,0.9,1.1,1.35]),
            "grid_target_atr":_choice(rng,[0.35,0.45,0.55,0.7,0.9]),
            "grid_hard_stop_atr":_choice(rng,[4.0,5.0,6.0,7.0,8.0]),
            "grid_fib_lookback":_choice(rng,[48,72,96,144,192]),
            "grid_fib_ratios":_choice(rng,["0.236,0.382,0.618","0.236,0.382,0.618,0.786","0.146,0.236,0.382,0.5,0.618"]),
            "grid_allow_countertrend":False,
        })
        # Keep bounded martingale guard.
        s["grid_multiplier_hard_cap"]=min(2.0,float(s.get("grid_multiplier_hard_cap",2.0)))
        if s["grid_spacing_mode"]=="FIBONACCI":
            max_fibs=len(str(s["grid_fib_ratios"]).split(","))+1
            s["grid_max_levels"]=min(int(s["grid_max_levels"]),max_fibs)
    elif st in ("HERMAN_RECOVERY", "LUIZA"):
        prefix = "hare" if st == "HERMAN_RECOVERY" else "luiza"
        mode=_choice(rng,["ATR","FIBONACCI"])
        volume_mode=_choice(rng,["LINEAR","PROGRESSIVE","PROGRESSIVE"])
        mult=1.0 if volume_mode=="LINEAR" else _choice(rng,[1.15,1.25,1.35,1.50])
        s.update({
            f"{prefix}_entry_model":_choice(rng,["BOLLINGER","FRACTAL","SMART_MONEY","HYBRID"]),
            f"{prefix}_spacing_mode":mode,
            f"{prefix}_volume_mode":volume_mode,
            f"{prefix}_min_quality":_choice(rng,[65,70,75,80,85]),
            f"{prefix}_boll_period":_choice(rng,[14,20,24,30,40]),
            f"{prefix}_boll_std":_choice(rng,[1.8,2.0,2.2,2.4,2.6]),
            f"{prefix}_rsi_period":_choice(rng,[10,14,18]),
            f"{prefix}_rsi_long":_choice(rng,[25.0,28.0,31.0,34.0]),
            f"{prefix}_rsi_short":_choice(rng,[66.0,69.0,72.0,75.0]),
            f"{prefix}_fractal_left":_choice(rng,[2,3,4,5]),
            f"{prefix}_fractal_right":_choice(rng,[2,3,4,5]),
            f"{prefix}_fractal_rsi_long":_choice(rng,[38.0,42.0,46.0]),
            f"{prefix}_fractal_rsi_short":_choice(rng,[54.0,58.0,62.0]),
            f"{prefix}_smc_displacement_atr":_choice(rng,[1.0,1.15,1.3,1.5]),
            f"{prefix}_smc_min_rr":_choice(rng,[1.2,1.4,1.6,1.8]),
            f"{prefix}_hybrid_window_bars":_choice(rng,[2,4,6]),
            f"{prefix}_hybrid_min_models":_choice(rng,[2,2,3]),
            f"{prefix}_multiplier":mult,
            f"{prefix}_multiplier_hard_cap":1.70,
            f"{prefix}_max_levels":_choice(rng,[2,3,4,5]),
            f"{prefix}_spacing_atr":_choice(rng,[0.65,0.8,1.0,1.2,1.45]),
            f"{prefix}_fib_lookback":_choice(rng,[48,72,96,144,192]),
            f"{prefix}_fib_ratios":_choice(rng,["0.382,0.618","0.236,0.382,0.618","0.146,0.236,0.382,0.5"]),
            f"{prefix}_rollback_enabled":True,
            f"{prefix}_rollback_atr":_choice(rng,[0.08,0.12,0.15,0.20,0.25]),
            f"{prefix}_rollback_candle":_choice(rng,[True,True,False]),
            f"{prefix}_target_atr":_choice(rng,[0.35,0.45,0.55,0.70,0.85]),
            f"{prefix}_target_decay_per_level":_choice(rng,[0.04,0.06,0.08,0.10]),
            f"{prefix}_min_target_atr":_choice(rng,[0.15,0.20,0.25,0.30]),
            f"{prefix}_hard_stop_atr":_choice(rng,[4.5,5.0,5.5,6.0,7.0]),
            f"{prefix}_allow_countertrend":False,
        })
        if mode=="FIBONACCI":
            max_fibs=len(str(s[f"{prefix}_fib_ratios"]).split(","))+1
            s[f"{prefix}_max_levels"]=min(int(s[f"{prefix}_max_levels"]),max_fibs)
    else:
        raise ValueError(strategy)
    return s


def _metrics_for_period(candles, signals, start_ms:int, end_ms:int, max_bars:int) -> BacktestMetrics:
    rows=[]
    for sig in signals:
        ts=candles[sig.entry_idx].time_ms
        if ts<start_ms or ts>=end_ms: continue
        outcome=signal_outcome(candles,sig,max_bars)
        if outcome=="WIN": r=sig.rr if sig.rr>0 else 1.0
        elif outcome=="LOSS": r=-1.0
        else: continue
        rows.append(BacktestTrade("SCREEN",sig.side,ts,ts,ts,sig.entry,sig.target if r>0 else sig.stop,sig.stop,sig.target,outcome,r,sig.quality_pct))
    return metrics_from_trades(rows)


def _rank(train:BacktestMetrics,val:BacktestMetrics)->float:
    # Both periods must work. A candidate that collapses out of sample is penalized heavily.
    if train.trades<30 or val.trades<12: return -10000 + train.trades + val.trades
    if train.expectancy_r<=0 or val.expectancy_r<=0: return -5000 + 10*(train.expectancy_r+val.expectancy_r)
    base=min(robust_score(train),robust_score(val))
    stability=10.0-abs(train.expectancy_r-val.expectancy_r)*10.0
    return base+stability


def optimize(paths:Sequence[str|Path], symbol:str, strategy:str, base_settings:Mapping[str,object],
             execution_tf:str="M15", trials:int=60, top_tick:int=5, seed:int=20260814,
             progress=None) -> Tuple[List[CandidateResult], Dict[str,object]]:
    local=dict(base_settings); local["research_execution_tf"]=execution_tf
    frames,ticks=build_bars(paths,(execution_tf,"H4","D1"))
    candles=frames[execution_tf]
    if len(candles)<1000: raise ValueError("Need at least 1000 execution bars for optimization")
    t0=candles[0].time_ms; t1=candles[-1].time_ms
    span=t1-t0
    train_end=t0+int(span*0.60); val_end=t0+int(span*0.80)
    rng=random.Random(seed)
    candidates=[]
    max_bars=int(local.get("backtest_horizon_bars",80))
    for i in range(max(1,int(trials))):
        s=mutate_settings(local,strategy,rng)
        s["research_execution_tf"]=execution_tf
        sigs=generate_historical_signals(frames,strategy,s)
        train=_metrics_for_period(candles,sigs,t0,train_end,max_bars)
        val=_metrics_for_period(candles,sigs,train_end,val_end,max_bars)
        test=_metrics_for_period(candles,sigs,val_end,t1+1,max_bars)
        score=_rank(train,val)
        candidates.append(CandidateResult(score,s,train,val,test))
        if progress: progress(i+1,trials,score)
    candidates.sort(key=lambda x:x.rank_score,reverse=True)

    # Exact tick OOS validation only for robust top candidates.
    for cand in candidates[:max(1,int(top_tick))]:
        sigs=generate_historical_signals(frames,strategy,cand.settings)
        sigs=[x for x in sigs if candles[x.entry_idx].time_ms>=val_end]
        if strategy.upper()=="GRID_MARTINGALE":
            trades=exact_grid_trades(paths,candles,sigs,execution_tf,cand.settings,int(cand.settings.get("research_grid_horizon_bars",240)))
        elif strategy.upper() in ("HERMAN_RECOVERY", "LUIZA"):
            exact_settings = luiza_as_hare_settings(cand.settings) if strategy.upper() == "LUIZA" else cand.settings
            trades=exact_hare_trades(paths,candles,sigs,execution_tf,exact_settings,int(cand.settings.get("research_grid_horizon_bars",240)))
            if strategy.upper() == "LUIZA":
                for trade in trades:
                    trade.strategy = "LUIZA"
        else:
            trades=exact_tick_trades(paths,candles,sigs,strategy.upper(),execution_tf,int(cand.settings.get("backtest_horizon_bars",80)),float(cand.settings.get("research_slippage_price",0.0)))
        # Exact executor starts at first OOS signal, so all returned trades are OOS.
        cand.test_tick=metrics_from_trades(trades); cand.test_tick_trades=len(trades)
        if cand.test_tick.trades>=10 and cand.test_tick.expectancy_r<=0:
            cand.rank_score-=2500
        elif cand.test_tick.trades>=10:
            cand.rank_score += 20*cand.test_tick.expectancy_r - cand.test_tick.max_drawdown_r
    candidates.sort(key=lambda x:x.rank_score,reverse=True)
    meta={"ticks_seen":ticks,"bars":len(candles),"start_ms":t0,"train_end_ms":train_end,"validation_end_ms":val_end,"end_ms":t1}
    return candidates,meta


def _stability_score(candidate: CandidateResult) -> float:
    """0-100 robustness score. Rewards positive, similar train/validation/OOS expectancy and sample size."""
    parts=[]
    for m in (candidate.train, candidate.validation, candidate.test_tick or candidate.test_bar):
        e=float(m.expectancy_r)
        pos=max(0.0,min(1.0,e/0.5))
        dd=max(0.0,float(m.max_drawdown_r))
        dd_score=1.0/(1.0+dd/20.0)
        n_score=min(1.0,float(m.trades)/100.0)
        parts.append(0.55*pos+0.25*dd_score+0.20*n_score)
    exps=[candidate.train.expectancy_r,candidate.validation.expectancy_r,(candidate.test_tick or candidate.test_bar).expectancy_r]
    spread=max(exps)-min(exps)
    consistency=max(0.0,1.0-min(1.0,abs(spread)/0.5))
    score=(sum(parts)/len(parts))*80.0+consistency*20.0
    return round(max(0.0,min(100.0,score)),2)


def export_best_tialgo(candidate:CandidateResult, symbol:str, strategy:str, timeframe:str, meta:Mapping[str,object], output:str|Path)->Path:
    tick=asdict(candidate.test_tick) if candidate.test_tick else None
    test_metric=candidate.test_tick or candidate.test_bar
    stability=_stability_score(candidate)
    research={
        "status":"WALK_FORWARD_TICK_VALIDATED" if candidate.test_tick else "WALK_FORWARD_BAR_VALIDATED",
        "symbol":symbol,"timeframe":timeframe,"generated_utc":datetime.now(timezone.utc).isoformat(),
        "rank_score":candidate.rank_score,"stability_score":stability,"expectancy_r":float(test_metric.expectancy_r),
        "train":asdict(candidate.train),"validation":asdict(candidate.validation),
        "test_bar":asdict(candidate.test_bar),"test_tick":tick,"data_meta":dict(meta),
        "warning":"Historical optimization is not a guarantee. Validate on TechnoInvest DEMO forward data before REAL.",
    }
    routing={"symbols":[str(symbol).upper()],"timeframes":[str(timeframe).upper()],"regimes":["RANGE","TREND","HIGH_VOL"]}
    pkg=package_from_settings(strategy,candidate.settings,name=f"{strategy} {symbol} {timeframe} robust research",version="1.0",author="Herman Batts",description="Generated by TechnoInvest Trading Lab 8.0 Research Optimizer.",research=research,routing=routing)
    return save_package(pkg,output)
