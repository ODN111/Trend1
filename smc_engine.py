"""Deterministic Smart Money Concepts engine for TechnoInvest Smart Money v2.

This module converts subjective SMC ideas into reproducible rules.  The quality
score is a confluence score (0..100), NOT a probability of profit.  Historical
hit-rate is calculated separately from completed historical signals.
"""
from __future__ import annotations
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Tuple
from models import Candle, Zone, Signal


def _true_ranges(candles: List[Candle]) -> List[float]:
    out=[]
    for i,c in enumerate(candles):
        if i == 0:
            out.append(c.high-c.low)
        else:
            pc=candles[i-1].close
            out.append(max(c.high-c.low, abs(c.high-pc), abs(c.low-pc)))
    return out


def atr(candles: List[Candle], period: int=14) -> List[Optional[float]]:
    trs=_true_ranges(candles)
    vals:List[Optional[float]]=[None]*len(candles)
    if len(candles) < period:
        return vals
    first=sum(trs[:period])/period
    vals[period-1]=first
    prev=first
    alpha=1.0/period
    for i in range(period, len(candles)):
        prev=alpha*trs[i] + (1-alpha)*prev
        vals[i]=prev
    return vals


def confirmed_pivots(candles: List[Candle], left:int=3, right:int=3) -> Tuple[List[Optional[float]],List[Optional[float]]]:
    """Confirmed pivots only; right-side confirmation avoids repainting after confirmation."""
    n=len(candles)
    ph:List[Optional[float]]=[None]*n
    pl:List[Optional[float]]=[None]*n
    for i in range(left, n-right):
        hw=[candles[j].high for j in range(i-left,i+right+1)]
        lw=[candles[j].low for j in range(i-left,i+right+1)]
        if candles[i].high == max(hw) and hw.count(candles[i].high)==1:
            ph[i]=candles[i].high
        if candles[i].low == min(lw) and lw.count(candles[i].low)==1:
            pl[i]=candles[i].low
    return ph,pl


def _latest_before(series: List[Optional[float]], idx:int, right:int, count:int=8) -> List[Tuple[int,float]]:
    end=max(0, idx-right+1)
    found=[(i,float(v)) for i,v in enumerate(series[:end]) if v is not None]
    return found[-count:]


def market_bias(candles: List[Candle], left:int=3, right:int=3) -> str:
    ph,pl=confirmed_pivots(candles,left,right)
    hs=[float(v) for v in ph if v is not None][-2:]
    ls=[float(v) for v in pl if v is not None][-2:]
    if len(hs)<2 or len(ls)<2:
        return "RANGE"
    if hs[-1]>hs[-2] and ls[-1]>ls[-2]: return "BULLISH"
    if hs[-1]<hs[-2] and ls[-1]<ls[-2]: return "BEARISH"
    return "RANGE"


def fvg_at(candles: List[Candle], i:int) -> Optional[Zone]:
    if i<2: return None
    if candles[i].low > candles[i-2].high:
        return Zone(candles[i-2].high,candles[i].low,i,"BULLISH_FVG")
    if candles[i].high < candles[i-2].low:
        return Zone(candles[i].high,candles[i-2].low,i,"BEARISH_FVG")
    return None


def last_opposite_zone(candles: List[Candle], end_idx:int, side:str, lookback:int=8) -> Optional[Zone]:
    start=max(0,end_idx-lookback)
    for j in range(end_idx-1,start-1,-1):
        c=candles[j]
        if side=="LONG" and c.close<c.open:
            return Zone(c.low,c.open,j,"BULLISH_OB")
        if side=="SHORT" and c.close>c.open:
            return Zone(c.open,c.high,j,"BEARISH_OB")
    return None


def intersect(a:Optional[Zone], b:Optional[Zone], idx:int) -> Optional[Zone]:
    if not a or not b: return None
    lo=max(a.low,b.low); hi=min(a.high,b.high)
    if lo<=hi: return Zone(lo,hi,idx,"CONFLUENCE")
    return None


def _touches(c:Candle,z:Zone)->bool:
    return c.low<=z.high and c.high>=z.low


def _target(levels:List[Tuple[int,float]], entry:float, stop:float, side:str, min_rr:float)->Optional[float]:
    risk=abs(entry-stop)
    if risk<=0: return None
    vals=[v for _,v in levels]
    if side=="LONG":
        for t in sorted(v for v in vals if v>entry):
            if (t-entry)/risk>=min_rr: return t
    else:
        for t in sorted((v for v in vals if v<entry), reverse=True):
            if (entry-t)/risk>=min_rr: return t
    return None


def _equal_level(levels: List[Tuple[int,float]], last_level:float, tolerance:float) -> bool:
    if len(levels)<2 or tolerance<=0: return False
    # Exclude the last pivot itself and look for a nearby previous pivot.
    return any(abs(v-last_level)<=tolerance for _,v in levels[:-1])


def _premium_discount_ok(side:str, entry:float, highs:List[Tuple[int,float]], lows:List[Tuple[int,float]]) -> bool:
    if not highs or not lows: return False
    hi=max(v for _,v in highs)
    lo=min(v for _,v in lows)
    if hi<=lo: return False
    eq=(hi+lo)/2.0
    return entry<=eq if side=="LONG" else entry>=eq


def _quality_score(*, side:str, context_bias:str, fvg:Optional[Zone], ob:Optional[Zone], overlap:Optional[Zone],
                   rr:float, displacement_ratio:float, premium_discount_ok:bool, equal_liquidity:bool,
                   retrace_bars:int) -> Tuple[int,Tuple[str,...]]:
    score=35
    factors=["Liquidity sweep + structural confirmation"]

    expected="BULLISH" if side=="LONG" else "BEARISH"
    if context_bias==expected:
        score+=14; factors.append("HTF bias aligned")
    elif context_bias=="RANGE":
        score+=5; factors.append("HTF range / neutral")

    if displacement_ratio>=1.8:
        score+=15; factors.append("Strong displacement >= 1.8 ATR")
    elif displacement_ratio>=1.4:
        score+=11; factors.append("Good displacement >= 1.4 ATR")
    else:
        score+=7; factors.append("Confirmed displacement")

    if fvg:
        score+=7; factors.append("FVG present")
    if ob:
        score+=7; factors.append("Order Block present")
    if overlap:
        score+=7; factors.append("FVG + OB confluence")
    if premium_discount_ok:
        score+=7; factors.append("Premium/Discount location")
    if equal_liquidity:
        score+=4; factors.append("Equal highs/lows liquidity")

    if rr>=3.0:
        score+=10; factors.append("RR >= 3.0")
    elif rr>=2.5:
        score+=8; factors.append("RR >= 2.5")
    elif rr>=2.0:
        score+=6; factors.append("RR >= 2.0")
    else:
        score+=3; factors.append("RR above minimum")

    if retrace_bars<=5:
        score+=4; factors.append("Fresh retracement")
    elif retrace_bars<=10:
        score+=2; factors.append("Timely retracement")

    return min(100,score), tuple(factors)


def reference_levels(candles:List[Candle]) -> Dict[str,float]:
    """Previous completed UTC day/week high-low levels derived from available candles."""
    if not candles: return {}
    by_day:Dict[str,List[Candle]]={}
    by_week:Dict[Tuple[int,int],List[Candle]]={}
    for c in candles:
        dt=datetime.fromtimestamp(c.time_ms/1000,timezone.utc)
        by_day.setdefault(dt.strftime("%Y-%m-%d"),[]).append(c)
        iso=dt.isocalendar()
        by_week.setdefault((iso.year,iso.week),[]).append(c)
    days=sorted(by_day)
    weeks=sorted(by_week)
    out:Dict[str,float]={}
    if len(days)>=2:
        prev=by_day[days[-2]]
        out["PDH"]=max(c.high for c in prev); out["PDL"]=min(c.low for c in prev)
    if len(weeks)>=2:
        prev=by_week[weeks[-2]]
        out["PWH"]=max(c.high for c in prev); out["PWL"]=min(c.low for c in prev)
    return out


def detect_signals(candles:List[Candle], context_bias:str="RANGE", swing_left:int=3, swing_right:int=3,
                   atr_period:int=14, displacement_atr:float=1.15, stop_buffer_atr:float=.15,
                   max_retrace_bars:int=20, min_rr:float=1.6)->List[Signal]:
    n=len(candles)
    if n<max(60,atr_period+swing_left+swing_right+10): return []
    at=atr(candles,atr_period)
    ph,pl=confirmed_pivots(candles,swing_left,swing_right)
    result=[]
    start=max(atr_period+5,swing_left+swing_right+5)
    for i in range(start,n-1):
        a=at[i]
        if a is None or a<=0: continue
        highs=_latest_before(ph,i,swing_right,10)
        lows=_latest_before(pl,i,swing_right,10)
        if not highs or not lows: continue
        _,last_hi=highs[-1]; _,last_lo=lows[-1]
        c=candles[i]
        sell_sweep=c.low<last_lo and c.close>last_lo
        buy_sweep=c.high>last_hi and c.close<last_hi
        for side,sweep,liq,sweep_extreme,liq_levels in (
            ("LONG",sell_sweep,last_lo,c.low,lows),
            ("SHORT",buy_sweep,last_hi,c.high,highs),
        ):
            if not sweep: continue
            if side=="LONG" and context_bias=="BEARISH": continue
            if side=="SHORT" and context_bias=="BULLISH": continue
            internal=last_hi if side=="LONG" else last_lo
            confirm=None; fvg=None; ob=None; disp_ratio=0.0
            for k in range(i+1,min(i+7,n)):
                ak=at[k]
                if ak is None or ak<=0: continue
                ck=candles[k]
                body=abs(ck.close-ck.open)
                ratio=body/ak
                disp=ratio>=displacement_atr
                ok=(ck.close>internal and ck.close>ck.open) if side=="LONG" else (ck.close<internal and ck.close<ck.open)
                if ok and disp:
                    confirm=k; disp_ratio=ratio; fvg=fvg_at(candles,k); ob=last_opposite_zone(candles,k,side); break
            if confirm is None: continue
            overlap=intersect(fvg,ob,confirm)
            zone=overlap or fvg or ob
            if not zone: continue
            entry_i=None
            for r in range(confirm+1,min(confirm+1+max_retrace_bars,n)):
                if _touches(candles[r],zone): entry_i=r; break
            if entry_i is None: continue
            entry=zone.mid
            if side=="LONG":
                stop=min(sweep_extreme,zone.low)-stop_buffer_atr*a
                target=_target(highs,entry,stop,side,min_rr)
            else:
                stop=max(sweep_extreme,zone.high)+stop_buffer_atr*a
                target=_target(lows,entry,stop,side,min_rr)
            if target is None: continue
            risk=abs(entry-stop)
            reward=(target-entry) if side=="LONG" else (entry-target)
            rr=reward/risk if risk else 0
            if rr<min_rr: continue

            eq_liq=_equal_level(liq_levels,liq,max(a*0.20,abs(liq)*0.00015))
            pd_ok=_premium_discount_ok(side,entry,highs,lows)
            retrace_bars=max(0,entry_i-confirm)
            score,factors=_quality_score(
                side=side,context_bias=context_bias,fvg=fvg,ob=ob,overlap=overlap,rr=rr,
                displacement_ratio=disp_ratio,premium_discount_ok=pd_ok,equal_liquidity=eq_liq,retrace_bars=retrace_bars
            )
            reason=(f"{side}: sweep -> structural break + displacement ({disp_ratio:.2f} ATR) -> "
                    f"retrace to {zone.kind}; RR={rr:.2f}; HTF={context_bias}")
            result.append(Signal(
                side,confirm,entry_i,entry,stop,target,rr,score,liq,sweep_extreme,fvg,ob,reason,
                displacement_ratio=disp_ratio,premium_discount_ok=pd_ok,equal_liquidity=eq_liq,
                retrace_bars=retrace_bars,quality_factors=factors
            ))
    dedup={}
    for s in result:
        key=(s.side,s.entry_idx)
        if key not in dedup or s.score>dedup[key].score: dedup[key]=s
    return sorted(dedup.values(),key=lambda s:s.entry_idx)


def signal_outcome(candles:List[Candle], signal:Signal, max_bars:int=80) -> str:
    """Return WIN/LOSS/OPEN/AMBIGUOUS using a conservative bar-based simulation.

    No intrabar tick order is available in OHLC candles. If stop and target are
    both touched in the same bar, the result is AMBIGUOUS and excluded from hit-rate.
    """
    if not candles or signal.entry_idx>=len(candles): return "OPEN"
    end=min(len(candles), signal.entry_idx+1+max_bars)
    for i in range(signal.entry_idx,end):
        c=candles[i]
        if signal.side=="LONG":
            stop_hit=c.low<=signal.stop
            target_hit=c.high>=signal.target
        else:
            stop_hit=c.high>=signal.stop
            target_hit=c.low<=signal.target
        if stop_hit and target_hit: return "AMBIGUOUS"
        if stop_hit: return "LOSS"
        if target_hit: return "WIN"
    return "OPEN"


def outcome_records(candles:List[Candle], signals:List[Signal], max_bars:int=80) -> List[Tuple[int,str,str]]:
    """(score, grade, outcome) for completed, unambiguous historical signals."""
    rows=[]
    for s in signals:
        outcome=signal_outcome(candles,s,max_bars)
        if outcome in ("WIN","LOSS"):
            rows.append((s.score,s.grade,outcome))
    return rows


def estimate_hit_rate(records:Iterable[Tuple[int,str,str]], score:int, grade:str, min_sample:int=6) -> Tuple[Optional[float],int,str]:
    """Empirical historical hit-rate. Prefers same score band, then same grade.

    Returns (percentage, sample_count, scope).  It is not a forecast guarantee.
    """
    rows=list(records)
    lo=(score//10)*10
    hi=min(100,lo+9)
    band=[r for r in rows if lo<=r[0]<=hi]
    scope=f"score {lo}-{hi}"
    chosen=band
    if len(chosen)<min_sample:
        chosen=[r for r in rows if r[1]==grade]
        scope=f"class {grade}"
    if len(chosen)<min_sample:
        return None,len(chosen),scope
    wins=sum(1 for _,_,o in chosen if o=="WIN")
    return 100.0*wins/len(chosen),len(chosen),scope


def attach_historical_probability(candles:List[Candle], signals:List[Signal], min_sample:int=6,
                                  max_bars:int=80, external_records:Optional[Iterable[Tuple[int,str,str]]]=None) -> List[Signal]:
    """Mutate signals with empirical hit-rate based on historical completed signals."""
    local_records=outcome_records(candles,signals,max_bars)
    pool=list(external_records) if external_records is not None else local_records
    for s in signals:
        # Avoid using this signal's own outcome to grade itself when local only: use records from older signals.
        if external_records is None:
            older=[]
            for old in signals:
                if old.entry_idx>=s.entry_idx: continue
                o=signal_outcome(candles,old,max_bars)
                if o in ("WIN","LOSS"): older.append((old.score,old.grade,o))
            source=older
        else:
            source=pool
        rate,n,scope=estimate_hit_rate(source,s.score,s.grade,min_sample)
        s.historical_hit_rate=rate; s.historical_sample=n; s.probability_scope=scope
    return signals
