from __future__ import annotations

import hashlib
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Mapping, Optional

from analytics_log import APP_DIR, AnalyticsJournal
from audit_engine import ForensicAudit
from global_risk import GlobalRiskDecision, GlobalRiskKernel, apply_global_risk_decision
from grid_martingale import GridMartingaleController
from herman_recovery import HermanAdaptiveRecoveryController
from luiza_strategy import LuizaStrategyController
from portfolio_intelligence import PortfolioIntelligenceEngine, apply_portfolio_decision
from trading import TradeJournal, TradingController, TradingGuardError, signal_key
from xapi_client import XApiClient, is_transient_xapi_error, is_permanent_xapi_error, transient_xapi_summary

VALID_STRATEGIES = ("SMART_MONEY", "OLD_MONEY", "GRID_MARTINGALE", "HERMAN_RECOVERY", "LUIZA")
RECOVERY_STRATEGIES = ("GRID_MARTINGALE", "HERMAN_RECOVERY", "LUIZA")
MAX_SECONDARY_ACCOUNTS = 3  # MAIN + A2..A4 = four simultaneous accounts in the alpha UI.
SECONDARY_RECONNECT_DELAYS_SEC = (5, 10, 20, 40, 60, 120, 180, 300)


def _clean_strategies(values: Iterable[str] | None) -> tuple[str, ...]:
    out: list[str] = []
    for raw in values or ():
        value = str(raw).upper().strip()
        if value in VALID_STRATEGIES and value not in out:
            out.append(value)
    return tuple(out or VALID_STRATEGIES)


def _clean_symbols(values: Iterable[str] | None) -> tuple[str, ...]:
    out: list[str] = []
    for raw in values or ():
        value = str(raw).upper().strip()
        if value and value not in out:
            out.append(value)
    return tuple(out)


def _head_symbol(value: str) -> str:
    return re.split(r"[._-]", str(value or "").upper())[0]


def _norm_symbol(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _fingerprint(url: str, user_id: str) -> str:
    data = f"{str(url).strip().lower()}|{str(user_id).strip()}".encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:16]


def sanitize_profile(raw: Mapping[str, Any] | None, slot: int) -> dict[str, Any]:
    raw = dict(raw or {})
    mode = str(raw.get("mode", "demo")).lower()
    if mode not in ("demo", "real"):
        mode = "demo"
    ceiling = str(raw.get("execution_ceiling", "DEMO" if mode == "demo" else "REAL")).upper()
    if ceiling not in ("OFF", "DEMO", "REAL"):
        ceiling = "DEMO" if mode == "demo" else "REAL"
    if mode == "demo" and ceiling == "REAL":
        ceiling = "DEMO"
    try:
        risk_multiplier = float(raw.get("risk_multiplier", 1.0) or 1.0)
    except Exception:
        risk_multiplier = 1.0
    # Account multipliers are deliberately reduction-only in the alpha release.
    risk_multiplier = min(1.0, max(0.05, risk_multiplier))
    symbols = raw.get("symbols", [])
    if isinstance(symbols, str):
        symbols = [x.strip() for x in symbols.split(",") if x.strip()]
    return {
        "slot": int(slot),
        "label": str(raw.get("label") or f"ACCOUNT {slot + 1}")[:40],
        "mode": mode,
        "url": str(raw.get("url") or ""),
        "enabled_strategies": list(_clean_strategies(raw.get("enabled_strategies"))),
        "symbols": list(_clean_symbols(symbols)),
        "risk_multiplier": risk_multiplier,
        "execution_ceiling": ceiling,
        "enabled": bool(raw.get("enabled", False)),
    }


@dataclass
class AccountContext:
    slot: int
    label: str
    mode: str
    url: str
    enabled_strategies: tuple[str, ...]
    symbols: tuple[str, ...]
    risk_multiplier: float
    execution_ceiling: str
    client: Optional[XApiClient] = None
    trader: Optional[TradingController] = None
    grid_trader: Optional[GridMartingaleController] = None
    hare_trader: Optional[HermanAdaptiveRecoveryController] = None
    luiza_trader: Optional[LuizaStrategyController] = None
    portfolio_engine: PortfolioIntelligenceEngine = field(default_factory=PortfolioIntelligenceEngine)
    global_risk_kernel: GlobalRiskKernel = field(default_factory=GlobalRiskKernel)
    analytics: Optional[AnalyticsJournal] = None
    forensic_audit: Optional[ForensicAudit] = None
    trade_journal: Optional[TradeJournal] = None
    connected: bool = False
    armed: bool = False
    real_armed: bool = False
    degraded: bool = False
    last_error: str = ""
    currency: str = ""
    equity: float = 0.0
    free_margin: float = 0.0
    symbol_lookup: dict[str, str] = field(default_factory=dict)
    recovery_seen: set[str] = field(default_factory=set)
    last_reconcile: dict[str, Any] = field(default_factory=dict)
    account_fingerprint: str = ""
    degraded_since: float = 0.0
    reconnect_attempt: int = 0
    next_retry_at: float = 0.0
    risk_session_initialized: bool = False

    @property
    def account_id(self) -> str:
        return f"A{self.slot + 1}"

    def resolve_symbol(self, requested: str) -> str:
        req = str(requested or "").upper().strip()
        return (
            self.symbol_lookup.get(req)
            or self.symbol_lookup.get(_norm_symbol(req))
            or self.symbol_lookup.get(_head_symbol(req))
            or req
        )

    def accepts_symbol(self, requested: str) -> bool:
        if not self.symbols:
            return True
        req_head = _head_symbol(requested)
        req_norm = _norm_symbol(requested)
        for configured in self.symbols:
            resolved = self.resolve_symbol(configured)
            if _head_symbol(resolved) == req_head or _norm_symbol(resolved) == req_norm:
                return True
            if _head_symbol(configured) == req_head:
                return True
        return False

    def execution_allowed(self) -> bool:
        if not self.connected or not self.armed or self.degraded:
            return False
        if self.execution_ceiling == "OFF":
            return False
        if self.mode == "real":
            return self.execution_ceiling == "REAL" and self.real_armed
        return self.execution_ceiling in ("DEMO", "REAL")

    def snapshot(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "slot": self.slot,
            "label": self.label,
            "mode": self.mode,
            "url": self.url,
            "connected": self.connected,
            "armed": self.armed,
            "real_armed": self.real_armed,
            "degraded": self.degraded,
            "last_error": self.last_error,
            "currency": self.currency,
            "equity": self.equity,
            "free_margin": self.free_margin,
            "risk_multiplier": self.risk_multiplier,
            "execution_ceiling": self.execution_ceiling,
            "enabled_strategies": list(self.enabled_strategies),
            "symbols": list(self.symbols),
            "account_fingerprint": self.account_fingerprint,
            "last_reconcile": dict(self.last_reconcile or {}),
            "reconnect_attempt": self.reconnect_attempt,
            "retry_in_sec": max(0, int(self.next_retry_at - time.monotonic())) if self.next_retry_at else 0,
        }


class MultiAccountManager:
    """Secondary xAPI account runtime for MARK 2 PRO.

    The existing MARK controller remains the MAIN account.  This manager owns A2..A4.
    Market analysis is shared from MAIN, while every secondary account owns its own
    xAPI session, execution controllers, trade journal, PIE, GRK and forensic DB.

    Passwords and user IDs are never persisted by this class.  XApiClient retains
    credentials only in process memory for session recovery, matching the MAIN path.
    """

    def __init__(self, event_callback: Optional[Callable[[dict[str, Any]], None]] = None):
        self._contexts: dict[int, AccountContext] = {}
        self._lock = threading.RLock()
        self._event_callback = event_callback

    def _emit(self, ctx: AccountContext, event_type: str, message: str, **extra: Any):
        payload = {
            "type": event_type,
            "account": ctx.account_id,
            "account_label": ctx.label,
            "message": f"[{ctx.account_id} {ctx.label}] {message}",
            **extra,
        }
        if ctx.analytics is not None:
            try:
                ctx.analytics.record_event(
                    event_type,
                    payload,
                    mode=ctx.mode,
                    strategy=str(extra.get("strategy", "")),
                    symbol=str(extra.get("symbol", "")),
                    timeframe=str(extra.get("tf", "")),
                    quality=extra.get("quality") if extra.get("quality", "") != "" else None,
                    regime=str(extra.get("regime", "")),
                    decision=str(extra.get("decision", "")),
                    reason=str(message),
                )
                payload["_analytics_recorded"] = True
            except Exception:
                pass
        if self._event_callback is not None:
            try:
                self._event_callback(payload)
            except Exception:
                pass

    @staticmethod
    def _build_symbol_lookup(rows: Iterable[Mapping[str, Any]]) -> dict[str, str]:
        lookup: dict[str, str] = {}
        for row in rows or ():
            name = str(row.get("symbol") or "").strip()
            if not name:
                continue
            upper = name.upper()
            head = _head_symbol(upper)
            for key in (upper, _norm_symbol(upper), head, _norm_symbol(head)):
                lookup.setdefault(key, name)
        return lookup

    @staticmethod
    def _apply_risk_multiplier(settings: Mapping[str, Any], multiplier: float) -> dict[str, Any]:
        out = dict(settings)
        m = min(1.0, max(0.05, float(multiplier)))
        # All multipliers are reduction-only. Hard caps are never increased.
        for key in ("portfolio_risk_pct", "risk_per_trade_pct", "fixed_lot", "grid_base_lot", "hare_base_lot", "luiza_lot_per_unit"):
            try:
                if key in out:
                    out[key] = float(out[key]) * m
            except Exception:
                pass
        out["multi_account_risk_multiplier"] = m
        return out

    def connect(self, slot: int, profile: Mapping[str, Any], user_id: str, password: str) -> dict[str, Any]:
        if slot < 1 or slot > MAX_SECONDARY_ACCOUNTS:
            raise ValueError(f"Secondary slot must be 1..{MAX_SECONDARY_ACCOUNTS}")
        cfg = sanitize_profile(profile, slot)
        user_id = str(user_id or "").strip()
        password = str(password or "")
        if not user_id or not password:
            raise ValueError("User ID и пароль обязательны")
        url = str(cfg.get("url") or "").strip()
        if not url:
            raise ValueError("URL xAPI обязателен")

        fp = _fingerprint(url, user_id)
        account_dir = APP_DIR / "multi_accounts"
        analytics = AnalyticsJournal(account_dir / f"analytics_{fp}.sqlite3", account_id=f"A{slot + 1}")
        trade_journal = TradeJournal(account_dir / f"trade_log_{fp}.jsonl", analytics=analytics)
        forensic = ForensicAudit(analytics)
        client = XApiClient(url)
        ctx = AccountContext(
            slot=slot,
            label=str(cfg["label"]),
            mode=str(cfg["mode"]),
            url=url,
            enabled_strategies=_clean_strategies(cfg.get("enabled_strategies")),
            symbols=_clean_symbols(cfg.get("symbols")),
            risk_multiplier=float(cfg["risk_multiplier"]),
            execution_ceiling=str(cfg["execution_ceiling"]),
            client=client,
            trader=TradingController(client, trade_journal),
            grid_trader=GridMartingaleController(client, trade_journal),
            hare_trader=HermanAdaptiveRecoveryController(client, trade_journal),
            luiza_trader=LuizaStrategyController(client, trade_journal),
            portfolio_engine=PortfolioIntelligenceEngine(),
            global_risk_kernel=GlobalRiskKernel(),
            analytics=analytics,
            forensic_audit=forensic,
            trade_journal=trade_journal,
            connected=True,  # managed by supervisor even while broker gateway is unavailable
            account_fingerprint=fp,
        )

        try:
            # login() caches credentials in RAM *before* the socket handshake. This
            # lets a weekend/503 initial connection remain supervised without asking
            # for credentials again when the gateway returns.
            client.login(user_id, password)
            symbols = list(client.get_all_symbols() or [])
            margin = dict(client.get_margin_level() or {})
            user_data = dict(client.get_current_user_data() or {})
            ctx.currency = str(user_data.get("currency") or "")
            ctx.equity = float(margin.get("equity", 0) or 0)
            ctx.free_margin = float(margin.get("margin_free", 0) or 0)
            ctx.symbol_lookup = self._build_symbol_lookup(symbols)
            ctx.global_risk_kernel.reset_session(ctx.equity)
            ctx.risk_session_initialized = True
            ctx.degraded = False
        except Exception as exc:
            if not is_transient_xapi_error(exc):
                try:
                    client.close()
                except Exception:
                    pass
                raise
            ctx.degraded = True
            ctx.degraded_since = time.time()
            ctx.last_error = transient_xapi_summary(exc)
            ctx.reconnect_attempt = 1
            ctx.next_retry_at = time.monotonic() + SECONDARY_RECONNECT_DELAYS_SEC[0]

        with self._lock:
            old = self._contexts.pop(slot, None)
            self._contexts[slot] = ctx
        if old and old.client:
            try:
                old.client.close()
            except Exception:
                pass

        if ctx.degraded:
            self._emit(ctx, "ACCOUNT WAITING", ctx.last_error + "; автоматическое восстановление активно")
        else:
            self._emit(ctx, "ACCOUNT CONNECTED", f"{ctx.mode.upper()} · equity {ctx.equity:.2f} {ctx.currency}")
        return ctx.snapshot()

    def disconnect(self, slot: int) -> dict[str, Any]:
        with self._lock:
            ctx = self._contexts.pop(slot, None)
        if ctx is None:
            return {"slot": slot, "connected": False}
        ctx.armed = False
        ctx.real_armed = False
        if ctx.client:
            try:
                ctx.client.close()
            except Exception:
                pass
        ctx.connected = False
        self._emit(ctx, "ACCOUNT DISCONNECTED", "xAPI session closed")
        return ctx.snapshot()

    def disconnect_all(self):
        for slot in list(self._contexts):
            self.disconnect(slot)

    def arm(self, slot: int, *, real_confirmed: bool = False) -> dict[str, Any]:
        ctx = self.get(slot)
        if ctx is None or not ctx.connected:
            raise RuntimeError("Счёт не подключен")
        if ctx.execution_ceiling == "OFF":
            raise RuntimeError("Execution ceiling = OFF")
        if ctx.mode == "real":
            if ctx.execution_ceiling != "REAL":
                raise RuntimeError("Для REAL счёта execution ceiling должен быть REAL")
            if not real_confirmed:
                raise RuntimeError("REAL подтверждение не выполнено")
            ctx.real_armed = True
        else:
            ctx.real_armed = False
        ctx.armed = True
        self._emit(ctx, "ACCOUNT ARMED", f"{ctx.mode.upper()} · ceiling {ctx.execution_ceiling}")
        return ctx.snapshot()

    def disarm(self, slot: int) -> dict[str, Any]:
        ctx = self.get(slot)
        if ctx is None:
            return {"slot": slot, "connected": False, "armed": False}
        ctx.armed = False
        ctx.real_armed = False
        self._emit(ctx, "ACCOUNT DISARMED", "new automatic actions disabled")
        return ctx.snapshot()

    def get(self, slot: int) -> Optional[AccountContext]:
        with self._lock:
            return self._contexts.get(slot)

    def snapshots(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._contexts[k].snapshot() for k in sorted(self._contexts)]

    def connected_count(self) -> int:
        with self._lock:
            return sum(1 for c in self._contexts.values() if c.connected)

    def enabled_strategy_union(self) -> tuple[str, ...]:
        out: list[str] = []
        with self._lock:
            rows = list(self._contexts.values())
        for ctx in rows:
            if not ctx.connected:
                continue
            for strategy in ctx.enabled_strategies:
                if strategy not in out:
                    out.append(strategy)
        return tuple(out)

    def symbol_union(self) -> tuple[str, ...]:
        out: list[str] = []
        with self._lock:
            rows = list(self._contexts.values())
        for ctx in rows:
            if not ctx.connected:
                continue
            for symbol in ctx.symbols:
                if symbol and symbol not in out:
                    out.append(symbol)
        return tuple(out)

    def _schedule_secondary_retry(self, ctx: AccountContext):
        index = min(max(0, ctx.reconnect_attempt), len(SECONDARY_RECONNECT_DELAYS_SEC) - 1)
        delay = float(SECONDARY_RECONNECT_DELAYS_SEC[index])
        ctx.reconnect_attempt += 1
        ctx.next_retry_at = time.monotonic() + delay

    def health_check(self) -> list[dict[str, Any]]:
        """Supervise every secondary account independently and indefinitely.

        A degraded account stays fail-closed for execution, preserves ARM in RAM,
        and retries with bounded backoff. Recovery requires account probe + broker
        reconciliation before the degraded flag is cleared.
        """
        results = []
        with self._lock:
            rows = list(self._contexts.values())
        now = time.monotonic()
        for ctx in rows:
            if not ctx.client or not ctx.connected:
                continue
            if ctx.degraded and ctx.next_retry_at and now < ctx.next_retry_at:
                results.append(ctx.snapshot())
                continue
            was_degraded = ctx.degraded
            previous_error = ctx.last_error
            try:
                user_data = dict(ctx.client.get_current_user_data() or {})
                margin = dict(ctx.client.get_margin_level() or {})
                if not ctx.symbol_lookup:
                    ctx.symbol_lookup = self._build_symbol_lookup(ctx.client.get_all_symbols() or [])
                # Recovery barrier: do not mark the account healthy until forensic
                # state can be synchronized with broker history/open positions.
                if ctx.forensic_audit is not None:
                    ctx.last_reconcile = ctx.forensic_audit.reconcile(ctx.client, history_days=90)
                ctx.currency = str(user_data.get("currency") or ctx.currency or "")
                ctx.equity = float(margin.get("equity", 0) or 0)
                ctx.free_margin = float(margin.get("margin_free", 0) or 0)
                if not ctx.risk_session_initialized:
                    ctx.global_risk_kernel.reset_session(ctx.equity)
                    ctx.risk_session_initialized = True
                ctx.degraded = False
                ctx.degraded_since = 0.0
                ctx.last_error = ""
                ctx.reconnect_attempt = 0
                ctx.next_retry_at = 0.0
                if was_degraded:
                    self._emit(ctx, "ACCOUNT RECOVERED",
                               f"xAPI restored · matched {ctx.last_reconcile.get('matched',0)} · issues {ctx.last_reconcile.get('issues',0)}")
                results.append(ctx.snapshot())
            except Exception as exc:
                ctx.degraded = True
                if not ctx.degraded_since:
                    ctx.degraded_since = time.time()
                if is_transient_xapi_error(exc):
                    ctx.last_error = transient_xapi_summary(exc)
                else:
                    ctx.last_error = str(exc)
                # Even an operator-action error remains fail-closed in the manager;
                # manual Disconnect is the explicit way to stop supervision.
                self._schedule_secondary_retry(ctx)
                if not was_degraded or ctx.last_error != previous_error:
                    etype = "ACCOUNT DEGRADED" if not is_permanent_xapi_error(exc) else "ACCOUNT NEEDS ATTENTION"
                    self._emit(ctx, etype, ctx.last_error + "; retry remains active")
                results.append(ctx.snapshot())
        return results

    def reconcile(self, slot: int, *, history_days: int = 90) -> dict[str, Any]:
        ctx = self.get(slot)
        if ctx is None or not ctx.connected or ctx.client is None or ctx.forensic_audit is None:
            raise RuntimeError("Счёт не подключен")
        result = ctx.forensic_audit.reconcile(ctx.client, history_days=max(1, int(history_days)))
        ctx.last_reconcile = dict(result or {})
        self._emit(ctx, "ACCOUNT RECONCILIATION", f"matched {result.get('matched',0)} · issues {result.get('issues',0)}")
        return {"account": ctx.account_id, **result}

    def _settings_for_context(self, base: Mapping[str, Any], ctx: AccountContext) -> dict[str, Any]:
        out = self._apply_risk_multiplier(base, ctx.risk_multiplier)
        out["enabled_strategies"] = list(ctx.enabled_strategies)
        out["multi_strategy_enabled"] = True
        out["autotrade_symbols"] = list(ctx.symbols)
        # The account-level execution ceiling is independent from MAIN's deployment
        # matrix in this alpha.  Strategy/symbol selection + ARM remains mandatory.
        out["deployment_matrix_enabled"] = False
        out["multi_account_id"] = ctx.account_id
        out["multi_account_label"] = ctx.label
        return out

    def process_strategy_event(
        self,
        *,
        strategy: str,
        symbol: str,
        candles: list[Any],
        analysis: Any,
        signal: Any,
        news_blocked: bool,
        base_settings: Mapping[str, Any],
        genome_decision: Any = None,
    ) -> list[dict[str, Any]]:
        """Fan one already-computed market signal into every connected secondary account.

        Market analysis is intentionally not recomputed per account.  Broker-specific
        quote, volume, margin, open-position and risk checks remain per-account.
        """
        strategy = str(strategy or "").upper()
        results: list[dict[str, Any]] = []
        with self._lock:
            contexts = list(self._contexts.values())
        for ctx in contexts:
            if not ctx.connected or strategy not in ctx.enabled_strategies or not ctx.accepts_symbol(symbol):
                continue
            results.append(self._process_one(ctx, strategy, symbol, candles, analysis, signal, news_blocked, base_settings, genome_decision))
        return results

    def _process_one(
        self,
        ctx: AccountContext,
        strategy: str,
        symbol: str,
        candles: list[Any],
        analysis: Any,
        signal: Any,
        news_blocked: bool,
        base_settings: Mapping[str, Any],
        genome_decision: Any,
    ) -> dict[str, Any]:
        resolved = ctx.resolve_symbol(symbol)
        if not ctx.execution_allowed():
            return {"account": ctx.account_id, "status": "NOT_ARMED", "strategy": strategy, "symbol": resolved}
        if ctx.client is None:
            return {"account": ctx.account_id, "status": "NO_CLIENT", "strategy": strategy, "symbol": resolved}

        effective = self._settings_for_context(base_settings, ctx)
        effective["portfolio_allow_new_risk"] = True
        effective["deployment_allow_new_risk"] = True
        effective["shadow_mode_enabled"] = False

        try:
            open_trades = list(ctx.client.get_trades(True) or [])
            margin = dict(ctx.client.get_margin_level() or {})
            ctx.equity = float(margin.get("equity", 0) or 0)
            ctx.free_margin = float(margin.get("margin_free", 0) or 0)
            decision = ctx.portfolio_engine.evaluate(
                effective, resolved, strategy, analysis, signal, open_trades, margin, genome_decision,
            )
            effective = apply_portfolio_decision(effective, decision)
        except Exception as exc:
            decision = None
            effective["portfolio_allow_new_risk"] = False
            effective["portfolio_intelligence_multiplier"] = 0.0
            effective["portfolio_intelligence_reason"] = f"Portfolio Intelligence error: {exc}"

        try:
            grk = ctx.global_risk_kernel.evaluate(
                effective, ctx.client, ctx.forensic_audit, open_trades=open_trades, margin=margin, strategy=strategy,
            )
            effective = apply_global_risk_decision(effective, grk)
        except Exception as exc:
            grk = GlobalRiskDecision(
                "BLOCK", False, 0.0, f"Global Risk Kernel error: {exc}",
                (f"Global Risk Kernel error: {exc}",), {}, datetime.now(timezone.utc).isoformat(),
            )
            effective = apply_global_risk_decision(effective, grk)

        if not getattr(grk, "allowed", False):
            self._emit(ctx, "GLOBAL RISK BLOCK", grk.reason, strategy=strategy, symbol=resolved,
                       tf=getattr(analysis, "execution_tf", ""), quality=getattr(signal, "score", "") if signal else "",
                       regime=getattr(analysis, "regime", ""), decision="BLOCK")
            return {"account": ctx.account_id, "status": "GRK_BLOCK", "reason": grk.reason}

        episode_id = ""
        if signal is not None and ctx.forensic_audit is not None and getattr(signal, "entry_idx", -1) < len(candles):
            try:
                audit_key = signal_key(resolved, getattr(analysis, "execution_tf", ""), signal,
                                       candles[signal.entry_idx].time_ms, strategy)
                audit_settings = dict(effective)
                audit_settings["deployment_mode"] = ctx.execution_ceiling
                audit_settings["shadow_mode_enabled"] = False
                episode_id = ctx.forensic_audit.start_episode(
                    signal_key=audit_key, signal=signal, analysis=analysis, strategy=strategy, symbol=resolved,
                    mode=ctx.mode, portfolio_decision=decision, settings=audit_settings, algorithms=(),
                    client=ctx.client, global_risk_decision=grk, deployment=None,
                )
            except Exception:
                episode_id = ""

        if strategy in RECOVERY_STRATEGIES:
            controller = {
                "GRID_MARTINGALE": ctx.grid_trader,
                "HERMAN_RECOVERY": ctx.hare_trader,
                "LUIZA": ctx.luiza_trader,
            }[strategy]
            if controller is None:
                return {"account": ctx.account_id, "status": "NO_RUNTIME"}
            seed = signal
            if signal is not None and getattr(signal, "entry_idx", -1) < len(candles):
                skey = signal_key(resolved, getattr(analysis, "execution_tf", ""), signal,
                                  candles[signal.entry_idx].time_ms, strategy)
                if skey in ctx.recovery_seen:
                    seed = None
            try:
                actions = controller.process(
                    resolved, candles, seed, effective, ctx.mode,
                    real_armed=ctx.real_armed, news_blocked=news_blocked,
                )
            except TradingGuardError as exc:
                self._emit(ctx, f"{strategy} BLOCK", str(exc), strategy=strategy, symbol=resolved,
                           tf=getattr(analysis, "execution_tf", ""), quality=getattr(signal, "score", "") if signal else "")
                return {"account": ctx.account_id, "status": "BLOCK", "reason": str(exc)}
            except Exception as exc:
                ctx.last_error = str(exc)
                self._emit(ctx, f"{strategy} ERROR", str(exc), strategy=strategy, symbol=resolved)
                return {"account": ctx.account_id, "status": "ERROR", "reason": str(exc)}
            accepted = 0
            for action in actions:
                result = getattr(action, "result", None)
                if result is not None and getattr(result, "accepted", False):
                    accepted += 1
                    if getattr(action, "kind", "") == "START" and seed is not None:
                        ctx.recovery_seen.add(skey)
                if result is not None and episode_id and ctx.forensic_audit is not None:
                    try:
                        ctx.forensic_audit.record_unplanned_result(
                            episode_id, result, strategy=strategy, timeframe=getattr(analysis, "execution_tf", ""),
                            settings=effective, algorithms=(),
                        )
                    except Exception:
                        pass
                self._emit(ctx, f"{strategy} {getattr(action, 'kind', 'ACTION')}", getattr(action, "message", ""),
                           strategy=strategy, symbol=resolved, tf=getattr(analysis, "execution_tf", ""),
                           quality=getattr(signal, "score", "") if signal else "")
            return {"account": ctx.account_id, "status": "ACTIONS", "actions": len(actions), "accepted": accepted}

        if signal is None or ctx.trader is None:
            return {"account": ctx.account_id, "status": "NO_SIGNAL"}
        if decision is not None and not decision.allowed:
            self._emit(ctx, "PIE BLOCK", decision.reason, strategy=strategy, symbol=resolved,
                       tf=getattr(analysis, "execution_tf", ""), quality=getattr(signal, "score", ""), decision="BLOCK")
            return {"account": ctx.account_id, "status": "PIE_BLOCK", "reason": decision.reason}
        try:
            candle_time = candles[signal.entry_idx].time_ms
            plan = ctx.trader.build_plan(
                resolved, getattr(analysis, "execution_tf", ""), signal, candle_time,
                ctx.mode, effective, real_armed=ctx.real_armed, news_blocked=news_blocked, strategy=strategy,
            )
            intent_id = ""
            if episode_id and ctx.forensic_audit is not None:
                intent_id = ctx.forensic_audit.begin_order_intent(
                    episode_id, plan, strategy=strategy, timeframe=getattr(analysis, "execution_tf", ""),
                    expected_comment=ctx.trader._strategy_comment_prefix(strategy, getattr(analysis, "execution_tf", "")),
                    settings=effective, algorithms=(),
                )
            result = ctx.trader.execute(plan, effective)
            if intent_id and ctx.forensic_audit is not None:
                ctx.forensic_audit.complete_order_intent(intent_id, result)
        except TradingGuardError as exc:
            self._emit(ctx, "EXECUTION BLOCK", str(exc), strategy=strategy, symbol=resolved,
                       tf=getattr(analysis, "execution_tf", ""), quality=getattr(signal, "score", ""))
            return {"account": ctx.account_id, "status": "BLOCK", "reason": str(exc)}
        except Exception as exc:
            ctx.last_error = str(exc)
            self._emit(ctx, "EXECUTION ERROR", str(exc), strategy=strategy, symbol=resolved)
            return {"account": ctx.account_id, "status": "ERROR", "reason": str(exc)}

        self._emit(ctx, "TRADE", f"{result.status} · order {result.order or '—'} · {result.message or ''}",
                   strategy=strategy, symbol=resolved, tf=getattr(analysis, "execution_tf", ""),
                   quality=getattr(signal, "score", ""), decision=result.status)
        return {"account": ctx.account_id, "status": result.status, "accepted": bool(result.accepted), "order": result.order}
