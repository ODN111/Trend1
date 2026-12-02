from __future__ import annotations

"""Account-wide Global Risk Kernel for MARK 2 PRO.

The kernel is deliberately broker-command free. It can only ALLOW, REDUCE or
BLOCK *new* risk. Existing strategy controllers remain responsible for closing
and protecting positions. Any calculation failure is handled by the caller as
a fail-closed decision for new entries.
"""

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Mapping, Optional, Sequence


ROBOT_PREFIXES = ("TI-V", "TI-GRID", "TI-HARE", "TI-LUIZA")
RECOVERY_STRATEGIES = {"GRID_MARTINGALE", "HERMAN_RECOVERY", "LUIZA"}
FX_CURRENCIES = {
    "USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "SEK", "NOK", "PLN", "CZK", "HUF",
}


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value if value is not None else default)
    except Exception:
        return float(default)


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value if value is not None else default)
    except Exception:
        return int(default)


def _is_robot_trade(row: Mapping[str, Any]) -> bool:
    return str(row.get("customComment") or "").upper().startswith(ROBOT_PREFIXES)


def _close_ms(row: Mapping[str, Any]) -> int:
    return _int(row.get("close_time") or row.get("closeTime"), 0)


def _net_profit(row: Mapping[str, Any]) -> float:
    return _float(row.get("profit")) + _float(row.get("commission")) + _float(row.get("storage"))


def _cmd_direction(value: Any) -> int:
    # xAPI BUY=0, SELL=1. Pending-order command values are ignored here.
    cmd = _int(value, -1)
    return 1 if cmd == 0 else -1 if cmd == 1 else 0



def _strategy_from_comment(comment: Any) -> str:
    c = str(comment or "").upper()
    if c.startswith("TI-LUIZA"):
        return "LUIZA"
    if c.startswith("TI-HARE"):
        return "HERMAN_RECOVERY"
    if c.startswith("TI-GRID"):
        return "GRID_MARTINGALE"
    if c.startswith("TI-V") and " SMC" in c:
        return "SMART_MONEY"
    if c.startswith("TI-V") and " OLD" in c:
        return "OLD_MONEY"
    return "EXTERNAL"


def _open_ms(row: Mapping[str, Any]) -> int:
    return _int(row.get("open_time") or row.get("openTime"), 0)


def _logical_outcomes(history: Sequence[Mapping[str, Any]]) -> list[Dict[str, Any]]:
    """Collapse broker rows into logical strategy outcomes.

    Directional strategies remain one broker trade = one episode. Recovery rows
    are merged into a basket when their lifetimes overlap for the same
    strategy/symbol/direction. This counts L0/L1/L2 as one trading idea.
    """
    robot: list[Dict[str, Any]] = []
    for raw in history:
        row = dict(raw)
        if not _is_robot_trade(row) or _close_ms(row) <= 0:
            continue
        row["_strategy"] = _strategy_from_comment(row.get("customComment"))
        row["_open_ms"] = _open_ms(row) or _close_ms(row)
        row["_close_ms"] = _close_ms(row)
        row["_pnl"] = _net_profit(row)
        row["_direction"] = _cmd_direction(row.get("cmd"))
        robot.append(row)

    out: list[Dict[str, Any]] = []
    recovery_groups: Dict[tuple[str, str, int], list[Dict[str, Any]]] = {}
    for row in robot:
        strategy = str(row.get("_strategy") or "EXTERNAL")
        if strategy not in RECOVERY_STRATEGIES:
            out.append({
                "strategy": strategy, "symbol": str(row.get("symbol") or ""),
                "pnl": _float(row.get("_pnl")), "close_ms": _int(row.get("_close_ms")),
                "legs": 1,
            })
            continue
        key = (strategy, str(row.get("symbol") or "").upper(), _int(row.get("_direction")))
        recovery_groups.setdefault(key, []).append(row)

    for (strategy, symbol, _direction), rows in recovery_groups.items():
        rows = sorted(rows, key=lambda r: (_int(r.get("_open_ms")), _int(r.get("_close_ms"))))
        basket: list[Dict[str, Any]] = []
        basket_close = 0
        for row in rows:
            opened = _int(row.get("_open_ms")); closed = _int(row.get("_close_ms"))
            if basket and opened > basket_close:
                out.append({
                    "strategy": strategy, "symbol": symbol,
                    "pnl": sum(_float(x.get("_pnl")) for x in basket),
                    "close_ms": max(_int(x.get("_close_ms")) for x in basket),
                    "legs": len(basket),
                })
                basket = []
                basket_close = 0
            basket.append(row)
            basket_close = max(basket_close, closed)
        if basket:
            out.append({
                "strategy": strategy, "symbol": symbol,
                "pnl": sum(_float(x.get("_pnl")) for x in basket),
                "close_ms": max(_int(x.get("_close_ms")) for x in basket),
                "legs": len(basket),
            })
    return sorted(out, key=lambda x: _int(x.get("close_ms")), reverse=True)


def _loss_streak(outcomes: Sequence[Mapping[str, Any]], strategy: str = "") -> tuple[int, int]:
    target = str(strategy or "").upper()
    ordered = [row for row in outcomes if not target or str(row.get("strategy") or "").upper() == target]
    ordered = sorted(ordered, key=lambda x: _int(x.get("close_ms")), reverse=True)
    count = 0
    last_loss_ms = 0
    for row in ordered:
        if _float(row.get("pnl")) < 0:
            count += 1
            last_loss_ms = max(last_loss_ms, _int(row.get("close_ms")))
        else:
            break
    return count, last_loss_ms

def _fx_pair(symbol: Any) -> tuple[str, str] | None:
    letters = re.sub(r"[^A-Z]", "", str(symbol or "").upper())
    for index in range(max(0, len(letters) - 5)):
        base, quote = letters[index:index + 3], letters[index + 3:index + 6]
        if base in FX_CURRENCIES and quote in FX_CURRENCIES:
            return base, quote
    return None


@dataclass(frozen=True)
class GlobalRiskDecision:
    decision: str
    allowed: bool
    risk_multiplier: float
    reason: str
    reasons: tuple[str, ...] = ()
    metrics: Dict[str, Any] = field(default_factory=dict)
    evaluated_utc: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "decision": self.decision,
            "allowed": self.allowed,
            "risk_multiplier": self.risk_multiplier,
            "reason": self.reason,
            "reasons": list(self.reasons),
            "metrics": dict(self.metrics),
            "evaluated_utc": self.evaluated_utc,
        }


class GlobalRiskKernel:
    def __init__(self):
        self._session_start_utc = datetime.now(timezone.utc)
        self._session_start_equity = 0.0
        self._last_decision = GlobalRiskDecision(
            "WAIT", False, 0.0, "Risk kernel has not evaluated an authenticated account",
            evaluated_utc=self._session_start_utc.isoformat(),
        )
        self._cache_mono = 0.0
        self._cache_freeze = False
        self._decision_cache: Dict[str, tuple[float, bool, GlobalRiskDecision]] = {}
        self._history_rows_cache: list[Mapping[str, Any]] = []
        self._history_rows_cache_mono = 0.0

    def reset_session(self, equity: float = 0.0) -> None:
        self._session_start_utc = datetime.now(timezone.utc)
        self._session_start_equity = max(0.0, _float(equity))
        self._cache_mono = 0.0
        self._decision_cache.clear()
        self._history_rows_cache = []
        self._history_rows_cache_mono = 0.0

    def invalidate(self) -> None:
        self._cache_mono = 0.0
        self._decision_cache.clear()
        self._history_rows_cache_mono = 0.0

    def snapshot(self) -> Dict[str, Any]:
        return self._last_decision.as_dict()

    @staticmethod
    def _history_metrics(history: Sequence[Mapping[str, Any]], now: datetime, capital: float, strategy: str = "") -> Dict[str, Any]:
        robot = [dict(row) for row in history if _is_robot_trade(row) and _close_ms(row) > 0]
        day_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
        week_start = day_start - timedelta(days=day_start.weekday())
        day_ms = int(day_start.timestamp() * 1000)
        week_ms = int(week_start.timestamp() * 1000)
        daily_pnl = sum(_net_profit(row) for row in robot if _close_ms(row) >= day_ms)
        weekly_pnl = sum(_net_profit(row) for row in robot if _close_ms(row) >= week_ms)
        outcomes = _logical_outcomes(robot)
        account_losses, account_last_loss = _loss_streak(outcomes)
        strategy_losses, strategy_last_loss = _loss_streak(outcomes, strategy) if strategy else (account_losses, account_last_loss)
        base = max(1e-9, capital)
        return {
            "daily_pnl": daily_pnl,
            "weekly_pnl": weekly_pnl,
            "daily_loss_pct": max(0.0, -daily_pnl / base * 100.0),
            "weekly_loss_pct": max(0.0, -weekly_pnl / base * 100.0),
            "consecutive_losses": strategy_losses,
            "last_loss_ms": strategy_last_loss,
            "strategy_consecutive_losses": strategy_losses,
            "strategy_last_loss_ms": strategy_last_loss,
            "account_consecutive_losses": account_losses,
            "account_last_loss_ms": account_last_loss,
            "loss_streak_strategy": str(strategy or "ACCOUNT").upper(),
            "history_trades": len(robot),
            "history_episodes": len(outcomes),
        }

    @staticmethod
    def _open_metrics(client: Any, open_trades: Sequence[Mapping[str, Any]], capital: float) -> Dict[str, Any]:
        risk_currency = 0.0
        missing_stop = 0
        total_volume = 0.0
        exposures: Dict[str, float] = {}
        for raw in open_trades:
            row = dict(raw)
            volume = max(0.0, _float(row.get("volume")))
            total_volume += volume
            symbol = str(row.get("symbol") or "")
            cmd = _int(row.get("cmd"), -1)
            direction = _cmd_direction(cmd)
            pair = _fx_pair(symbol)
            if pair and direction:
                base, quote = pair
                exposures[base] = exposures.get(base, 0.0) + direction * volume
                exposures[quote] = exposures.get(quote, 0.0) - direction * volume
            elif symbol and direction:
                key = re.sub(r"[^A-Z0-9]", "", symbol.upper()) or symbol.upper()
                exposures[key] = exposures.get(key, 0.0) + direction * volume
            entry = _float(row.get("open_price") or row.get("openPrice"))
            stop = _float(row.get("sl"))
            if volume <= 0 or not symbol or not direction:
                continue
            if entry <= 0 or stop <= 0:
                missing_stop += 1
                continue
            try:
                risk_currency += abs(_float(client.get_profit_calculation(symbol, cmd, volume, entry, stop)))
            except Exception:
                missing_stop += 1
        largest_name, largest_value = "", 0.0
        if exposures:
            largest_name, signed = max(exposures.items(), key=lambda item: abs(item[1]))
            largest_value = abs(signed)
        return {
            "open_trades": len(open_trades),
            "open_risk_currency": risk_currency,
            "open_risk_pct": risk_currency / max(1e-9, capital) * 100.0,
            "missing_stop_positions": missing_stop,
            "total_open_volume": total_volume,
            "currency_exposure": dict(sorted(exposures.items())),
            "largest_exposure_name": largest_name,
            "largest_exposure_lots": largest_value,
        }

    @staticmethod
    def _latest_anomalies(audit: Any) -> Dict[str, Any]:
        empty = {"reconciliation_run_id": "", "critical_anomalies": 0, "high_anomalies": 0, "anomaly_types": []}
        if audit is None:
            return empty
        latest = audit.latest_reconciliation() or {}
        run_id = str(latest.get("run_id") or "")
        if not run_id:
            return empty
        issues = [row for row in audit.reconciliation_issues(1000) if str(row.get("run_id") or "") == run_id]
        critical = [row for row in issues if str(row.get("severity") or "").upper() == "CRITICAL"]
        high = [row for row in issues if str(row.get("severity") or "").upper() == "HIGH"]
        return {
            "reconciliation_run_id": run_id,
            "critical_anomalies": len(critical),
            "high_anomalies": len(high),
            "anomaly_types": sorted({str(row.get("issue_type") or "") for row in issues if row.get("issue_type")}),
        }

    def evaluate(
        self, settings: Mapping[str, Any], client: Any, audit: Any = None, *,
        open_trades: Optional[Sequence[Mapping[str, Any]]] = None,
        margin: Optional[Mapping[str, Any]] = None,
        history: Optional[Sequence[Mapping[str, Any]]] = None,
        now: Optional[datetime] = None,
        force: bool = False,
        strategy: str = "",
    ) -> GlobalRiskDecision:
        enabled = bool(settings.get("global_risk_kernel_enabled", True))
        manual_freeze = bool(settings.get("global_risk_manual_freeze", False))
        cache_sec = max(0.0, _float(settings.get("global_risk_cache_sec"), 10.0))
        cache_key = str(strategy or "__ACCOUNT__").upper()
        cached = self._decision_cache.get(cache_key)
        if not force and cached and manual_freeze == cached[1] and time.monotonic() - cached[0] < cache_sec:
            self._last_decision = cached[2]
            return cached[2]
        evaluated = now or datetime.now(timezone.utc)
        if not enabled:
            decision = GlobalRiskDecision("ALLOW", True, 1.0, "Global Risk Kernel disabled", evaluated_utc=evaluated.isoformat())
            self._last_decision = decision
            self._cache_mono = time.monotonic()
            self._cache_freeze = manual_freeze
            self._decision_cache[cache_key] = (self._cache_mono, manual_freeze, decision)
            return decision
        if client is None:
            decision = GlobalRiskDecision("BLOCK", False, 0.0, "No authenticated broker client", ("No authenticated broker client",), evaluated_utc=evaluated.isoformat())
            self._last_decision = decision
            self._decision_cache[cache_key] = (time.monotonic(), manual_freeze, decision)
            return decision

        margin_row = dict(margin if margin is not None else (client.get_margin_level() or {}))
        equity = max(0.0, _float(margin_row.get("equity")))
        balance = max(0.0, _float(margin_row.get("balance")))
        capital = max(1e-9, balance or equity)
        if self._session_start_equity <= 0 and equity > 0:
            self._session_start_equity = equity
        margin_used = _float(margin_row.get("margin"))
        margin_free = _float(margin_row.get("margin_free"))
        if margin_used > 0 and equity > 0:
            margin_use_pct = margin_used / equity * 100.0
        elif margin_free >= 0 and equity > 0:
            margin_use_pct = max(0.0, min(100.0, (equity - margin_free) / equity * 100.0))
        else:
            margin_use_pct = 0.0
        account_drawdown_pct = max(0.0, (balance - equity) / max(1e-9, balance) * 100.0) if balance else 0.0
        session_loss_pct = max(0.0, (self._session_start_equity - equity) / max(1e-9, self._session_start_equity) * 100.0) if self._session_start_equity else 0.0

        opened = list(open_trades if open_trades is not None else (client.get_trades(True) or []))
        if history is None:
            if self._history_rows_cache and time.monotonic() - self._history_rows_cache_mono < cache_sec:
                history_rows = list(self._history_rows_cache)
            else:
                days = max(7, _int(settings.get("global_risk_history_days"), 14))
                start_ms = int((evaluated - timedelta(days=days)).timestamp() * 1000)
                history_rows = list(client.get_trades_history(start_ms, 0) or [])
                self._history_rows_cache = list(history_rows)
                self._history_rows_cache_mono = time.monotonic()
        else:
            history_rows = list(history)
        metrics: Dict[str, Any] = {
            "equity": equity,
            "balance": balance,
            "session_start_equity": self._session_start_equity,
            "session_start_utc": self._session_start_utc.isoformat(),
            "session_loss_pct": session_loss_pct,
            "account_drawdown_pct": account_drawdown_pct,
            "margin_use_pct": margin_use_pct,
        }
        metrics.update(self._history_metrics(history_rows, evaluated, capital, strategy=strategy))
        metrics.update(self._open_metrics(client, opened, capital))
        metrics.update(self._latest_anomalies(audit))

        blocks: list[str] = []
        reductions: list[str] = []
        multiplier = 1.0

        def limit_metric(label: str, metric_key: str, setting_key: str, *, reduce_at: float = 0.75) -> None:
            nonlocal multiplier
            limit = _float(settings.get(setting_key), 0.0)
            value = _float(metrics.get(metric_key), 0.0)
            if limit <= 0:
                return
            if value >= limit:
                blocks.append(f"{label} {value:.2f} >= {limit:.2f}")
            elif value >= limit * reduce_at:
                reductions.append(f"{label} {value:.2f} near {limit:.2f}")
                remaining = max(0.10, min(0.50, (limit - value) / max(1e-9, limit * (1.0 - reduce_at))))
                multiplier = min(multiplier, remaining)

        if manual_freeze:
            blocks.append("Manual FREEZE is active")
        limit_metric("Daily loss %", "daily_loss_pct", "global_risk_daily_loss_pct")
        limit_metric("Weekly loss %", "weekly_loss_pct", "global_risk_weekly_loss_pct")
        limit_metric("Session loss %", "session_loss_pct", "global_risk_session_loss_pct")
        limit_metric("Account drawdown %", "account_drawdown_pct", "global_risk_drawdown_stop_pct")
        limit_metric("Open risk %", "open_risk_pct", "global_risk_max_open_risk_pct")
        limit_metric("Total open volume", "total_open_volume", "global_risk_max_total_volume")
        limit_metric("Largest currency exposure", "largest_exposure_lots", "global_risk_max_currency_exposure_lots")

        margin_stop = _float(settings.get("global_risk_margin_stop_pct"), 55.0)
        margin_brake = min(margin_stop, _float(settings.get("global_risk_margin_brake_pct"), 35.0))
        if margin_stop > 0 and margin_use_pct >= margin_stop:
            blocks.append(f"Margin use {margin_use_pct:.2f}% >= {margin_stop:.2f}%")
        elif margin_brake > 0 and margin_use_pct >= margin_brake:
            reductions.append(f"Margin use {margin_use_pct:.2f}% >= brake {margin_brake:.2f}%")
            multiplier = min(multiplier, 0.50)

        if bool(settings.get("global_risk_block_missing_stop", True)) and _int(metrics.get("missing_stop_positions")) > 0:
            blocks.append(f"{_int(metrics['missing_stop_positions'])} open position(s) have no measurable stop")
        if bool(settings.get("global_risk_freeze_on_critical_anomaly", True)) and _int(metrics.get("critical_anomalies")) > 0:
            kinds = ", ".join(metrics.get("anomaly_types") or ()) or "critical reconciliation anomaly"
            blocks.append(f"Reconciliation: {kinds}")

        # Strategy cooldown is based on logical outcomes: one directional signal
        # or one complete Grid/HARE/Luiza basket, never on individual recovery legs.
        loss_limit = max(0, _int(settings.get("global_risk_consecutive_loss_limit"), 3))
        cooldown_min = max(0.0, _float(settings.get("global_risk_loss_cooldown_min"), 60.0))
        strategy_losses = _int(metrics.get("strategy_consecutive_losses"))
        if strategy and loss_limit and strategy_losses >= loss_limit:
            last_loss_ms = _int(metrics.get("strategy_last_loss_ms"))
            cooldown_left = cooldown_min * 60.0 - max(0.0, evaluated.timestamp() - last_loss_ms / 1000.0)
            metrics["loss_cooldown_left_sec"] = max(0.0, cooldown_left)
            if cooldown_left > 0:
                blocks.append(f"{str(strategy).upper()}: {strategy_losses} consecutive losses (episodes); cooldown {cooldown_left / 60.0:.0f} min left")
        elif not strategy and loss_limit and _int(metrics.get("account_consecutive_losses")) >= loss_limit:
            # Backwards-compatible account evaluation for diagnostics/tests that do
            # not supply a strategy. Production signal paths always supply one.
            last_loss_ms = _int(metrics.get("account_last_loss_ms"))
            cooldown_left = cooldown_min * 60.0 - max(0.0, evaluated.timestamp() - last_loss_ms / 1000.0)
            metrics["loss_cooldown_left_sec"] = max(0.0, cooldown_left)
            if cooldown_left > 0:
                blocks.append(f"{metrics['account_consecutive_losses']} consecutive losses (episodes); cooldown {cooldown_left / 60.0:.0f} min left")
        else:
            metrics["loss_cooldown_left_sec"] = 0.0

        account_limit = max(0, _int(settings.get("global_risk_account_consecutive_loss_limit"), 0))
        account_cooldown_min = max(0.0, _float(settings.get("global_risk_account_loss_cooldown_min"), 120.0))
        account_losses = _int(metrics.get("account_consecutive_losses"))
        if account_limit and account_losses >= account_limit:
            last_loss_ms = _int(metrics.get("account_last_loss_ms"))
            account_left = account_cooldown_min * 60.0 - max(0.0, evaluated.timestamp() - last_loss_ms / 1000.0)
            metrics["account_loss_cooldown_left_sec"] = max(0.0, account_left)
            if account_left > 0:
                blocks.append(f"ACCOUNT: {account_losses} consecutive losses (episodes); cooldown {account_left / 60.0:.0f} min left")
        else:
            metrics["account_loss_cooldown_left_sec"] = 0.0

        if blocks:
            decision = GlobalRiskDecision("BLOCK", False, 0.0, "; ".join(blocks), tuple(blocks + reductions), metrics, evaluated.isoformat())
        elif reductions:
            floor = max(0.0, min(1.0, _float(settings.get("global_risk_min_multiplier"), 0.25)))
            multiplier = max(floor, min(1.0, multiplier))
            decision = GlobalRiskDecision("REDUCE", True, multiplier, "; ".join(reductions), tuple(reductions), metrics, evaluated.isoformat())
        else:
            decision = GlobalRiskDecision("ALLOW", True, 1.0, "All global risk checks passed", (), metrics, evaluated.isoformat())
        self._last_decision = decision
        self._cache_mono = time.monotonic()
        self._cache_freeze = manual_freeze
        self._decision_cache[cache_key] = (self._cache_mono, manual_freeze, decision)
        return decision


def apply_global_risk_decision(settings: Mapping[str, Any], decision: GlobalRiskDecision) -> Dict[str, Any]:
    result = dict(settings)
    multiplier = max(0.0, min(1.0, _float(decision.risk_multiplier)))
    current = max(0.0, min(1.0, _float(result.get("portfolio_intelligence_multiplier"), 1.0)))
    result["global_risk_decision"] = decision.decision
    result["global_risk_allowed"] = bool(decision.allowed)
    result["global_risk_multiplier"] = multiplier
    result["global_risk_reason"] = decision.reason
    combined = min(current, current * multiplier)
    result["portfolio_intelligence_multiplier"] = combined
    result["combined_execution_risk_multiplier"] = combined
    # Deposit/recovery sizing already consumes portfolio_intelligence_multiplier.
    # Apply the same downward-only factor explicitly to legacy fixed/risk sizing.
    sizing = str(result.get("position_sizing", "risk_pct")).lower()
    if sizing == "fixed_lot":
        result["fixed_lot"] = max(0.0, _float(result.get("fixed_lot"), 0.01) * combined)
    elif sizing == "risk_pct" and not bool(result.get("auto_risk_from_deposit", False)):
        result["risk_per_trade_pct"] = max(0.0, _float(result.get("risk_per_trade_pct"), 0.50) * combined)
    if not decision.allowed:
        result["portfolio_allow_new_risk"] = False
    return result
