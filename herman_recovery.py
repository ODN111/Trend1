from __future__ import annotations

"""Herman Adaptive Recovery Engine (HARE) for TechnoInvest Trading Lab v8.

Design goals:
- separate *entry intelligence* from *recovery geometry*;
- support Bollinger, Fractal Sweep, Smart Money and Hybrid seed models;
- linear or progressive position sizing, ATR or Fibonacci spacing;
- rollback confirmation before averaging;
- dynamic basket target as levels accumulate;
- hard basket stop, deposit risk budget and all existing broker guards.

This is a deterministic research/trading engine.  Luiza presets shipped with v8 are
heuristic starting profiles until Research Lab produces validated OOS statistics.
"""

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from grid_martingale import GridAction, GridMartingaleController, parse_fib_ratios
from market_context import apply_mtf_quality
from models import Candle, MTFAnalysis, Signal, TradePlan, TradeResult
from risk_manager import strategy_risk_budget
from smc_engine import atr, confirmed_pivots, detect_signals
from strategy_engines import detect_grid_seed_signals, rsi
from trading import TradingGuardError, enforce_operator_min_volume, normalize_volume
from xapi_client import BUY, SELL

PREFIX = "TI-HARE7"


def _recent_pivot(series: Sequence[Optional[float]], before: int) -> Optional[float]:
    for i in range(min(before - 1, len(series) - 1), -1, -1):
        if series[i] is not None:
            return float(series[i])
    return None


def _recovery_stop_target(c: Candle, side: str, a: float, settings: Dict[str, Any]) -> Tuple[float, float, float]:
    hard = float(settings.get("hare_hard_stop_atr", 5.5))
    target = float(settings.get("hare_target_atr", 0.55))
    entry = c.close
    if side == "LONG":
        return entry, entry - hard * a, entry + target * a
    return entry, entry + hard * a, entry - target * a


def _fractal_seeds(candles: List[Candle], analysis: MTFAnalysis, settings: Dict[str, Any]) -> List[Signal]:
    left = max(2, int(settings.get("hare_fractal_left", 3)))
    right = max(2, int(settings.get("hare_fractal_right", 3)))
    atr_p = int(settings.get("atr_period", 14))
    av = atr(candles, atr_p)
    ph, pl = confirmed_pivots(candles, left, right)
    rs = rsi(candles, int(settings.get("hare_rsi_period", 14)))
    long_rsi = float(settings.get("hare_fractal_rsi_long", 42.0))
    short_rsi = float(settings.get("hare_fractal_rsi_short", 58.0))
    out: List[Signal] = []
    start = max(atr_p + 5, left + right + 5)
    for i in range(start, len(candles)):
        if av[i] is None or rs[i] is None:
            continue
        a = float(av[i] or 0)
        if a <= 0:
            continue
        c = candles[i]
        lp = _recent_pivot(pl, i - right + 1)
        hp = _recent_pivot(ph, i - right + 1)
        if lp is not None and c.low < lp and c.close > lp and float(rs[i]) <= long_rsi:
            entry, stop, target = _recovery_stop_target(c, "LONG", a, settings)
            score = 61
            factors = ["Fractal/swing low swept and reclaimed", f"RSI <= {long_rsi:g}"]
            if c.close > c.open:
                score += 7; factors.append("Bullish rejection candle")
            if analysis.consensus == "BULLISH":
                score += 8; factors.append("MTF direction supports LONG")
            elif analysis.consensus == "BEARISH":
                score -= 8; factors.append("Countertrend recovery seed")
            out.append(Signal("LONG", i, i, entry, stop, target, abs(target-entry)/abs(entry-stop),
                              max(0, min(100, score)), lp, c.low, None, None,
                              "HARE Fractal Reversal LONG", displacement_ratio=abs(c.close-c.open)/a,
                              quality_factors=tuple(factors)))
        if hp is not None and c.high > hp and c.close < hp and float(rs[i]) >= short_rsi:
            entry, stop, target = _recovery_stop_target(c, "SHORT", a, settings)
            score = 61
            factors = ["Fractal/swing high swept and rejected", f"RSI >= {short_rsi:g}"]
            if c.close < c.open:
                score += 7; factors.append("Bearish rejection candle")
            if analysis.consensus == "BEARISH":
                score += 8; factors.append("MTF direction supports SHORT")
            elif analysis.consensus == "BULLISH":
                score -= 8; factors.append("Countertrend recovery seed")
            out.append(Signal("SHORT", i, i, entry, stop, target, abs(entry-target)/abs(stop-entry),
                              max(0, min(100, score)), hp, c.high, None, None,
                              "HARE Fractal Reversal SHORT", displacement_ratio=abs(c.close-c.open)/a,
                              quality_factors=tuple(factors)))
    return out


def _bollinger_seeds(candles: List[Candle], analysis: MTFAnalysis, settings: Dict[str, Any]) -> List[Signal]:
    temp = dict(settings)
    temp.update({
        "grid_boll_period": int(settings.get("hare_boll_period", 20)),
        "grid_boll_std": float(settings.get("hare_boll_std", 2.0)),
        "grid_rsi_period": int(settings.get("hare_rsi_period", 14)),
        "grid_rsi_long": float(settings.get("hare_rsi_long", 30.0)),
        "grid_rsi_short": float(settings.get("hare_rsi_short", 70.0)),
        "grid_target_atr": float(settings.get("hare_target_atr", 0.55)),
        "grid_hard_stop_atr": float(settings.get("hare_hard_stop_atr", 5.5)),
        "grid_allow_countertrend": bool(settings.get("hare_allow_countertrend", False)),
    })
    seeds = detect_grid_seed_signals(candles, analysis.consensus, temp)
    for s in seeds:
        s.reason = "HARE Bollinger Mean Reversion: " + s.reason.replace("GRID seed ", "")
        s.quality_factors = tuple(list(s.quality_factors) + ["HARE Bollinger entry model"])
    return seeds


def _smc_seeds(candles: List[Candle], analysis: MTFAnalysis, settings: Dict[str, Any]) -> List[Signal]:
    sigs = detect_signals(
        candles, analysis.consensus,
        int(settings.get("swing_left", 3)), int(settings.get("swing_right", 3)), int(settings.get("atr_period", 14)),
        float(settings.get("hare_smc_displacement_atr", settings.get("displacement_atr", 1.15))),
        float(settings.get("stop_buffer_atr", 0.15)),
        int(settings.get("hare_smc_max_retrace_bars", settings.get("max_retrace_bars", 20))),
        float(settings.get("hare_smc_min_rr", 1.4)),
    )
    av = atr(candles, int(settings.get("atr_period", 14)))
    out: List[Signal] = []
    for s in sigs:
        if s.entry_idx >= len(candles) or av[s.entry_idx] is None:
            continue
        a = float(av[s.entry_idx] or 0)
        if a <= 0:
            continue
        c = candles[s.entry_idx]
        entry, stop, target = _recovery_stop_target(c, s.side, a, settings)
        factors = list(s.quality_factors) + ["Smart Money seed inside recovery engine"]
        out.append(Signal(s.side, s.signal_idx, s.entry_idx, entry, stop, target,
                          abs(target-entry)/max(1e-12, abs(entry-stop)), min(100, s.score+3),
                          s.liquidity_level, s.sweep_extreme, s.fvg, s.order_block,
                          "HARE Smart Money seed: " + s.reason,
                          displacement_ratio=s.displacement_ratio, quality_factors=tuple(factors)))
    return out


def _dedup(signals: List[Signal], bars: int = 4) -> List[Signal]:
    signals = sorted(signals, key=lambda s: (s.entry_idx, s.side, -s.score))
    out: List[Signal] = []
    for sig in signals:
        if out and out[-1].side == sig.side and sig.entry_idx - out[-1].entry_idx <= bars:
            if sig.score > out[-1].score:
                out[-1] = sig
        else:
            out.append(sig)
    return out


def resolve_entry_model(settings: Dict[str, Any], analysis: MTFAnalysis) -> str:
    model = str(settings.get("hare_entry_model", "AUTO")).upper()
    if model != "AUTO":
        return model
    if analysis.regime == "HIGH_VOL":
        return "HYBRID"
    if analysis.regime == "TREND":
        return "SMART_MONEY"
    return "BOLLINGER"


def detect_herman_recovery_signals(candles: List[Candle], analysis: MTFAnalysis,
                                   settings: Dict[str, Any]) -> List[Signal]:
    model = resolve_entry_model(settings, analysis)
    sources: Dict[str, List[Signal]] = {}
    if model in ("BOLLINGER", "HYBRID"):
        sources["BOLLINGER"] = _bollinger_seeds(candles, analysis, settings)
    if model in ("FRACTAL", "HYBRID"):
        sources["FRACTAL"] = _fractal_seeds(candles, analysis, settings)
    if model in ("SMART_MONEY", "HYBRID"):
        sources["SMART_MONEY"] = _smc_seeds(candles, analysis, settings)

    if model != "HYBRID":
        sigs = list(next(iter(sources.values()), []))
    else:
        all_rows = [(name, s) for name, rows in sources.items() for s in rows]
        sigs = []
        window = int(settings.get("hare_hybrid_window_bars", 4))
        need = max(1, int(settings.get("hare_hybrid_min_models", 2)))
        for name, s in all_rows:
            agreeing = {name}
            for oname, other in all_rows:
                if other.side == s.side and abs(other.entry_idx - s.entry_idx) <= window:
                    agreeing.add(oname)
            if len(agreeing) < need:
                continue
            boost = 8 * (len(agreeing) - 1)
            s.score = min(100, s.score + boost)
            s.quality_factors = tuple(list(s.quality_factors) + ["Hybrid confluence: " + "+".join(sorted(agreeing))])
            s.reason = "HARE Hybrid: " + s.reason
            sigs.append(s)

    # Direction / regime / profile gating.
    out: List[Signal] = []
    allow_counter = bool(settings.get("hare_allow_countertrend", False))
    allow_long = bool(settings.get("hare_allow_long", True))
    allow_short = bool(settings.get("hare_allow_short", True))
    for s in _dedup(sigs):
        if s.side == "LONG" and not allow_long:
            continue
        if s.side == "SHORT" and not allow_short:
            continue
        expected = "BULLISH" if s.side == "LONG" else "BEARISH"
        factors = list(s.quality_factors)
        if analysis.consensus not in (expected, "RANGE") and not allow_counter:
            continue
        if analysis.regime == "RANGE":
            s.score = min(100, s.score + 6); factors.append("Range regime favours recovery")
        elif analysis.regime == "HIGH_VOL":
            s.score = max(0, s.score - 10); factors.append("High volatility penalty")
        elif analysis.regime == "TREND" and analysis.consensus == expected:
            s.score = min(100, s.score + 5); factors.append("Trend aligned with recovery direction")
        elif analysis.regime == "TREND":
            s.score = max(0, s.score - 8); factors.append("Trend counter-recovery penalty")
        s.quality_factors = tuple(factors)
        s.timeframe = analysis.execution_tf
        s.context_text = analysis.context_text
        s.regime = analysis.regime
        s.mtf_alignment = analysis.alignment
        out.append(s)
    return _dedup(out)


def recovery_as_grid_settings(settings: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(settings)
    volume_mode = str(settings.get("hare_volume_mode", "PROGRESSIVE")).upper()
    multiplier = 1.0 if volume_mode == "LINEAR" else float(settings.get("hare_multiplier", 1.30))
    out.update({
        "grid_profile": str(settings.get("hare_profile", "LUIZA NEUTRAL")),
        "grid_spacing_mode": str(settings.get("hare_spacing_mode", "ATR")).upper(),
        "grid_fib_lookback": int(settings.get("hare_fib_lookback", 96)),
        "grid_fib_ratios": settings.get("hare_fib_ratios", "0.236,0.382,0.618,0.786"),
        "grid_min_quality": int(settings.get("hare_min_quality", 75)),
        "grid_base_lot": float(settings.get("hare_base_lot", 0.01)),
        "grid_multiplier": multiplier,
        "grid_multiplier_hard_cap": float(settings.get("hare_multiplier_hard_cap", 1.70)),
        "grid_max_levels": int(settings.get("hare_max_levels", 4)),
        "grid_max_total_positions": int(settings.get("hare_max_total_positions", 12)),
        "grid_spacing_atr": float(settings.get("hare_spacing_atr", 1.0)),
        "grid_step_points": float(settings.get("hare_step_points", 100.0)),
        "grid_target_atr": float(settings.get("hare_target_atr", 0.55)),
        "grid_hard_stop_atr": float(settings.get("hare_hard_stop_atr", 5.5)),
        "grid_max_lot": float(settings.get("hare_max_lot", 0.20)),
        "grid_max_basket_loss_pct": float(settings.get("hare_max_basket_loss_pct", 2.0)),
        "grid_max_margin_use_pct": float(settings.get("hare_max_margin_use_pct", 15.0)),
        "grid_max_spread_pct": float(settings.get("hare_max_spread_pct", 0.18)),
        "grid_pause_news": bool(settings.get("hare_pause_news", True)),
        "grid_risk_from_deposit": bool(settings.get("hare_risk_from_deposit", True)),
    })
    return out


class HermanAdaptiveRecoveryController(GridMartingaleController):
    def __init__(self, client, journal=None, *, strategy_key="HERMAN_RECOVERY",
                 comment_prefix=PREFIX, display_prefix="HARE"):
        super().__init__(client, journal)
        self._rollback_state: Dict[Tuple[str, str, int], float] = {}
        self.strategy_key = str(strategy_key).upper()
        self.comment_prefix = str(comment_prefix)
        self.display_prefix = str(display_prefix)

    def _owned(self, trade: Dict[str, Any]) -> bool:
        return str(trade.get("customComment") or "").upper().startswith(self.comment_prefix.upper())

    def _risk_strategy(self) -> str:
        return self.strategy_key

    def _target_atr(self, levels: int, settings: Dict[str, Any]) -> float:
        base = float(settings.get("hare_target_atr", settings.get("grid_target_atr", 0.55)))
        decay = max(0.0, float(settings.get("hare_target_decay_per_level", 0.08)))
        floor = max(0.05, float(settings.get("hare_min_target_atr", 0.20)))
        return max(floor, base * (1.0 - decay * max(0, levels - 1)))

    def _basket_prices(self, rows, side, atr_value, settings, seed_price):
        avg = self.weighted_entry(rows) if rows else seed_price
        target_atr = self._target_atr(len(rows) if rows else 1, settings)
        hard_atr = float(settings.get("grid_hard_stop_atr", 5.5))
        first = float(rows[0].get("open_price", seed_price) if rows else seed_price)
        if side == "LONG":
            return avg + target_atr * atr_value, first - hard_atr * atr_value
        return avg - target_atr * atr_value, first + hard_atr * atr_value

    def _next_level_ready(self, rows, candles, side, price, atr_value, settings):
        ready, text = super()._next_level_ready(rows, candles, side, price, atr_value, settings)
        if not bool(settings.get("hare_rollback_enabled", True)):
            return ready, text
        symbol = str(rows[0].get("symbol", "")) if rows else ""
        level = len(rows)
        key = (symbol.upper(), side, level)
        if ready:
            extreme = self._rollback_state.get(key, price)
            extreme = min(extreme, price) if side == "LONG" else max(extreme, price)
            self._rollback_state[key] = extreme
        elif key not in self._rollback_state:
            return False, text
        extreme = self._rollback_state.get(key, price)
        rollback = max(0.0, float(settings.get("hare_rollback_atr", 0.15))) * atr_value
        bounced = price >= extreme + rollback if side == "LONG" else price <= extreme - rollback
        candle_ok = True
        if bool(settings.get("hare_rollback_candle", True)) and candles:
            c = candles[-1]
            candle_ok = c.close > c.open if side == "LONG" else c.close < c.open
        if bounced and candle_ok:
            self._rollback_state.pop(key, None)
            return True, f"{text}; rollback confirmed {rollback/atr_value if atr_value else 0:.2f} ATR"
        return False, f"{text}; waiting rollback from adverse extreme"

    def _risk_sized_base_lot(self, symbol, info, side, seed_price, hard_stop, candles, settings):
        ml = self.client.get_margin_level()
        equity = float(ml.get("equity", 0) or 0)
        budget = strategy_risk_budget(settings, self._risk_strategy(), equity)
        max_loss = float(budget.strategy_risk_amount)
        if max_loss <= 0:
            raise TradingGuardError("HARE deposit risk budget <= 0")
        levels = max(1, int(settings.get("grid_max_levels", 4)))
        mult = float(settings.get("grid_multiplier", 1.30))
        cmd = BUY if side == "LONG" else SELL
        vals = atr(candles, int(settings.get("atr_period", 14)))
        a = next((float(x) for x in reversed(vals) if x is not None and x > 0), 0.0)
        if a <= 0:
            raise TradingGuardError("Not enough ATR for HARE risk sizing")
        mode = str(settings.get("grid_spacing_mode", "ATR")).upper()
        ratios = parse_fib_ratios(settings.get("grid_fib_ratios", "0.236,0.382,0.618,0.786"))
        lookback = int(settings.get("grid_fib_lookback", 96))
        recent = candles[-max(10, lookback):]
        fib_range = max(c.high for c in recent) - min(c.low for c in recent) if recent else 0.0
        total_loss_per_base = 0.0
        for level in range(levels):
            vm = mult ** level
            if mode == "FIBONACCI" and level > 0 and level - 1 < len(ratios) and fib_range > 0:
                entry = seed_price - ratios[level-1]*fib_range if side == "LONG" else seed_price + ratios[level-1]*fib_range
            else:
                entry = seed_price - level*float(settings.get("grid_spacing_atr", 1.0))*a if side == "LONG" else seed_price + level*float(settings.get("grid_spacing_atr", 1.0))*a
            total_loss_per_base += abs(self.client.get_profit_calculation(symbol, cmd, vm, entry, hard_stop))
        if total_loss_per_base <= 0:
            raise TradingGuardError("Unable to calculate HARE projected basket risk")
        raw = min(max_loss / total_loss_per_base, float(settings.get("grid_max_lot", 0.20)))
        volume = normalize_volume(raw, float(info.get("lotMin", 0.01) or 0.01),
                                  float(info.get("lotMax", raw) or raw),
                                  float(info.get("lotStep", info.get("lotMin", 0.01)) or 0.01))
        return enforce_operator_min_volume(volume, settings)

    def _execute_open(self, symbol, side, volume, price, sl, tp, level, settings, mode):
        cmd = BUY if side == "LONG" else SELL
        profile = str(settings.get("hare_profile", settings.get("grid_profile", "LUIZA")))[:18]
        order = self.client.trade_transaction(symbol=symbol, cmd=cmd, volume=volume, price=price, sl=sl, tp=tp,
                                              custom_comment=f"{self.comment_prefix} {profile} {side} L{level}"[:64])
        status = self.client.wait_trade_status(order, float(settings.get("trade_status_timeout_sec", 8)))
        code = int(status.get("requestStatus", 1) or 1)
        accepted = code == 3
        status_name = {0:"ERROR",1:"PENDING",3:"ACCEPTED",4:"REJECTED"}.get(code, str(code))
        plan = TradePlan(symbol, side, volume, price, sl, tp, 0.0, 0.0, 0, None,
                         f"{self._risk_strategy()}|{symbol}|{side}|L{level}", mode)
        result = TradeResult(accepted, order, status_name, str(status.get("message") or ""), plan)
        self.journal.append({
            "utc": datetime.now(timezone.utc).isoformat(), "accepted": accepted, "status": status_name,
            "message": result.message, "order": order, "mode": mode, "strategy": self._risk_strategy(),
            "symbol": symbol, "side": side, "volume": volume, "price": price, "sl": sl, "tp": tp,
            "signal_key": plan.signal_key, "grid_level": level, "hare_profile": settings.get("hare_profile"),
            "hare_entry_model": settings.get("hare_entry_model"), "hare_spacing_mode": settings.get("hare_spacing_mode"),
            "portfolio_risk_multiplier": float(settings.get("portfolio_intelligence_multiplier", 1.0) or 0.0),
            "portfolio_reason": str(settings.get("portfolio_intelligence_reason", "")),
        })
        return result

    def close_basket(self, rows, settings, reason):
        results: List[TradeResult] = []
        for t in rows:
            try:
                symbol = str(t.get("symbol")); cmd = int(t.get("cmd")); volume = float(t.get("volume", 0) or 0)
                pos = int(t.get("position") or t.get("order") or 0)
                info = self.client.get_symbol(symbol)
                price = float(info.get("bid" if cmd == BUY else "ask", 0) or 0)
                order = self.client.close_position(pos, symbol, cmd, volume, price,
                                                   custom_comment=f"{self.comment_prefix} CLOSE {reason}"[:64])
                status = self.client.wait_trade_status(order, float(settings.get("trade_status_timeout_sec", 8)))
                code = int(status.get("requestStatus", 1) or 1)
                accepted = code == 3
                plan = TradePlan(symbol, "LONG" if cmd == BUY else "SHORT", volume, price, 0, 0, 0, 0, 0, None,
                                 f"{self._risk_strategy()}CLOSE|{pos}", "")
                result = TradeResult(accepted, order, {0:"ERROR",1:"PENDING",3:"ACCEPTED",4:"REJECTED"}.get(code,str(code)),
                                     str(status.get("message") or ""), plan)
                results.append(result)
                self.journal.append({
                    "utc": datetime.now(timezone.utc).isoformat(), "accepted": accepted, "status": result.status,
                    "message": result.message, "order": order, "mode": "", "strategy": self._risk_strategy(),
                    "event": "CLOSE", "close_reason": reason, "position": pos, "symbol": symbol,
                    "side": "LONG" if cmd == BUY else "SHORT", "volume": volume, "price": price,
                    "signal_key": f"{self._risk_strategy()}|{symbol}|CLOSE|{pos}",
                })
            except Exception as exc:
                results.append(TradeResult(False, None, "ERROR", str(exc), None))
        return results

    def process(self, symbol: str, candles: List[Candle], seed: Optional[Signal], settings: Dict[str, Any],
                mode: str, *, real_armed: bool, news_blocked: bool) -> List[GridAction]:
        mapped = recovery_as_grid_settings(settings)
        # Keep HARE fields available to overridden methods.
        mapped.update({k: v for k, v in settings.items() if str(k).startswith("hare_")})
        actions = super().process(symbol, candles, seed, mapped, mode, real_armed=real_armed, news_blocked=news_blocked)
        for a in actions:
            a.message = a.message.replace("Grid ", f"{self.display_prefix} ").replace("Grid", self.display_prefix)
        return actions
