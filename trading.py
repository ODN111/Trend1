from __future__ import annotations

import json
import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from models import Signal, TradePlan, TradeResult
from xapi_client import BUY, SELL, XApiClient
from risk_manager import strategy_risk_budget

APP_DIR = Path(os.getenv("APPDATA", Path.home())) / "TechnoInvestSMC"
# Kept as the legacy filename so upgrades preserve duplicate-signal protection.
TRADE_LOG = APP_DIR / "trade_log_v5.jsonl"


class TradingGuardError(RuntimeError):
    pass


def _floor_to_step(value: float, step: float) -> float:
    if step <= 0:
        return value
    # epsilon prevents 0.299999999 being floored one step too low.
    return math.floor((value + step * 1e-9) / step) * step


def _decimals_from_step(step: float) -> int:
    s = f"{step:.10f}".rstrip("0")
    return len(s.split(".")[1]) if "." in s else 0


def normalize_volume(raw: float, lot_min: float, lot_max: float, lot_step: float) -> float:
    if raw <= 0:
        raise TradingGuardError("Расчетный объем <= 0")
    if raw < lot_min - 1e-12:
        raise TradingGuardError(
            f"Расчетный объем {raw:.6f} меньше минимального лота {lot_min}. "
            "Сделка пропущена, чтобы не превышать заданный риск."
        )
    v = min(raw, lot_max if lot_max > 0 else raw)
    v = _floor_to_step(v, lot_step if lot_step > 0 else lot_min)
    if v < lot_min - 1e-12:
        raise TradingGuardError("После округления объем оказался меньше минимального лота")
    return round(v, _decimals_from_step(lot_step if lot_step > 0 else lot_min))


def enforce_operator_min_volume(volume: float, settings: Dict[str, Any]) -> float:
    """Block a volume below the operator floor without ever rounding risk upward."""
    try:
        minimum = float(settings.get("simple_min_lot", 0.01) or 0.01)
    except Exception:
        minimum = 0.01
    if minimum <= 0:
        raise TradingGuardError("Минимальный объём сделки должен быть больше 0")
    if float(volume) + 1e-12 < minimum:
        raise TradingGuardError(
            f"Расчётный объём {float(volume):.4f} ниже выбранного минимума {minimum:.4f} lot. "
            "Сделка пропущена: терминал не увеличивает лот выше риск-бюджета."
        )
    return float(volume)


def signal_key(symbol: str, timeframe: str, signal: Signal, candle_time_ms: int, strategy: str = "SMART_MONEY") -> str:
    """Stable idempotency key for one directional/recovery seed idea.

    Entry price is deliberately excluded: a forming candle can move the calculated
    entry by a few points between scans, but that must not create a second order
    for the same strategy/symbol/TF/direction/signal candle.
    """
    return f"{str(strategy).upper()}|{symbol}|{timeframe}|{signal.side}|{int(candle_time_ms)}"


class TradeJournal:
    def __init__(self, path: Path = TRADE_LOG, analytics: Any = None):
        self.path = path
        self.analytics = analytics
        self._lock = threading.RLock()

    def append(self, record: Dict[str, Any]):
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            if self.analytics is not None:
                try:
                    self.analytics.record_execution_record(record)
                except Exception:
                    # Telemetry failure must never break trade execution / safety flow.
                    pass

    def records_today(self):
        today = datetime.now(timezone.utc).date().isoformat()
        if not self.path.exists():
            return []
        rows = []
        try:
            with self.path.open("r", encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                        if str(r.get("utc", "")).startswith(today):
                            rows.append(r)
                    except Exception:
                        continue
        except Exception:
            return []
        return rows

    def has_signal(self, key: str) -> bool:
        if not self.path.exists():
            return False
        try:
            with self.path.open("r", encoding="utf-8") as f:
                for line in f:
                    if key in line:
                        try:
                            recorded = str(json.loads(line).get("signal_key") or "")
                            # v10.4.4 keys omit the mutable entry price. Accept old
                            # v10.x records whose key is the stable key plus |entry.
                            if recorded == key or recorded.startswith(key + "|"):
                                return True
                        except Exception:
                            pass
        except Exception:
            return False
        return False


class TradingController:
    """Safety-first automatic execution for xAPI market orders.

    REAL mode is never armed by persisted settings. The GUI must supply real_armed=True
    for the current session after an explicit confirmation.
    """
    def __init__(self, client: XApiClient, journal: Optional[TradeJournal] = None):
        self.client = client
        self.journal = journal or TradeJournal()
        self._lock = threading.RLock()

    def _validate_signal_filters(self, signal: Signal, settings: Dict[str, Any]):
        if signal.score < int(settings.get("autotrade_min_quality", 85)):
            raise TradingGuardError("Качество сигнала ниже порога автоторговли")
        if signal.rr < float(settings.get("autotrade_min_rr", 2.0)):
            raise TradingGuardError("RR сигнала ниже порога автоторговли")
        if bool(settings.get("autotrade_require_history", True)):
            min_n = int(settings.get("autotrade_min_history_sample", 10))
            min_rate = float(settings.get("autotrade_min_history_rate", 55))
            if signal.historical_hit_rate is None or signal.historical_sample < min_n:
                raise TradingGuardError("Недостаточно исторических наблюдений для автоторговли")
            if signal.historical_hit_rate < min_rate:
                raise TradingGuardError("Историческая срабатываемость ниже порога автоторговли")

    def _quote_and_symbol(self, symbol: str, side: str, settings: Dict[str, Any]) -> Tuple[Dict[str, Any], float, int]:
        info = self.client.get_symbol(symbol)
        if not info:
            raise TradingGuardError("Не удалось получить спецификацию инструмента")
        ask = float(info.get("ask", 0) or 0)
        bid = float(info.get("bid", 0) or 0)
        if ask <= 0 or bid <= 0:
            raise TradingGuardError("Нет актуальной котировки Bid/Ask")
        mid = (ask + bid) / 2.0
        spread_pct = ((ask - bid) / mid * 100.0) if mid else 999.0
        if spread_pct > float(settings.get("max_spread_pct", 0.20)):
            raise TradingGuardError(f"Spread {spread_pct:.3f}% выше разрешенного")
        if side == "SHORT" and not bool(info.get("shortSelling", True)):
            raise TradingGuardError("Short selling запрещен для этого инструмента")
        price = ask if side == "LONG" else bid
        cmd = BUY if side == "LONG" else SELL
        return info, price, cmd

    @staticmethod
    def _round_price(value: float, precision: int) -> float:
        return round(float(value), max(0, int(precision)))

    def _validate_stops(self, info: Dict[str, Any], side: str, price: float, stop: float, target: float):
        if side == "LONG" and not (stop < price < target):
            raise TradingGuardError("Для LONG требуется SL < текущей цены < TP")
        if side == "SHORT" and not (target < price < stop):
            raise TradingGuardError("Для SHORT требуется TP < текущей цены < SL")
        stops_level = float(info.get("stopsLevel", 0) or 0)
        pip_precision = int(info.get("pipsPrecision", info.get("precision", 5)) or 5)
        min_distance = stops_level * (10 ** (-pip_precision))
        if min_distance > 0:
            if abs(price - stop) + 1e-12 < min_distance or abs(target - price) + 1e-12 < min_distance:
                raise TradingGuardError(
                    f"SL/TP ближе минимального stopsLevel ({stops_level} pips). "
                    "Параметры стратегии автоматически не расширяются."
                )

    def _volume(self, symbol: str, cmd: int, price: float, stop: float,
                info: Dict[str, Any], settings: Dict[str, Any], strategy: str) -> Tuple[float, float]:
        sizing = str(settings.get("position_sizing", "risk_pct"))
        ml = self.client.get_margin_level()
        equity = float(ml.get("equity", 0) or 0)
        if sizing == "fixed_lot":
            raw = float(settings.get("fixed_lot", 0.01))
            risk_amount = abs(self.client.get_profit_calculation(symbol, cmd, raw, price, stop))
        elif sizing == "deposit_auto" or bool(settings.get("auto_risk_from_deposit", False)):
            budget = strategy_risk_budget(settings, strategy, equity)
            desired = float(budget.strategy_risk_amount)
            loss_1_lot = abs(self.client.get_profit_calculation(symbol, cmd, 1.0, price, stop))
            if loss_1_lot <= 0:
                raise TradingGuardError("Не удалось рассчитать риск 1 лота через getProfitCalculation")
            raw = desired / loss_1_lot
            risk_amount = desired
        else:
            if equity <= 0:
                raise TradingGuardError("Не удалось определить equity аккаунта")
            risk_pct = float(settings.get("risk_per_trade_pct", 0.50))
            if risk_pct <= 0 or risk_pct > float(settings.get("max_risk_per_trade_pct", 2.0)):
                raise TradingGuardError("Риск на сделку выходит за установленный защитный лимит")
            desired = equity * risk_pct / 100.0
            loss_1_lot = abs(self.client.get_profit_calculation(symbol, cmd, 1.0, price, stop))
            if loss_1_lot <= 0:
                raise TradingGuardError("Не удалось рассчитать риск 1 лота через getProfitCalculation")
            raw = desired / loss_1_lot
            risk_amount = desired
        volume = normalize_volume(
            raw,
            float(info.get("lotMin", 0.01) or 0.01),
            float(info.get("lotMax", raw) or raw),
            float(info.get("lotStep", info.get("lotMin", 0.01)) or 0.01),
        )
        volume = enforce_operator_min_volume(volume, settings)
        actual_risk = abs(self.client.get_profit_calculation(symbol, cmd, volume, price, stop))
        return volume, actual_risk if actual_risk > 0 else risk_amount

    @staticmethod
    def _strategy_comment_prefix(strategy: str, timeframe: str = "") -> str:
        short = {"SMART_MONEY":"SMC", "OLD_MONEY":"OLD", "GRID_MARTINGALE":"GRID", "HERMAN_RECOVERY":"HARE", "LUIZA":"LUIZA"}.get(str(strategy).upper(), str(strategy).upper()[:6])
        tf = str(timeframe or "").upper()
        return f"TI-V9 {short}" + (f" {tf}" if tf else "")

    def build_plan(self, symbol: str, timeframe: str, signal: Signal, candle_time_ms: int,
                   mode: str, settings: Dict[str, Any], *, real_armed: bool,
                   news_blocked: bool = False, strategy: str = "SMART_MONEY") -> TradePlan:
        mode = str(mode).lower()
        if not bool(settings.get("autotrade_enabled", False)):
            raise TradingGuardError("Автоторговля выключена")
        if news_blocked and bool(settings.get("autotrade_block_news", True)):
            raise TradingGuardError("Сделка заблокирована high-impact новостью")
        if mode == "real" and not real_armed:
            raise TradingGuardError("REAL автоторговля не подтверждена для текущей сессии")
        if mode not in ("demo", "real"):
            raise TradingGuardError("Неизвестный режим аккаунта")

        self._validate_signal_filters(signal, settings)
        key = signal_key(symbol, timeframe, signal, candle_time_ms, strategy)
        if self.journal.has_signal(key):
            raise TradingGuardError("Этот сигнал уже был обработан автоторговлей")

        todays = [r for r in self.journal.records_today() if r.get("accepted")]
        if len(todays) >= int(settings.get("max_daily_trades", 5)):
            raise TradingGuardError("Достигнут дневной лимит сделок приложения")

        open_trades = self.client.get_trades(True)
        if len(open_trades) >= int(settings.get("max_open_trades", 3)):
            raise TradingGuardError("Достигнут лимит одновременно открытых сделок")
        max_per_symbol = int(settings.get("max_open_per_symbol", 2))
        same = [t for t in open_trades if str(t.get("symbol", "")).upper() == symbol.upper() and not t.get("closed", False)]
        if len(same) >= max_per_symbol:
            raise TradingGuardError("На инструменте уже есть максимально разрешенное число позиций по всем стратегиям")
        max_same_strategy = int(settings.get("max_open_per_symbol_per_strategy", 1))
        short = {"SMART_MONEY":"SMC", "OLD_MONEY":"OLD", "GRID_MARTINGALE":"GRID", "HERMAN_RECOVERY":"HARE", "LUIZA":"LUIZA"}.get(str(strategy).upper(), str(strategy).upper()[:6])
        def owns_strategy_comment(value: Any) -> bool:
            c = str(value or "").upper()
            # Directional prefixes are versioned.  Accept older V5-V7 comments so an
            # upgrade cannot accidentally open a duplicate position beside a legacy one.
            return c.startswith("TI-V") and f" {short}" in c[:20]
        same_strategy_rows = [t for t in same if owns_strategy_comment(t.get("customComment"))]
        same_strategy = len(same_strategy_rows)
        if same_strategy >= max_same_strategy:
            raise TradingGuardError("На инструменте уже достигнут лимит позиций этой стратегии по всем TF")
        max_same_tf = int(settings.get("max_open_per_symbol_per_strategy_tf", 1))
        tf_token = str(timeframe or "").upper()
        same_tf = sum(1 for t in same_strategy_rows if f" {tf_token} " in (" " + str(t.get("customComment") or "").upper() + " "))
        if same_tf >= max_same_tf:
            raise TradingGuardError(f"На {symbol} уже есть позиция {strategy} для TF {tf_token}")

        info, price, cmd = self._quote_and_symbol(symbol, signal.side, settings)
        precision = int(info.get("precision", 5) or 5)
        stop = self._round_price(signal.stop, precision)
        target = self._round_price(signal.target, precision)
        price = self._round_price(price, precision)
        self._validate_stops(info, signal.side, price, stop, target)

        risk = abs(price - stop)
        reward = (target - price) if signal.side == "LONG" else (price - target)
        live_rr = reward / risk if risk > 0 else 0
        if live_rr < float(settings.get("autotrade_min_rr", 2.0)):
            raise TradingGuardError(f"После учета текущей котировки live RR={live_rr:.2f} ниже порога")

        volume, risk_amount = self._volume(symbol, cmd, price, stop, info, settings, strategy)
        margin = float(self.client.get_margin_trade(symbol, volume))
        ml = self.client.get_margin_level()
        free_margin = float(ml.get("margin_free", 0) or 0)
        max_fraction = float(settings.get("max_margin_use_pct", 25.0)) / 100.0
        if free_margin > 0 and margin > free_margin * max_fraction:
            raise TradingGuardError("Ожидаемая маржа по сделке превышает защитный лимит свободной маржи")

        return TradePlan(
            symbol=symbol,
            side=signal.side,
            volume=volume,
            price=price,
            stop=stop,
            target=target,
            risk_amount=risk_amount,
            estimated_margin=margin,
            quality=signal.score,
            historical_hit_rate=signal.historical_hit_rate,
            signal_key=key,
            mode=mode,
        )

    def execute(self, plan: TradePlan, settings: Dict[str, Any]) -> TradeResult:
        with self._lock:
            cmd = BUY if plan.side == "LONG" else SELL
            parts = plan.signal_key.split("|")
            strategy = parts[0] if parts else ""
            timeframe = parts[2] if len(parts) > 2 else ""
            comment = f"{self._strategy_comment_prefix(strategy, timeframe)} {plan.side} Q{plan.quality}"
            utc = datetime.now(timezone.utc).isoformat()
            try:
                order = self.client.trade_transaction(
                    symbol=plan.symbol,
                    cmd=cmd,
                    volume=plan.volume,
                    price=plan.price,
                    sl=plan.stop,
                    tp=plan.target,
                    custom_comment=comment,
                )
                status = self.client.wait_trade_status(order, float(settings.get("trade_status_timeout_sec", 8)))
                code = int(status.get("requestStatus", 1) or 1)
                accepted = code == 3
                status_name = {0: "ERROR", 1: "PENDING", 3: "ACCEPTED", 4: "REJECTED"}.get(code, str(code))
                msg = str(status.get("message") or "")
                result = TradeResult(accepted=accepted, order=order, status=status_name, message=msg, plan=plan)
            except Exception as exc:
                result = TradeResult(accepted=False, order=None, status="ERROR", message=str(exc), plan=plan)

            self.journal.append({
                "utc": utc,
                "accepted": result.accepted,
                "status": result.status,
                "message": result.message,
                "order": result.order,
                "mode": plan.mode,
                "symbol": plan.symbol,
                "side": plan.side,
                "volume": plan.volume,
                "price": plan.price,
                "sl": plan.stop,
                "tp": plan.target,
                "risk_amount": plan.risk_amount,
                "estimated_margin": plan.estimated_margin,
                "quality": plan.quality,
                "historical_hit_rate": plan.historical_hit_rate,
                "signal_key": plan.signal_key,
                "strategy": plan.signal_key.split("|", 1)[0] if "|" in plan.signal_key else "",
                "portfolio_risk_multiplier": float(settings.get("portfolio_intelligence_multiplier", 1.0) or 0.0),
                "portfolio_reason": str(settings.get("portfolio_intelligence_reason", "")),
            })
            return result
