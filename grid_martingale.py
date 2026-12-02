from __future__ import annotations

"""Bounded ATR/Fibonacci grid-martingale execution manager for v5.

Key design constraints:
- no unlimited doubling;
- profile-controlled maximum levels, lot and basket loss;
- optional ATR grid or Fibonacci adverse-entry ladder;
- optional deposit-based base-lot calculation using the projected whole-basket loss;
- broker-side hard SL/TP and server status verification;
- positions owned by this controller are isolated by a dedicated customComment prefix.
"""

import math
import threading
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from models import Candle, Signal, TradeResult, TradePlan
from risk_manager import strategy_risk_budget
from smc_engine import atr
from trading import TradingGuardError, TradeJournal, enforce_operator_min_volume, normalize_volume
from xapi_client import BUY, SELL, XApiClient

PREFIX = "TI-GRID5"


@dataclass
class GridAction:
    kind: str
    symbol: str
    side: str
    message: str
    result: Optional[TradeResult] = None
    level: int = -1
    basket_target: float = 0.0
    basket_stop: float = 0.0


def parse_fib_ratios(value: Any) -> List[float]:
    if isinstance(value, (list, tuple)):
        raw = value
    else:
        raw = str(value or "").replace(";", ",").split(",")
    out: List[float] = []
    for x in raw:
        try:
            v = float(str(x).strip())
        except Exception:
            continue
        if 0 < v <= 2.618 and v not in out:
            out.append(v)
    out.sort()
    return out


class GridMartingaleController:
    def __init__(self, client: XApiClient, journal: Optional[TradeJournal] = None):
        self.client = client
        self.journal = journal or TradeJournal()
        self._lock = threading.RLock()

    @staticmethod
    def _owned(trade: Dict[str, Any]) -> bool:
        return str(trade.get("customComment") or "").upper().startswith(PREFIX)

    def _risk_strategy(self) -> str:
        """Strategy key used by portfolio risk allocation. Subclasses override it."""
        return "GRID_MARTINGALE"

    def positions(self, symbol: str) -> List[Dict[str, Any]]:
        su = symbol.upper()
        rows = []
        for t in self.client.get_trades(True):
            if str(t.get("symbol", "")).upper() == su and not bool(t.get("closed", False)) and self._owned(t):
                if int(t.get("cmd", -1)) in (BUY, SELL):
                    rows.append(t)
        rows.sort(key=lambda t: int(t.get("open_time", 0) or 0))
        return rows

    @staticmethod
    def _side(rows: List[Dict[str, Any]]) -> str:
        if not rows:
            return ""
        cmds = {int(t.get("cmd", -1)) for t in rows}
        if len(cmds) != 1:
            raise TradingGuardError("Grid basket contains mixed BUY/SELL directions")
        return "LONG" if next(iter(cmds)) == BUY else "SHORT"

    @staticmethod
    def weighted_entry(rows: List[Dict[str, Any]]) -> float:
        vol = sum(float(t.get("volume", 0) or 0) for t in rows)
        if vol <= 0:
            return 0.0
        return sum(float(t.get("open_price", 0) or 0) * float(t.get("volume", 0) or 0) for t in rows) / vol

    @staticmethod
    def basket_profit(rows: List[Dict[str, Any]]) -> float:
        return sum(float(t.get("profit", 0) or 0) + float(t.get("storage", 0) or 0) - abs(float(t.get("commission", 0) or 0)) for t in rows)

    def _quote(self, symbol: str, side: str, settings: Dict[str, Any]):
        info = self.client.get_symbol(symbol)
        ask = float(info.get("ask", 0) or 0); bid = float(info.get("bid", 0) or 0)
        if ask <= 0 or bid <= 0:
            raise TradingGuardError("No current Bid/Ask for grid")
        mid = (ask + bid) / 2.0
        spread_pct = ((ask - bid) / mid * 100.0) if mid else 999.0
        if spread_pct > float(settings.get("grid_max_spread_pct", settings.get("max_spread_pct", 0.2))):
            raise TradingGuardError(f"Grid spread {spread_pct:.3f}% above limit")
        if side == "SHORT" and not bool(info.get("shortSelling", True)):
            raise TradingGuardError("Short selling is disabled for this instrument")
        return info, (ask if side == "LONG" else bid)

    @staticmethod
    def _last_atr(candles: List[Candle], period: int) -> float:
        vals = atr(candles, period)
        for x in reversed(vals):
            if x is not None and x > 0:
                return float(x)
        raise TradingGuardError("Not enough candles for grid ATR")

    @staticmethod
    def _round_price(info: Dict[str, Any], x: float) -> float:
        return round(float(x), int(info.get("precision", 5) or 5))

    @staticmethod
    def _validate_stops(info: Dict[str, Any], side: str, price: float, sl: float, tp: float):
        if side == "LONG" and not (sl < price < tp):
            raise TradingGuardError("Grid LONG requires hard SL < current price < basket TP")
        if side == "SHORT" and not (tp < price < sl):
            raise TradingGuardError("Grid SHORT requires basket TP < current price < hard SL")
        stops_level = float(info.get("stopsLevel", 0) or 0)
        pip_precision = int(info.get("pipsPrecision", info.get("precision", 5)) or 5)
        min_distance = stops_level * (10 ** (-pip_precision))
        if min_distance > 0:
            if abs(price - sl) + 1e-12 < min_distance or abs(tp - price) + 1e-12 < min_distance:
                raise TradingGuardError(f"Grid SL/TP violates broker stopsLevel={stops_level}")

    @staticmethod
    def _fib_range(candles: Sequence[Candle], lookback: int) -> float:
        if not candles:
            return 0.0
        rows = candles[-max(10, int(lookback)):]
        hi = max(c.high for c in rows)
        lo = min(c.low for c in rows)
        return max(0.0, hi - lo)

    def _fib_trigger_price(self, rows: List[Dict[str, Any]], candles: List[Candle], side: str,
                           next_level: int, settings: Dict[str, Any]) -> Optional[float]:
        ratios = parse_fib_ratios(settings.get("grid_fib_ratios", "0.236,0.382,0.618,0.786"))
        # L0 is initial trade, therefore next_level=1 uses ratios[0].
        idx = next_level - 1
        if idx < 0 or idx >= len(ratios):
            return None
        ref = self._fib_range(candles, int(settings.get("grid_fib_lookback", 96)))
        if ref <= 0:
            return None
        first = float(rows[0].get("open_price", 0) or 0)
        offset = ratios[idx] * ref
        return first - offset if side == "LONG" else first + offset

    def _next_level_ready(self, rows: List[Dict[str, Any]], candles: List[Candle], side: str,
                          price: float, atr_value: float, settings: Dict[str, Any]) -> Tuple[bool, str]:
        next_level = len(rows)
        mode = str(settings.get("grid_spacing_mode", "ATR")).upper()
        if mode == "FIBONACCI":
            trigger = self._fib_trigger_price(rows, candles, side, next_level, settings)
            if trigger is None:
                return False, "Fibonacci ladder has no further configured level"
            ready = price <= trigger if side == "LONG" else price >= trigger
            return ready, f"FIB L{next_level} trigger {trigger:.8g}"
        last_entry = float(rows[-1].get("open_price", 0) or 0)
        if mode == "POINTS":
            symbol = str(rows[0].get("symbol", "")) if rows else ""
            info = self.client.get_symbol(symbol)
            precision = int(info.get("pipsPrecision", info.get("precision", 5)) or 5)
            spacing = float(settings.get("grid_step_points", 100.0)) * (10 ** (-precision))
            adverse = (last_entry - price) if side == "LONG" else (price - last_entry)
            return adverse + 1e-12 >= spacing, f"POINTS adverse {adverse:.8g}/{spacing:.8g}"
        spacing = float(settings.get("grid_spacing_atr", 0.9)) * atr_value
        adverse = (last_entry - price) if side == "LONG" else (price - last_entry)
        return adverse + 1e-12 >= spacing, f"ATR adverse {adverse:.8g}/{spacing:.8g}"

    def _profile_base(self, rows: List[Dict[str, Any]], settings: Dict[str, Any]) -> float:
        if rows:
            first_vol = float(rows[0].get("volume", 0) or 0)
            if first_vol > 0:
                return first_vol
        return float(settings.get("grid_base_lot", 0.01))

    def _next_volume(self, info: Dict[str, Any], level: int, settings: Dict[str, Any], rows: Optional[List[Dict[str, Any]]] = None) -> float:
        base = self._profile_base(rows or [], settings)
        mult = float(settings.get("grid_multiplier", 1.5))
        if mult < 1.0 or mult > float(settings.get("grid_multiplier_hard_cap", 2.0)):
            raise TradingGuardError("Grid multiplier outside hard safety cap")
        raw = base * (mult ** level)
        # Portfolio Intelligence may reduce the size of a *new* recovery level.
        # It never increases the configured progression.
        try:
            pie_mult = max(0.0, min(1.0, float(settings.get("portfolio_intelligence_multiplier", 1.0) or 0.0)))
        except Exception:
            pie_mult = 1.0
        raw *= pie_mult
        raw = min(raw, float(settings.get("grid_max_lot", raw)))
        volume = normalize_volume(
            raw,
            float(info.get("lotMin", 0.01) or 0.01),
            float(info.get("lotMax", raw) or raw),
            float(info.get("lotStep", info.get("lotMin", 0.01)) or 0.01),
        )
        return enforce_operator_min_volume(volume, settings)

    def _risk_sized_base_lot(self, symbol: str, info: Dict[str, Any], side: str, seed_price: float,
                             hard_stop: float, candles: List[Candle], settings: Dict[str, Any]) -> float:
        """Calculate L0 volume from the user's reference deposit and whole-basket loss budget.

        The estimate assumes every configured level is filled and the basket then reaches
        the fixed hard stop. It is conservative with respect to the planned ladder, but
        it cannot include future gap/slippage beyond the stop.
        """
        ml = self.client.get_margin_level()
        equity = float(ml.get("equity", 0) or 0)
        budget = strategy_risk_budget(settings, self._risk_strategy(), equity)
        max_loss = float(budget.strategy_risk_amount)
        if max_loss <= 0:
            raise TradingGuardError("Grid deposit risk budget <= 0")

        levels = max(1, int(settings.get("grid_max_levels", 4)))
        mult = float(settings.get("grid_multiplier", 1.4))
        cmd = BUY if side == "LONG" else SELL
        a = self._last_atr(candles, int(settings.get("atr_period", 14)))
        mode = str(settings.get("grid_spacing_mode", "ATR")).upper()
        ratios = parse_fib_ratios(settings.get("grid_fib_ratios", "0.236,0.382,0.618,0.786"))
        fib_range = self._fib_range(candles, int(settings.get("grid_fib_lookback", 96)))

        # Calculate loss of a hypothetical base-lot=1 basket.
        total_loss_per_base = 0.0
        for level in range(levels):
            vol_multiplier = mult ** level
            if mode == "FIBONACCI" and level > 0 and level - 1 < len(ratios) and fib_range > 0:
                entry = seed_price - ratios[level - 1] * fib_range if side == "LONG" else seed_price + ratios[level - 1] * fib_range
            else:
                entry = seed_price - level * float(settings.get("grid_spacing_atr", 0.9)) * a if side == "LONG" else seed_price + level * float(settings.get("grid_spacing_atr", 0.9)) * a
            loss = abs(self.client.get_profit_calculation(symbol, cmd, vol_multiplier, entry, hard_stop))
            total_loss_per_base += loss
        if total_loss_per_base <= 0:
            raise TradingGuardError("Unable to calculate projected Grid basket risk")
        raw_base = max_loss / total_loss_per_base
        raw_base = min(raw_base, float(settings.get("grid_max_lot", raw_base)))
        volume = normalize_volume(
            raw_base,
            float(info.get("lotMin", 0.01) or 0.01),
            float(info.get("lotMax", raw_base) or raw_base),
            float(info.get("lotStep", info.get("lotMin", 0.01)) or 0.01),
        )
        return enforce_operator_min_volume(volume, settings)

    def _margin_guard(self, symbol: str, volume: float, settings: Dict[str, Any]):
        margin = float(self.client.get_margin_trade(symbol, volume))
        ml = self.client.get_margin_level()
        free = float(ml.get("margin_free", 0) or 0)
        limit = float(settings.get("grid_max_margin_use_pct", 20.0)) / 100.0
        if free > 0 and margin > free * limit:
            raise TradingGuardError("Grid next level exceeds free-margin guard")
        return margin

    def _target_atr(self, levels: int, settings: Dict[str, Any]) -> float:
        return float(settings.get("grid_target_atr", 0.55))

    def _basket_prices(self, rows: List[Dict[str, Any]], side: str, atr_value: float, settings: Dict[str, Any], seed_price: float):
        avg = self.weighted_entry(rows) if rows else seed_price
        target_atr = self._target_atr(len(rows) if rows else 1, settings)
        hard_atr = float(settings.get("grid_hard_stop_atr", 6.0))
        first = float(rows[0].get("open_price", seed_price) if rows else seed_price)
        if side == "LONG":
            return avg + target_atr * atr_value, first - hard_atr * atr_value
        return avg - target_atr * atr_value, first + hard_atr * atr_value

    def _global_guards(self, settings: Dict[str, Any]):
        today = [r for r in self.journal.records_today() if r.get("accepted")]
        if len(today) >= int(settings.get("max_daily_trades", 10)):
            raise TradingGuardError("Daily automatic trade/level limit reached")
        opened = [t for t in self.client.get_trades(True) if not bool(t.get("closed", False))]
        owned = [t for t in opened if self._owned(t)]
        if len(owned) >= int(settings.get("grid_max_total_positions", 10)):
            raise TradingGuardError("Grid total position limit reached")
        if len(opened) >= int(settings.get("max_open_trades", 6)):
            raise TradingGuardError("Global account open-trade limit reached")

    def _execute_open(self, symbol: str, side: str, volume: float, price: float, sl: float, tp: float,
                      level: int, settings: Dict[str, Any], mode: str) -> TradeResult:
        cmd = BUY if side == "LONG" else SELL
        profile = str(settings.get("grid_profile", "CUSTOM"))[:6]
        spacing = str(settings.get("grid_spacing_mode", "ATR"))[:3]
        order = self.client.trade_transaction(
            symbol=symbol, cmd=cmd, volume=volume, price=price, sl=sl, tp=tp,
            custom_comment=f"{PREFIX} {profile} {spacing} {side} L{level}",
        )
        status = self.client.wait_trade_status(order, float(settings.get("trade_status_timeout_sec", 8)))
        code = int(status.get("requestStatus", 1) or 1)
        accepted = code == 3
        status_name = {0: "ERROR", 1: "PENDING", 3: "ACCEPTED", 4: "REJECTED"}.get(code, str(code))
        plan = TradePlan(symbol, side, volume, price, sl, tp, 0.0, 0.0, 0, None,
                         f"GRID_MARTINGALE|{symbol}|{side}|L{level}", mode)
        result = TradeResult(accepted, order, status_name, str(status.get("message") or ""), plan)
        from datetime import datetime, timezone
        self.journal.append({
            "utc": datetime.now(timezone.utc).isoformat(), "accepted": accepted, "status": status_name,
            "message": result.message, "order": order, "mode": mode, "strategy": "GRID_MARTINGALE",
            "symbol": symbol, "side": side, "volume": volume, "price": price, "sl": sl, "tp": tp,
            "signal_key": plan.signal_key, "grid_level": level, "grid_profile": settings.get("grid_profile"),
            "grid_spacing_mode": settings.get("grid_spacing_mode"),
            "portfolio_risk_multiplier": float(settings.get("portfolio_intelligence_multiplier", 1.0) or 0.0),
            "portfolio_reason": str(settings.get("portfolio_intelligence_reason", "")),
        })
        return result

    def _sync_protection(self, rows: List[Dict[str, Any]], side: str, sl: float, tp: float, settings: Dict[str, Any]):
        failures = []
        for t in rows:
            try:
                pos = int(t.get("position") or t.get("order") or 0)
                if pos <= 0:
                    continue
                symbol = str(t.get("symbol")); cmd = int(t.get("cmd")); volume = float(t.get("volume", 0) or 0)
                price = float(t.get("open_price", 0) or 0)
                order = self.client.modify_position(pos, symbol, cmd, volume, price, sl, tp,
                                                    custom_comment=str(t.get("customComment") or "")[:64])
                status = self.client.wait_trade_status(order, float(settings.get("trade_status_timeout_sec", 8)))
                if int(status.get("requestStatus", 1) or 1) != 3:
                    failures.append(f"{pos}:{status.get('message') or status.get('requestStatus')}")
            except Exception as exc:
                failures.append(str(exc))
        return failures

    def close_basket(self, rows: List[Dict[str, Any]], settings: Dict[str, Any], reason: str) -> List[TradeResult]:
        results: List[TradeResult] = []
        for t in rows:
            try:
                symbol = str(t.get("symbol")); cmd = int(t.get("cmd")); volume = float(t.get("volume", 0) or 0)
                pos = int(t.get("position") or t.get("order") or 0)
                info = self.client.get_symbol(symbol)
                price = float(info.get("bid" if cmd == BUY else "ask", 0) or 0)
                order = self.client.close_position(pos, symbol, cmd, volume, price,
                                                   custom_comment=f"{PREFIX} CLOSE {reason}"[:64])
                status = self.client.wait_trade_status(order, float(settings.get("trade_status_timeout_sec", 8)))
                code = int(status.get("requestStatus", 1) or 1)
                accepted = code == 3
                plan = TradePlan(symbol, "LONG" if cmd == BUY else "SHORT", volume, price, 0, 0, 0, 0, 0, None,
                                 f"GRIDCLOSE|{pos}", "")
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
        with self._lock:
            if mode == "real" and not real_armed:
                raise TradingGuardError("REAL grid martingale is not armed for this session")
            news_pause = bool(news_blocked and settings.get("grid_pause_news", True))
            rows = self.positions(symbol)
            a = self._last_atr(candles, int(settings.get("atr_period", 14)))
            actions: List[GridAction] = []

            if rows:
                ml = self.client.get_margin_level()
                equity = float(ml.get("equity", 0) or 0)
                # Use the lower of profile basket cap and deposit allocation budget when enabled.
                profile_max_loss = max(0.0, equity * float(settings.get("grid_max_basket_loss_pct", 3.0)) / 100.0)
                max_loss = profile_max_loss
                if bool(settings.get("grid_risk_from_deposit", True)):
                    try:
                        # Existing basket loss guards are anchored to the user's configured
                        # strategy budget, not to a later dynamic PIE multiplier. PIE may block/
                        # reduce NEW levels, but it does not silently move an existing kill-switch.
                        budget_settings = dict(settings)
                        budget_settings["portfolio_intelligence_multiplier"] = 1.0
                        dep_budget = strategy_risk_budget(budget_settings, self._risk_strategy(), equity).strategy_risk_amount
                        max_loss = min(x for x in (profile_max_loss, dep_budget) if x > 0) if profile_max_loss > 0 and dep_budget > 0 else max(profile_max_loss, dep_budget)
                    except Exception:
                        pass
                pnl = self.basket_profit(rows)
                if max_loss > 0 and pnl <= -max_loss:
                    results = self.close_basket(rows, settings, "LOSS_GUARD")
                    ok = sum(1 for r in results if r.accepted)
                    actions.append(GridAction("CLOSE_GUARD", symbol, self._side(rows),
                                              f"Basket loss guard fired: P/L {pnl:.2f}; closed {ok}/{len(results)}"))
                    return actions

            if not rows:
                if seed is None or seed.score < int(settings.get("grid_min_quality", 70)):
                    return actions
                if not bool(settings.get("portfolio_allow_new_risk", True)):
                    return [GridAction("BLOCK", symbol, seed.side, str(settings.get("portfolio_intelligence_reason", "Portfolio Intelligence blocked new basket")))]
                if news_pause:
                    return [GridAction("BLOCK", symbol, seed.side, "High-impact news: new grid basket blocked")]
                self._global_guards(settings)
                info, price = self._quote(symbol, seed.side, settings)
                target, stop = self._basket_prices([], seed.side, a, settings, price)
                target = self._round_price(info, target); stop = self._round_price(info, stop); price = self._round_price(info, price)
                self._validate_stops(info, seed.side, price, stop, target)
                if bool(settings.get("grid_risk_from_deposit", True)) and bool(settings.get("auto_risk_from_deposit", True)):
                    volume = self._risk_sized_base_lot(symbol, info, seed.side, price, stop, candles, settings)
                else:
                    volume = self._next_volume(info, 0, settings)
                self._margin_guard(symbol, volume, settings)
                result = self._execute_open(symbol, seed.side, volume, price, stop, target, 0, settings, mode)
                profile = settings.get("grid_profile", "CUSTOM")
                spacing = settings.get("grid_spacing_mode", "ATR")
                actions.append(GridAction("START", symbol, seed.side,
                                          f"Grid {profile}/{spacing} L0 {result.status}; lot={volume}; TP={target}; hard SL={stop}",
                                          result=result, level=0, basket_target=target, basket_stop=stop))
                return actions

            side = self._side(rows)
            levels = len(rows)
            info, price = self._quote(symbol, side, settings)
            target, stop = self._basket_prices(rows, side, a, settings, float(rows[0].get("open_price", price)))
            target = self._round_price(info, target); stop = self._round_price(info, stop); price = self._round_price(info, price)

            target_hit = price >= target if side == "LONG" else price <= target
            if target_hit:
                results = self.close_basket(rows, settings, "BASKET_TP")
                ok = sum(1 for r in results if r.accepted)
                actions.append(GridAction("CLOSE_TP", symbol, side, f"Basket TP reached; closed {ok}/{len(results)}",
                                          level=levels - 1, basket_target=target, basket_stop=stop))
                return actions

            if levels >= int(settings.get("grid_max_levels", 4)):
                actions.append(GridAction("HOLD", symbol, side, f"Grid at max levels {levels}; no further averaging",
                                          level=levels - 1, basket_target=target, basket_stop=stop))
                return actions

            ready, trigger_text = self._next_level_ready(rows, candles, side, price, a, settings)
            if not ready:
                return actions
            if news_pause:
                return [GridAction("BLOCK", symbol, side, f"High-impact news: next grid level blocked ({trigger_text})",
                                   level=levels - 1, basket_target=target, basket_stop=stop)]
            if not bool(settings.get("portfolio_allow_new_risk", True)):
                return [GridAction("BLOCK", symbol, side, str(settings.get("portfolio_intelligence_reason", "Portfolio Intelligence blocked new recovery level")),
                                   level=levels - 1, basket_target=target, basket_stop=stop)]

            self._global_guards(settings)
            volume = self._next_volume(info, levels, settings, rows)
            self._margin_guard(symbol, volume, settings)
            old_vol = sum(float(t.get("volume", 0) or 0) for t in rows)
            old_avg = self.weighted_entry(rows)
            new_avg = (old_avg * old_vol + price * volume) / max(1e-12, old_vol + volume)
            target_atr_next = self._target_atr(levels + 1, settings)
            if side == "LONG":
                new_target = new_avg + target_atr_next * a
            else:
                new_target = new_avg - target_atr_next * a
            new_target = self._round_price(info, new_target)
            self._validate_stops(info, side, price, stop, new_target)
            result = self._execute_open(symbol, side, volume, price, stop, new_target, levels, settings, mode)
            extra = ""
            if result.accepted:
                refreshed = self.positions(symbol)
                failures = self._sync_protection(refreshed, side, stop, new_target, settings)
                extra = f"; protection sync failures={len(failures)}" if failures else ""
            actions.append(GridAction("ADD", symbol, side,
                                      f"Grid L{levels} {result.status}; lot={volume}; {trigger_text}; new basket TP={new_target}{extra}",
                                      result=result, level=levels, basket_target=new_target, basket_stop=stop))
            return actions
