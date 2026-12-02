from __future__ import annotations

"""Shadow execution, forensic trade episodes and broker reconciliation.

This module is deliberately broker-command free.  It observes the same live quotes
as the execution controllers, persists counterfactual shadow trades and reconciles
local order intents with broker state.  A telemetry failure must never alter the
real execution decision.
"""

import hashlib
import json
import math
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from xapi_client import BUY, SELL


AUDIT_SCHEMA_VERSION = 4
ALGORITHM_BUILD = "MARK 2 PRO v10.4.4-HF1"
ROBOT_PREFIXES = ("TI-V", "TI-GRID", "TI-HARE", "TI-LUIZA")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _hash(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _safe_settings(settings: Mapping[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in dict(settings or {}).items():
        lowered = str(key).lower()
        if any(token in lowered for token in ("password", "secret", "token", "api_key", "private")):
            out[str(key)] = "***REDACTED***"
        else:
            out[str(key)] = value
    return out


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


def _trade_ids(row: Mapping[str, Any]) -> set[int]:
    result: set[int] = set()
    for key in ("order", "order2", "position"):
        value = _int(row.get(key), 0)
        if value > 0:
            result.add(value)
    return result


def _intent_broker_ids(row: Mapping[str, Any]) -> set[int]:
    """Broker identifiers already known for a local intent.

    xAPI's ``tradeTransaction`` acknowledgement and later trade/history records do
    not always expose the same numeric identifier in the ``order`` field.  MARK
    persists both the acknowledgement order and the reconciled/open position id,
    so reconciliation must accept either identifier.
    """
    result: set[int] = set()
    for key in ("broker_order", "broker_position"):
        value = _int(row.get(key), 0)
        if value > 0:
            result.add(value)
    return result



def _coalesce_closed_fills(all_broker, intents):
    """Normalize fully closed split fills only with unique local ID evidence.

    Raw history remains untouched in AnalyticsJournal. Unknown positions, live
    residuals, repeated fill IDs and volume discrepancies retain fail-closed
    reconciliation. Never merge across broker position IDs or account journals.
    """
    groups = defaultdict(list)
    open_ids = set().union(*(_trade_ids(t) for t, closed in all_broker if not closed))
    for idx, (trade, closed) in enumerate(all_broker):
        position = _int(trade.get("position"))
        if closed and position > 0:
            groups[position].append((idx, trade))
    replacements = {}
    consumed = set()
    for position, members in groups.items():
        if len(members) < 2:
            continue
        rows = [t for _, t in members]
        first = rows[0]
        fields = ("symbol", "cmd", "open_time", "open_price", "customComment")
        if any(any(t.get(k) != first.get(k) for k in fields) for t in rows):
            continue
        orders = [_int(t.get("order")) for t in rows]
        if min(orders) <= 0 or len(set(orders)) != len(orders):
            continue
        if _int(first.get("open_time")) <= 0 or any(
            _int(t.get("close_time")) < _int(t.get("open_time")) for t in rows
        ):
            continue
        numeric = ("volume", "open_price", "close_price", "profit", "commission", "storage")
        try:
            if any(not math.isfinite(float(t.get(k) or 0)) for t in rows for k in numeric):
                continue
        except (TypeError, ValueError):
            continue
        if any(_float(t.get("volume")) <= 0 for t in rows):
            continue
        volume = sum(_float(t.get("volume")) for t in rows)
        ids = set().union(*(_trade_ids(t) for t in rows))
        if ids.intersection(open_ids):
            continue
        owners = [i for i in intents if _intent_broker_ids(i).intersection(ids)
                  and str(i.get("state") or "").upper() in ("ACCEPTED", "OPEN", "CLOSED")]
        if len(owners) != 1:
            continue
        owner = owners[0]
        if not math.isfinite(_float(owner.get("volume"))):
            continue
        if (str(owner.get("symbol") or "").upper() != str(first.get("symbol") or "").upper()
                or str(owner.get("side") or "").upper() != _side_from_cmd(first.get("cmd"))
                or str(owner.get("strategy") or "").upper() != _strategy_from_comment(first.get("customComment"))
                or abs(_float(owner.get("volume")) - volume) > 1e-8):
            continue
        # The representative must retain an identifier known to the owner.
        linked = [t for t in rows if _intent_broker_ids(owner).intersection(_trade_ids(t))]
        merged = dict(linked[0])
        merged["volume"] = volume
        merged["close_time"] = max(_int(t.get("close_time")) for t in rows)
        merged["close_price"] = sum(_float(t.get("close_price")) * _float(t.get("volume")) for t in rows) / volume
        for key in ("profit", "commission", "storage"):
            merged[key] = sum(_float(t.get(key)) for t in rows)
        comments = {str(t.get("comment") or "") for t in rows}
        merged["comment"] = next(iter(comments)) if len(comments) == 1 else "BROKER_CLOSED_SPLIT"
        merged["reconciliation_fill_count"] = len(rows)
        replacements[members[0][0]] = (merged, True)
        consumed.update(idx for idx, _ in members[1:])
    return [replacements.get(idx, item) for idx, item in enumerate(all_broker) if idx not in consumed]


def _is_robot_trade(row: Mapping[str, Any]) -> bool:
    comment = str(row.get("customComment") or "").upper()
    return comment.startswith(ROBOT_PREFIXES)


def _side_from_cmd(value: Any) -> str:
    return "LONG" if _int(value, -1) == BUY else "SHORT" if _int(value, -1) == SELL else ""


def _strategy_from_comment(comment: Any) -> str:
    value = str(comment or "").upper()
    if value.startswith("TI-LUIZA"):
        return "LUIZA"
    if value.startswith("TI-HARE"):
        return "HERMAN_RECOVERY"
    if value.startswith("TI-GRID"):
        return "GRID_MARTINGALE"
    if value.startswith("TI-V") and " OLD" in value[:24]:
        return "OLD_MONEY"
    if value.startswith("TI-V") and " SMC" in value[:24]:
        return "SMART_MONEY"
    return "EXTERNAL"


class ForensicAudit:
    def __init__(self, analytics: Any):
        self.analytics = analytics
        self._init_db()

    def _init_db(self) -> None:
        with self.analytics._lock, self.analytics.connection() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS trade_episodes(
                    episode_id TEXT PRIMARY KEY,
                    signal_key TEXT NOT NULL UNIQUE,
                    detected_utc TEXT NOT NULL,
                    updated_utc TEXT NOT NULL,
                    mode TEXT, strategy TEXT, symbol TEXT, timeframe TEXT, side TEXT,
                    signal_price REAL, stop REAL, target REAL, quality REAL,
                    entry_reason TEXT, signal_json TEXT NOT NULL,
                    pie_decision TEXT, pie_reason TEXT, pie_multiplier REAL,
                    deployment_mode TEXT,
                    global_risk_decision TEXT, global_risk_reason TEXT,
                    global_risk_multiplier REAL, global_risk_metrics_json TEXT,
                    combined_risk_multiplier REAL,
                    settings_hash TEXT, settings_json TEXT NOT NULL,
                    algorithms_hash TEXT, algorithms_json TEXT NOT NULL,
                    shadow_cohort TEXT, shadow_status TEXT, shadow_volume REAL,
                    shadow_entry_price REAL, shadow_exit_price REAL,
                    shadow_open_utc TEXT, shadow_close_utc TEXT, shadow_exit_reason TEXT,
                    shadow_mae REAL DEFAULT 0, shadow_mfe REAL DEFAULT 0,
                    shadow_profit_points REAL DEFAULT 0, shadow_profit_currency REAL,
                    shadow_r_multiple REAL DEFAULT 0, shadow_duration_sec REAL DEFAULT 0,
                    real_status TEXT, real_order INTEGER, real_position INTEGER,
                    real_expected_price REAL, real_fill_price REAL, real_slippage REAL,
                    real_open_utc TEXT, real_close_utc TEXT, real_close_price REAL,
                    real_exit_reason TEXT, real_profit REAL, real_mae REAL DEFAULT 0,
                    real_mfe REAL DEFAULT 0, real_duration_sec REAL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_episode_updated ON trade_episodes(updated_utc);
                CREATE INDEX IF NOT EXISTS idx_episode_symbol ON trade_episodes(symbol);
                CREATE INDEX IF NOT EXISTS idx_episode_shadow ON trade_episodes(shadow_status);
                CREATE TABLE IF NOT EXISTS episode_quotes(
                    episode_id TEXT NOT NULL,
                    observed_ms INTEGER NOT NULL,
                    utc TEXT NOT NULL,
                    bid REAL, ask REAL, high REAL, low REAL, source TEXT,
                    PRIMARY KEY(episode_id, observed_ms)
                );
                CREATE INDEX IF NOT EXISTS idx_quote_episode ON episode_quotes(episode_id, observed_ms);
                CREATE TABLE IF NOT EXISTS order_intents(
                    intent_id TEXT PRIMARY KEY,
                    episode_id TEXT,
                    idempotency_key TEXT NOT NULL,
                    created_utc TEXT NOT NULL,
                    updated_utc TEXT NOT NULL,
                    strategy TEXT, symbol TEXT, timeframe TEXT, side TEXT,
                    volume REAL, expected_price REAL, sl REAL, tp REAL,
                    expected_comment TEXT, state TEXT NOT NULL,
                    broker_order INTEGER, broker_position INTEGER,
                    status_message TEXT, raw_result_json TEXT NOT NULL,
                    settings_hash TEXT, settings_json TEXT NOT NULL,
                    algorithms_hash TEXT, algorithms_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_intent_key ON order_intents(idempotency_key);
                CREATE INDEX IF NOT EXISTS idx_intent_order ON order_intents(broker_order);
                CREATE TABLE IF NOT EXISTS reconciliation_runs(
                    run_id TEXT PRIMARY KEY, utc TEXT NOT NULL,
                    local_intents INTEGER, broker_open INTEGER, broker_history INTEGER,
                    matched INTEGER, issues INTEGER, summary_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reconciliation_issues(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL, utc TEXT NOT NULL, severity TEXT NOT NULL,
                    issue_type TEXT NOT NULL, episode_id TEXT, intent_id TEXT,
                    broker_order INTEGER, symbol TEXT, strategy TEXT, message TEXT,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_recon_issue_run ON reconciliation_issues(run_id);
                """
            )
            # CREATE TABLE IF NOT EXISTS does not add columns to an existing
            # pre-release v10.2 database. Keep upgrades additive so an operator can
            # install a hotfix over an earlier build without losing forensic data.
            self._ensure_columns(
                con,
                "order_intents",
                {
                    "settings_hash": "TEXT",
                    "settings_json": "TEXT NOT NULL DEFAULT '{}'",
                    "algorithms_hash": "TEXT",
                    "algorithms_json": "TEXT NOT NULL DEFAULT '[]'",
                },
            )
            self._ensure_columns(
                con,
                "trade_episodes",
                {
                    "deployment_mode": "TEXT",
                    "global_risk_decision": "TEXT",
                    "global_risk_reason": "TEXT",
                    "global_risk_multiplier": "REAL",
                    "global_risk_metrics_json": "TEXT NOT NULL DEFAULT '{}'",
                    "combined_risk_multiplier": "REAL",
                },
            )
            con.execute("PRAGMA user_version=%d" % AUDIT_SCHEMA_VERSION)
            con.commit()

    @staticmethod
    def _ensure_columns(con: Any, table: str, columns: Mapping[str, str]) -> None:
        existing = {str(row[1]) for row in con.execute(f"PRAGMA table_info({table})").fetchall()}
        for name, declaration in columns.items():
            if name not in existing:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")

    def _event(self, event_type: str, payload: Mapping[str, Any], *, episode_id: str = "",
               decision: str = "", reason: str = "") -> None:
        try:
            row = dict(payload)
            if episode_id:
                row["episode_id"] = episode_id
            self.analytics.record_event(
                event_type, row, mode=str(row.get("mode") or ""),
                strategy=str(row.get("strategy") or ""), symbol=str(row.get("symbol") or ""),
                timeframe=str(row.get("timeframe") or row.get("tf") or ""),
                side=str(row.get("side") or ""), quality=row.get("quality"),
                regime=str(row.get("regime") or ""), decision=decision,
                reason=reason,
            )
        except Exception:
            pass

    @staticmethod
    def _episode_id(signal_key: str) -> str:
        return "EP-" + hashlib.sha256(str(signal_key).encode("utf-8")).hexdigest()[:20].upper()

    @staticmethod
    def _quote(client: Any, symbol: str) -> Dict[str, float]:
        if not client:
            return {}
        try:
            info = client.get_symbol(symbol) or {}
            return {
                "bid": _float(info.get("bid")), "ask": _float(info.get("ask")),
                "precision": _int(info.get("precision"), 5),
                "lot_min": _float(info.get("lotMin"), 0.01),
                "lot_max": _float(info.get("lotMax"), 100.0),
                "lot_step": _float(info.get("lotStep", info.get("lotMin")), 0.01),
            }
        except Exception:
            return {}

    @staticmethod
    def _normalize_volume(raw: float, quote: Mapping[str, Any]) -> float:
        minimum = max(0.000001, _float(quote.get("lot_min"), 0.01))
        maximum = max(minimum, _float(quote.get("lot_max"), raw or minimum))
        step = max(0.000001, _float(quote.get("lot_step"), minimum))
        value = math.floor(max(minimum, min(maximum, raw)) / step + 1e-12) * step
        return round(value, max(0, min(8, len(f"{step:.10f}".rstrip("0").split(".")[-1]))))

    def _shadow_volume(self, strategy: str, settings: Mapping[str, Any], quote: Mapping[str, Any],
                       client: Any, side: str, entry: float, stop: float, pie_multiplier: float) -> float:
        strategy = str(strategy).upper()
        raw = 0.01
        if strategy == "LUIZA":
            try:
                margin = client.get_margin_level() if client else {}
                source = str(settings.get("luiza_capital_source", "EQUITY")).upper()
                capital = _float(settings.get("luiza_fixed_capital")) if source == "FIXED" else _float(
                    margin.get("balance") if source == "BALANCE" else margin.get("equity")
                )
                unit = max(1e-12, _float(settings.get("luiza_deposit_unit"), 100.0))
                units = capital / unit
                if bool(settings.get("luiza_round_full_units", True)):
                    units = math.floor(units + 1e-12)
                raw = units * _float(settings.get("luiza_lot_per_unit"), 0.01)
            except Exception:
                raw = _float(settings.get("luiza_lot_per_unit"), 0.01)
        elif strategy == "HERMAN_RECOVERY":
            raw = _float(settings.get("hare_base_lot"), 0.01)
        elif strategy == "GRID_MARTINGALE":
            raw = _float(settings.get("grid_base_lot"), 0.01)
        elif str(settings.get("position_sizing", "risk_pct")) == "fixed_lot":
            raw = _float(settings.get("fixed_lot"), 0.01)
        else:
            try:
                margin = client.get_margin_level() if client else {}
                equity = _float(margin.get("equity"))
                risk = equity * _float(settings.get("risk_per_trade_pct"), 0.50) / 100.0
                cmd = BUY if side == "LONG" else SELL
                loss_one = abs(_float(client.get_profit_calculation(str(settings.get("_audit_symbol") or ""), cmd, 1.0, entry, stop)))
                raw = risk / loss_one if loss_one > 0 else 0.01
            except Exception:
                raw = 0.01
        raw *= max(0.0, min(1.0, pie_multiplier if pie_multiplier > 0 else 1.0))
        cap_key = "luiza_max_lot" if strategy == "LUIZA" else "hare_max_lot" if strategy == "HERMAN_RECOVERY" else "grid_max_lot" if strategy == "GRID_MARTINGALE" else ""
        if cap_key:
            raw = min(raw, _float(settings.get(cap_key), raw))
        return self._normalize_volume(max(raw, _float(quote.get("lot_min"), 0.01)), quote)

    def start_episode(
        self, *, signal_key: str, signal: Any, analysis: Any, strategy: str, symbol: str,
        mode: str, portfolio_decision: Any, settings: Mapping[str, Any],
        algorithms: Sequence[Mapping[str, Any]], client: Any = None,
        global_risk_decision: Any = None, deployment: Any = None,
    ) -> str:
        episode_id = self._episode_id(signal_key)
        now = utc_now()
        safe_settings = _safe_settings(settings)
        safe_settings["_audit_symbol"] = symbol
        algorithms_rows = list(algorithms or [])
        pie_allowed = bool(getattr(portfolio_decision, "allowed", False))
        pie_decision = "ALLOW" if pie_allowed else "BLOCK"
        pie_reason = str(getattr(portfolio_decision, "reason", "Portfolio decision unavailable"))
        pie_multiplier = _float(getattr(portfolio_decision, "risk_multiplier", 0.0))
        risk_allowed = True if global_risk_decision is None else bool(getattr(global_risk_decision, "allowed", False))
        risk_name = str(getattr(global_risk_decision, "decision", "NOT_EVALUATED"))
        risk_reason = str(getattr(global_risk_decision, "reason", "Global risk decision not supplied"))
        risk_multiplier = _float(getattr(global_risk_decision, "risk_multiplier", 1.0))
        risk_metrics = dict(getattr(global_risk_decision, "metrics", {}) or {})
        deployment_mode = str(getattr(deployment, "deployment_mode", settings.get("deployment_mode", "SHADOW")))
        quote = self._quote(client, symbol)
        entry = quote.get("ask" if str(signal.side).upper() == "LONG" else "bid") or _float(signal.entry)
        shadow_enabled = bool(settings.get("shadow_mode_enabled", True))
        include_blocked = bool(settings.get("shadow_include_blocked", True))
        shadow_open = shadow_enabled and (pie_allowed or include_blocked)
        if not pie_allowed:
            cohort = "PIE_BLOCKED_COUNTERFACTUAL"
        elif not risk_allowed:
            cohort = "GLOBAL_RISK_BLOCKED_COUNTERFACTUAL"
        elif deployment_mode in ("OFF", "SHADOW"):
            cohort = "DEPLOYMENT_SHADOW_ONLY"
        else:
            cohort = "RISK_ALLOWED"
        pie_volume_multiplier = pie_multiplier if pie_allowed and pie_multiplier > 0 else 1.0
        risk_volume_multiplier = risk_multiplier if risk_allowed and risk_multiplier > 0 else 1.0
        combined_multiplier = max(0.0, min(1.0, pie_volume_multiplier * risk_volume_multiplier))
        volume = self._shadow_volume(
            strategy, safe_settings, quote, client, str(signal.side).upper(),
            _float(entry), _float(signal.stop), combined_multiplier,
        )
        signal_payload = {
            "signal_key": signal_key, "entry": _float(signal.entry), "stop": _float(signal.stop),
            "target": _float(signal.target), "rr": _float(signal.rr), "quality": _int(signal.score),
            "grade": str(getattr(signal, "grade", "")), "reason": str(getattr(signal, "reason", "")),
            "quality_factors": list(getattr(signal, "quality_factors", ()) or ()),
            "historical_hit_rate": getattr(signal, "historical_hit_rate", None),
            "historical_sample": _int(getattr(signal, "historical_sample", 0)),
            "regime": str(getattr(analysis, "regime", "")),
            "consensus": str(getattr(analysis, "consensus", "")),
            "alignment": _int(getattr(analysis, "alignment", 0)),
            "volatility_ratio": _float(getattr(analysis, "volatility_ratio", 0)),
            "algorithm_build": ALGORITHM_BUILD,
        }
        with self.analytics._lock, self.analytics.connection() as con:
            exists = con.execute("SELECT episode_id FROM trade_episodes WHERE signal_key=?", (signal_key,)).fetchone()
            if not exists:
                # v10.4.4 removed mutable entry price from signal keys. Reuse a
                # legacy episode created on the same signal candle instead of
                # duplicating Shadow/Audit state after an in-place upgrade.
                exists = con.execute(
                    "SELECT episode_id FROM trade_episodes WHERE signal_key LIKE ? ORDER BY detected_utc DESC LIMIT 1",
                    (signal_key + "|%",),
                ).fetchone()
            if exists:
                return str(exists[0])
            con.execute(
                """INSERT INTO trade_episodes(
                    episode_id,signal_key,detected_utc,updated_utc,mode,strategy,symbol,timeframe,side,
                    signal_price,stop,target,quality,entry_reason,signal_json,pie_decision,pie_reason,pie_multiplier,
                    deployment_mode,global_risk_decision,global_risk_reason,global_risk_multiplier,
                    global_risk_metrics_json,combined_risk_multiplier,
                    settings_hash,settings_json,algorithms_hash,algorithms_json,shadow_cohort,shadow_status,
                    shadow_volume,shadow_entry_price,shadow_open_utc,real_status)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    episode_id, signal_key, now, now, str(mode), str(strategy), str(symbol),
                    str(getattr(analysis, "execution_tf", "")), str(signal.side).upper(),
                    _float(signal.entry), _float(signal.stop), _float(signal.target), _float(signal.score),
                    str(getattr(signal, "reason", "")), _json(signal_payload), pie_decision, pie_reason,
                    pie_multiplier, deployment_mode, risk_name, risk_reason, risk_multiplier,
                    _json(risk_metrics), combined_multiplier,
                    _hash(safe_settings), _json(safe_settings), _hash(algorithms_rows),
                    _json(algorithms_rows), cohort, "OPEN" if shadow_open else "DISABLED",
                    volume, _float(entry), now if shadow_open else "", "NONE",
                ),
            )
            con.commit()
        self._event(
            "TRADE_EPISODE_START", {
                "mode": mode, "strategy": strategy, "symbol": symbol,
                "timeframe": str(getattr(analysis, "execution_tf", "")), "side": str(signal.side).upper(),
                "quality": _int(signal.score), "regime": str(getattr(analysis, "regime", "")),
                "signal_key": signal_key, "pie_decision": pie_decision, "pie_reason": pie_reason,
                "deployment_mode": deployment_mode, "global_risk_decision": risk_name,
                "global_risk_reason": risk_reason, "global_risk_multiplier": risk_multiplier,
                "combined_risk_multiplier": combined_multiplier,
                "settings_hash": _hash(safe_settings), "algorithms_hash": _hash(algorithms_rows),
                "shadow_cohort": cohort,
            }, episode_id=episode_id, decision=pie_decision, reason=pie_reason,
        )
        if not pie_allowed:
            self._event(
                "PIE_BLOCKED_SIGNAL", {
                    "mode": mode, "strategy": strategy, "symbol": symbol,
                    "timeframe": str(getattr(analysis, "execution_tf", "")), "side": str(signal.side).upper(),
                    "quality": _int(signal.score), "regime": str(getattr(analysis, "regime", "")),
                    "signal_key": signal_key, "counterfactual_shadow": bool(shadow_open),
                }, episode_id=episode_id, decision="BLOCK", reason=pie_reason,
            )
        if not risk_allowed:
            self._event(
                "GLOBAL_RISK_BLOCKED_SIGNAL", {
                    "mode": mode, "strategy": strategy, "symbol": symbol,
                    "timeframe": str(getattr(analysis, "execution_tf", "")), "side": str(signal.side).upper(),
                    "quality": _int(signal.score), "signal_key": signal_key,
                    "counterfactual_shadow": bool(shadow_open), "deployment_mode": deployment_mode,
                }, episode_id=episode_id, decision="BLOCK", reason=risk_reason,
            )
        return episode_id

    def observe_market(self, symbol: str, candles: Sequence[Any], *, client: Any = None,
                       source: str = "LIVE_SCAN", max_quote_points: int = 2500) -> int:
        quote = self._quote(client, symbol)
        bid = _float(quote.get("bid")); ask = _float(quote.get("ask"))
        if bid <= 0 or ask <= 0:
            return 0
        now_ms = int(time.time() * 1000)
        now_iso = utc_now()
        last = candles[-1] if candles else None
        candle_ms = _int(getattr(last, "time_ms", 0)) if last is not None else 0
        candle_high = _float(getattr(last, "high", max(bid, ask))) if last is not None else max(bid, ask)
        candle_low = _float(getattr(last, "low", min(bid, ask))) if last is not None else min(bid, ask)
        updates = 0
        close_events: List[Tuple[str, str, str, float, float]] = []
        with self.analytics._lock, self.analytics.connection() as con:
            rows = con.execute(
                """SELECT * FROM trade_episodes WHERE UPPER(symbol)=UPPER(?)
                   AND (shadow_status='OPEN' OR real_status IN ('PLANNED','ACCEPTED','OPEN'))""", (symbol,)
            ).fetchall()
            for raw in rows:
                row = dict(raw)
                episode_id = str(row["episode_id"])
                con.execute(
                    "INSERT OR IGNORE INTO episode_quotes(episode_id,observed_ms,utc,bid,ask,high,low,source) VALUES(?,?,?,?,?,?,?,?)",
                    (episode_id, now_ms, now_iso, bid, ask, candle_high, candle_low, source),
                )
                # Bound replay storage per episode. MAE/MFE and final results remain
                # in trade_episodes even after the oldest chart samples are pruned.
                quote_limit = max(10, int(max_quote_points or 2500))
                con.execute(
                    """DELETE FROM episode_quotes WHERE rowid IN (
                       SELECT rowid FROM episode_quotes WHERE episode_id=?
                       ORDER BY observed_ms DESC LIMIT -1 OFFSET ?
                    )""",
                    (episode_id, quote_limit),
                )
                side = str(row.get("side") or "LONG").upper()
                entry = _float(row.get("shadow_entry_price") or row.get("signal_price"))
                stop = _float(row.get("stop")); target = _float(row.get("target"))
                current_exit = bid if side == "LONG" else ask
                favourable = (current_exit - entry) if side == "LONG" else (entry - current_exit)
                adverse = (entry - current_exit) if side == "LONG" else (current_exit - entry)
                shadow_mae = max(_float(row.get("shadow_mae")), adverse)
                shadow_mfe = max(_float(row.get("shadow_mfe")), favourable)
                real_entry = _float(row.get("real_fill_price") or row.get("real_expected_price") or entry)
                real_favourable = (current_exit - real_entry) if side == "LONG" else (real_entry - current_exit)
                real_adverse = (real_entry - current_exit) if side == "LONG" else (current_exit - real_entry)
                con.execute(
                    "UPDATE trade_episodes SET updated_utc=?,shadow_mae=?,shadow_mfe=?,real_mae=MAX(real_mae,?),real_mfe=MAX(real_mfe,?) WHERE episode_id=?",
                    (now_iso, shadow_mae, shadow_mfe, real_adverse, real_favourable, episode_id),
                )
                if str(row.get("shadow_status")) != "OPEN":
                    updates += 1
                    continue
                # Candle extremes are used only after the signal candle. On the initial
                # observation only executable Bid/Ask is considered to avoid look-ahead.
                detected_ms = int(datetime.fromisoformat(str(row["detected_utc"])).timestamp() * 1000)
                high = candle_high if candle_ms > detected_ms else current_exit
                low = candle_low if candle_ms > detected_ms else current_exit
                if side == "LONG":
                    hit_stop = stop > 0 and low <= stop
                    hit_target = target > 0 and high >= target
                else:
                    hit_stop = stop > 0 and high >= stop
                    hit_target = target > 0 and low <= target
                if hit_stop and hit_target:
                    exit_price, exit_reason = stop, "AMBIGUOUS_BAR_SL_FIRST"
                elif hit_stop:
                    exit_price, exit_reason = stop, "STOP_LOSS"
                elif hit_target:
                    exit_price, exit_reason = target, "TAKE_PROFIT"
                else:
                    updates += 1
                    continue
                points = (exit_price - entry) if side == "LONG" else (entry - exit_price)
                risk = abs(entry - stop)
                r_mult = points / risk if risk > 1e-12 else 0.0
                volume = _float(row.get("shadow_volume"), 0.01)
                currency: Optional[float] = None
                try:
                    currency = _float(client.get_profit_calculation(symbol, BUY if side == "LONG" else SELL, volume, entry, exit_price))
                except Exception:
                    currency = None
                opened = datetime.fromisoformat(str(row.get("shadow_open_utc") or row["detected_utc"]))
                duration = max(0.0, (datetime.now(timezone.utc) - opened).total_seconds())
                con.execute(
                    """UPDATE trade_episodes SET updated_utc=?,shadow_status='CLOSED',shadow_exit_price=?,
                       shadow_close_utc=?,shadow_exit_reason=?,shadow_profit_points=?,shadow_profit_currency=?,
                       shadow_r_multiple=?,shadow_duration_sec=? WHERE episode_id=?""",
                    (now_iso, exit_price, now_iso, exit_reason, points, currency, r_mult, duration, episode_id),
                )
                close_events.append((episode_id, str(row.get("strategy") or ""), exit_reason, points, r_mult))
                updates += 1
            con.commit()
        for episode_id, strategy, exit_reason, points, r_mult in close_events:
            self._event(
                "SHADOW_CLOSE", {"strategy": strategy, "symbol": symbol, "exit_reason": exit_reason,
                                 "profit_points": points, "r_multiple": r_mult},
                episode_id=episode_id, decision="CLOSED", reason=exit_reason,
            )
        return updates

    def begin_order_intent(self, episode_id: str, plan: Any, *, strategy: str, timeframe: str,
                           expected_comment: str = "", settings: Optional[Mapping[str, Any]] = None,
                           algorithms: Optional[Sequence[Mapping[str, Any]]] = None) -> str:
        now = utc_now()
        key = str(getattr(plan, "signal_key", ""))
        intent_id = "OI-" + uuid.uuid4().hex[:20].upper()
        safe_settings = _safe_settings(settings or {})
        algorithm_rows = list(algorithms or [])
        with self.analytics._lock, self.analytics.connection() as con:
            con.execute(
                """INSERT INTO order_intents(intent_id,episode_id,idempotency_key,created_utc,updated_utc,
                   strategy,symbol,timeframe,side,volume,expected_price,sl,tp,expected_comment,state,
                   broker_order,broker_position,status_message,raw_result_json,settings_hash,settings_json,
                   algorithms_hash,algorithms_json)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (intent_id, episode_id, key, now, now, strategy, str(plan.symbol), timeframe, str(plan.side),
                 _float(plan.volume), _float(plan.price), _float(plan.stop), _float(plan.target), expected_comment,
                 "PLANNED", None, None, "", "{}", _hash(safe_settings), _json(safe_settings),
                 _hash(algorithm_rows), _json(algorithm_rows)),
            )
            con.execute(
                "UPDATE trade_episodes SET updated_utc=?,real_status='PLANNED',real_expected_price=? WHERE episode_id=?",
                (now, _float(plan.price), episode_id),
            )
            con.commit()
        self._event("ORDER_INTENT", {"strategy": strategy, "symbol": str(plan.symbol), "timeframe": timeframe,
                    "side": str(plan.side), "intent_id": intent_id, "idempotency_key": key},
                    episode_id=episode_id, decision="PLANNED", reason="Local order intent persisted before broker command")
        return intent_id

    def complete_order_intent(self, intent_id: str, result: Any) -> None:
        now = utc_now()
        accepted = bool(getattr(result, "accepted", False))
        order = getattr(result, "order", None)
        state = "ACCEPTED" if accepted else str(getattr(result, "status", "REJECTED") or "REJECTED").upper()
        message = str(getattr(result, "message", "") or "")
        with self.analytics._lock, self.analytics.connection() as con:
            row = con.execute("SELECT * FROM order_intents WHERE intent_id=?", (intent_id,)).fetchone()
            if not row:
                return
            episode_id = str(row["episode_id"] or "")
            con.execute(
                "UPDATE order_intents SET updated_utc=?,state=?,broker_order=?,status_message=?,raw_result_json=? WHERE intent_id=?",
                (now, state, order, message, _json({"accepted": accepted, "order": order, "status": state, "message": message}), intent_id),
            )
            con.execute(
                "UPDATE trade_episodes SET updated_utc=?,real_status=?,real_order=?,real_open_utc=? WHERE episode_id=?",
                (now, state, order, now if accepted else "", episode_id),
            )
            con.commit()
        self._event("ORDER_RESULT", {"intent_id": intent_id, "order": order, "status": state},
                    episode_id=episode_id, decision=state, reason=message)

    def record_unplanned_result(self, episode_id: str, result: Any, *, strategy: str,
                                timeframe: str, settings: Optional[Mapping[str, Any]] = None,
                                algorithms: Optional[Sequence[Mapping[str, Any]]] = None) -> None:
        plan = getattr(result, "plan", None)
        if plan is None:
            return
        intent = self.begin_order_intent(
            episode_id, plan, strategy=strategy, timeframe=timeframe,
            settings=settings, algorithms=algorithms,
        )
        self.complete_order_intent(intent, result)

    def mark_real_skipped(self, episode_id: str, status: str, reason: str) -> None:
        if not episode_id:
            return
        with self.analytics._lock, self.analytics.connection() as con:
            con.execute(
                "UPDATE trade_episodes SET updated_utc=?,real_status=?,real_exit_reason=? WHERE episode_id=?",
                (utc_now(), str(status), str(reason), episode_id),
            )
            con.commit()
        self._event("REAL_PATH_SKIPPED", {"status": status}, episode_id=episode_id,
                    decision=str(status), reason=str(reason))

    def latest_episode_id(self, strategy: str, symbol: str) -> str:
        with self.analytics._lock, self.analytics.connection() as con:
            row = con.execute(
                "SELECT episode_id FROM trade_episodes WHERE UPPER(strategy)=UPPER(?) AND UPPER(symbol)=UPPER(?) ORDER BY detected_utc DESC LIMIT 1",
                (strategy, symbol),
            ).fetchone()
        return str(row[0]) if row else ""

    def _update_episode_from_broker(self, con: Any, episode_id: str, intent: Mapping[str, Any],
                                    trade: Mapping[str, Any], closed: bool) -> None:
        side = str(intent.get("side") or _side_from_cmd(trade.get("cmd"))).upper()
        expected = _float(intent.get("expected_price"))
        fill = _float(trade.get("open_price"))
        slippage = (fill - expected) if side == "LONG" else (expected - fill)
        open_ms = _int(trade.get("open_time")); close_ms = _int(trade.get("close_time"))
        close_price = _float(trade.get("close_price"))
        sl = _float(trade.get("sl")); tp = _float(trade.get("tp"))
        reason = ""
        if closed:
            tolerance = max(1e-9, abs(close_price) * 1e-6)
            if sl and abs(close_price - sl) <= tolerance:
                reason = "STOP_LOSS"
            elif tp and abs(close_price - tp) <= tolerance:
                reason = "TAKE_PROFIT"
            else:
                reason = str(trade.get("comment") or "BROKER_CLOSED")
        profit = _float(trade.get("profit")) + _float(trade.get("commission")) + _float(trade.get("storage"))
        duration = (close_ms - open_ms) / 1000.0 if close_ms > open_ms > 0 else 0.0
        con.execute(
            """UPDATE trade_episodes SET updated_utc=?,real_status=?,real_position=?,real_fill_price=?,
               real_slippage=?,real_open_utc=?,real_close_utc=?,real_close_price=?,real_exit_reason=?,
               real_profit=?,real_duration_sec=? WHERE episode_id=?""",
            (utc_now(), "CLOSED" if closed else "OPEN", _int(trade.get("position") or trade.get("order")),
             fill, slippage,
             datetime.fromtimestamp(open_ms / 1000.0, timezone.utc).isoformat() if open_ms else "",
             datetime.fromtimestamp(close_ms / 1000.0, timezone.utc).isoformat() if close_ms else "",
             close_price, reason, profit if closed else None, duration, episode_id),
        )

    def reconcile(
        self,
        client: Any,
        *,
        history_days: int = 90,
        grace_sec: float = 20.0,
        start_ms: Optional[int] = None,
        end_ms: Optional[int] = None,
        dashboard_terminal_only: bool = True,
    ) -> Dict[str, Any]:
        run_id = "RC-" + uuid.uuid4().hex[:18].upper()
        now = datetime.now(timezone.utc)
        open_rows = list(client.get_trades(True) or [])
        start = int(start_ms) if start_ms is not None else int(
            (now - timedelta(days=max(1, int(history_days)))).timestamp() * 1000
        )
        end = int(end_ms) if end_ms is not None else 0
        history_rows = list(client.get_trades_history(start, end) or [])
        # Keep the realized-P/L dashboard independent from local intent matching.
        # Reconciliation remains forensic, while broker history is the authority
        # for closed MARK 2 trades displayed to the operator.
        try:
            synced_broker_trades = int(
                self.analytics.upsert_broker_trades(
                    history_rows, robot_only=bool(dashboard_terminal_only),
                )
            )
        except Exception:
            synced_broker_trades = 0
        broker_open = [dict(r) for r in open_rows if _is_robot_trade(r)]
        broker_history = [dict(r) for r in history_rows if _is_robot_trade(r)]
        all_broker = [(r, False) for r in broker_open] + [(r, True) for r in broker_history]
        issues: List[Dict[str, Any]] = []
        matched = 0
        with self.analytics._lock, self.analytics.connection() as con:
            all_intents = [dict(r) for r in con.execute("SELECT * FROM order_intents ORDER BY created_utc").fetchall()]
            if start_ms is not None or end_ms is not None:
                start_iso = datetime.fromtimestamp(start / 1000.0, timezone.utc).isoformat()
                end_iso = datetime.fromtimestamp(end / 1000.0, timezone.utc).isoformat() if end > 0 else ""
                open_ids: set[int] = set()
                for trade in broker_open:
                    open_ids.update(_trade_ids(trade))
                intents = []
                for intent in all_intents:
                    created = str(intent.get("created_utc") or "")
                    in_period = created >= start_iso and (not end_iso or created < end_iso)
                    linked_open = bool(_intent_broker_ids(intent).intersection(open_ids))
                    if in_period or linked_open:
                        intents.append(intent)
            else:
                intents = all_intents
            all_broker = _coalesce_closed_fills(all_broker, intents)
            used: set[Tuple[int, bool]] = set()
            for intent in intents:
                order = _int(intent.get("broker_order"))
                intent_ids = _intent_broker_ids(intent)
                state = str(intent.get("state") or "").upper()
                try:
                    age = (now - datetime.fromisoformat(str(intent.get("updated_utc")))).total_seconds()
                except Exception:
                    age = grace_sec + 1
                if state == "PLANNED" and age >= grace_sec:
                    issues.append({"severity": "CRITICAL", "issue_type": "LOST_ORDER_ACK",
                                   "intent_id": intent["intent_id"], "episode_id": intent.get("episode_id"),
                                   "symbol": intent.get("symbol"), "strategy": intent.get("strategy"),
                                   "message": f"Order intent has no broker acknowledgement after {age:.0f}s",
                                   "payload": {"intent": intent, "age_sec": age,
                                               "operator_action": "Reconcile broker positions before retrying"}})
                    continue
                if not intent_ids or state not in ("ACCEPTED", "OPEN", "CLOSED"):
                    continue
                candidates: List[Tuple[int, Dict[str, Any], bool]] = []
                for idx, (trade, closed) in enumerate(all_broker):
                    if intent_ids.intersection(_trade_ids(trade)):
                        candidates.append((idx, trade, closed))

                # Fast-close fallback.  xAPI can acknowledge an entry with one
                # numeric order id, create a different position id, and later
                # expose a closed-history row whose order/order2 ids are different
                # again.  If the position opened and closed before the first
                # reconciliation pass, MARK never had a chance to persist the
                # broker_position.  In that case ID-only matching creates a false
                # LOST_ORDER and freezes GRK even though the trade is present in
                # broker history.  Recover only from a strong, unique signature;
                # ambiguity stays fail-closed.
                if not candidates:
                    try:
                        created_dt = datetime.fromisoformat(str(intent.get("created_utc") or ""))
                        if created_dt.tzinfo is None:
                            created_dt = created_dt.replace(tzinfo=timezone.utc)
                        created_ms = int(created_dt.timestamp() * 1000)
                    except Exception:
                        created_ms = 0
                    expected_symbol = str(intent.get("symbol") or "").upper()
                    expected_side = str(intent.get("side") or "").upper()
                    expected_volume = _float(intent.get("volume"))
                    expected_strategy = str(intent.get("strategy") or "").upper()
                    expected_comment = str(intent.get("expected_comment") or "").strip().upper()
                    signature_candidates: List[Tuple[int, Dict[str, Any], bool]] = []
                    for idx, (trade, closed) in enumerate(all_broker):
                        if (idx, closed) in used:
                            continue
                        if str(trade.get("symbol") or "").upper() != expected_symbol:
                            continue
                        if _side_from_cmd(trade.get("cmd")) != expected_side:
                            continue
                        if abs(_float(trade.get("volume")) - expected_volume) > 1e-8:
                            continue
                        trade_strategy = _strategy_from_comment(trade.get("customComment"))
                        if expected_strategy and trade_strategy != expected_strategy:
                            continue
                        broker_comment = str(trade.get("customComment") or "").strip().upper()
                        if expected_comment and not broker_comment.startswith(expected_comment):
                            continue
                        open_ms = _int(trade.get("open_time"))
                        # tradeTransaction/open timestamps normally differ by
                        # milliseconds.  Two minutes is intentionally generous for
                        # transport/clock jitter but still narrow enough to avoid
                        # pairing unrelated same-size strategy trades.
                        if created_ms > 0 and open_ms > 0 and abs(open_ms - created_ms) > 120_000:
                            continue
                        signature_candidates.append((idx, trade, closed))
                    if len(signature_candidates) == 1:
                        candidates = signature_candidates
                if len(candidates) == 1:
                    idx, trade, closed = candidates[0]
                    used.add((idx, closed))
                    matched += 1
                    self._update_episode_from_broker(con, str(intent.get("episode_id") or ""), intent, trade, closed)
                    con.execute("UPDATE order_intents SET updated_utc=?,state=?,broker_position=? WHERE intent_id=?",
                                (utc_now(), "CLOSED" if closed else "OPEN", _int(trade.get("position") or trade.get("order")), intent["intent_id"]))
                    mismatches = []
                    if str(intent.get("symbol") or "").upper() != str(trade.get("symbol") or "").upper():
                        mismatches.append("symbol")
                    if str(intent.get("side") or "").upper() != _side_from_cmd(trade.get("cmd")):
                        mismatches.append("side")
                    if abs(_float(intent.get("volume")) - _float(trade.get("volume"))) > 1e-8:
                        mismatches.append("volume")
                    if mismatches:
                        issues.append({"severity": "HIGH", "issue_type": "POSITION_FIELD_MISMATCH",
                                       "intent_id": intent["intent_id"], "episode_id": intent.get("episode_id"),
                                       "broker_order": order, "symbol": trade.get("symbol"),
                                       "strategy": _strategy_from_comment(trade.get("customComment")),
                                       "message": "Broker/local mismatch: " + ", ".join(mismatches),
                                       "payload": {"intent": intent, "broker": trade}})
                elif len(candidates) > 1:
                    issues.append({"severity": "CRITICAL", "issue_type": "DUPLICATE_BROKER_ORDER",
                                   "intent_id": intent["intent_id"], "episode_id": intent.get("episode_id"),
                                   "broker_order": order, "symbol": intent.get("symbol"),
                                   "strategy": intent.get("strategy"),
                                   "message": f"Broker order {order} matched {len(candidates)} records",
                                   "payload": {"matches": [c[1] for c in candidates]}})
                else:
                    if age >= grace_sec:
                        issues.append({"severity": "CRITICAL", "issue_type": "LOST_ORDER",
                                       "intent_id": intent["intent_id"], "episode_id": intent.get("episode_id"),
                                       "broker_order": order, "symbol": intent.get("symbol"),
                                       "strategy": intent.get("strategy"),
                                       "message": f"Accepted local order {order} absent from broker open/history after {age:.0f}s",
                                       "payload": {"intent": intent, "age_sec": age}})

            # Duplicate detection runs after broker matching.  This matters for
            # existing databases: an intent that was falsely left OPEN by an older
            # reconciliation build can be healed to CLOSED in this same run and must
            # not keep GRK frozen for another reconciliation interval.
            scoped_ids = {str(i.get("intent_id") or "") for i in intents}
            refreshed = [dict(r) for r in con.execute("SELECT * FROM order_intents ORDER BY created_utc").fetchall()
                         if str(r["intent_id"] or "") in scoped_ids]
            by_key: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for intent in refreshed:
                by_key[str(intent.get("idempotency_key") or "")].append(intent)
            for key, rows in by_key.items():
                active = [r for r in rows if str(r.get("state")).upper() in ("PLANNED", "ACCEPTED", "OPEN")]
                if key and len(active) > 1:
                    issues.append({"severity": "CRITICAL", "issue_type": "DUPLICATE_LOCAL_INTENT",
                                   "intent_id": str(active[-1].get("intent_id") or ""),
                                   "episode_id": str(active[-1].get("episode_id") or ""),
                                   "message": f"{len(active)} active local intents share idempotency key {key}",
                                   "payload": {"intent_ids": [r.get("intent_id") for r in active]}})

            known_orders: set[int] = set()
            for intent in intents:
                known_orders.update(_intent_broker_ids(intent))
            signature_count: Counter[Tuple[Any, ...]] = Counter()
            for idx, (trade, closed) in enumerate(all_broker):
                signature = (str(trade.get("symbol") or "").upper(), _side_from_cmd(trade.get("cmd")),
                             round(_float(trade.get("volume")), 8), _int(trade.get("open_time")),
                             str(trade.get("customComment") or ""))
                signature_count[signature] += 1
                # A broker record consumed by exact-ID or strong-signature
                # reconciliation is tracked even if none of its current history
                # identifiers existed in the original local intent.
                if (idx, closed) in used:
                    continue
                ids = _trade_ids(trade)
                if not ids.intersection(known_orders):
                    issues.append({"severity": "HIGH", "issue_type": "UNTRACKED_BROKER_POSITION" if not closed else "UNTRACKED_BROKER_TRADE",
                                   "broker_order": next(iter(ids), 0), "symbol": trade.get("symbol"),
                                   "strategy": _strategy_from_comment(trade.get("customComment")),
                                   "message": "MARK 2 broker record has no local order intent",
                                   "payload": {"broker": trade, "closed": closed}})
            for signature, count in signature_count.items():
                if count > 1:
                    issues.append({"severity": "CRITICAL", "issue_type": "DUPLICATE_POSITION_SIGNATURE",
                                   "symbol": signature[0], "strategy": _strategy_from_comment(signature[4]),
                                   "message": f"{count} broker records share the same opening signature",
                                   "payload": {"signature": signature, "count": count}})
            summary = {
                "run_id": run_id, "utc": now.isoformat(), "local_intents": len(intents),
                "broker_open": len(broker_open), "broker_history": len(broker_history),
                "synced_broker_trades": synced_broker_trades,
                "matched": matched, "issues": len(issues),
                "critical": sum(1 for i in issues if i["severity"] == "CRITICAL"),
                "high": sum(1 for i in issues if i["severity"] == "HIGH"),
                "period_start_ms": start, "period_end_ms_exclusive": end,
                "terminal_only": bool(dashboard_terminal_only),
            }
            con.execute(
                "INSERT INTO reconciliation_runs(run_id,utc,local_intents,broker_open,broker_history,matched,issues,summary_json) VALUES(?,?,?,?,?,?,?,?)",
                (run_id, now.isoformat(), len(intents), len(broker_open), len(broker_history), matched, len(issues), _json(summary)),
            )
            for issue in issues:
                con.execute(
                    """INSERT INTO reconciliation_issues(run_id,utc,severity,issue_type,episode_id,intent_id,
                       broker_order,symbol,strategy,message,payload_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (run_id, now.isoformat(), issue.get("severity"), issue.get("issue_type"), issue.get("episode_id"),
                     issue.get("intent_id"), issue.get("broker_order"), issue.get("symbol"), issue.get("strategy"),
                     issue.get("message"), _json(issue.get("payload", {}))),
                )
            con.commit()
        self._event("POSITION_RECONCILIATION", summary, decision="OK" if not issues else "ISSUES",
                    reason=f"Matched {matched}; issues {len(issues)}")
        for issue in issues:
            self._event("ORDER_ANOMALY", issue, episode_id=str(issue.get("episode_id") or ""),
                        decision=str(issue.get("issue_type") or ""), reason=str(issue.get("message") or ""))
        return summary

    @staticmethod
    def _period_clause(column: str, start_utc: Optional[str], end_utc: Optional[str]) -> tuple[str, List[Any]]:
        clause = ""
        args: List[Any] = []
        if start_utc:
            clause += f" AND {column} >= ?"
            args.append(start_utc)
        if end_utc:
            clause += f" AND {column} < ?"
            args.append(end_utc)
        return clause, args

    def recent_episodes(
        self, limit: int = 250, *, start_utc: Optional[str] = None, end_utc: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clause, args = self._period_clause("detected_utc", start_utc, end_utc)
        args.append(max(1, int(limit)))
        with self.analytics._lock, self.analytics.connection() as con:
            rows = con.execute(
                f"SELECT * FROM trade_episodes WHERE 1=1{clause} ORDER BY detected_utc DESC LIMIT ?",
                args,
            ).fetchall()
        return [dict(r) for r in rows]

    def blocked_signals(
        self, limit: int = 250, *, start_utc: Optional[str] = None, end_utc: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clause, args = self._period_clause("detected_utc", start_utc, end_utc)
        args.append(max(1, int(limit)))
        with self.analytics._lock, self.analytics.connection() as con:
            rows = con.execute(
                f"""SELECT * FROM trade_episodes
                   WHERE (pie_decision='BLOCK' OR global_risk_decision='BLOCK'){clause}
                   ORDER BY detected_utc DESC LIMIT ?""",
                args,
            ).fetchall()
        return [dict(r) for r in rows]

    def reconciliation_issues(
        self, limit: int = 250, *, start_utc: Optional[str] = None, end_utc: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clause, args = self._period_clause("utc", start_utc, end_utc)
        args.append(max(1, int(limit)))
        with self.analytics._lock, self.analytics.connection() as con:
            rows = con.execute(
                f"SELECT * FROM reconciliation_issues WHERE 1=1{clause} ORDER BY id DESC LIMIT ?",
                args,
            ).fetchall()
        return [dict(r) for r in rows]

    def latest_reconciliation(
        self, *, start_utc: Optional[str] = None, end_utc: Optional[str] = None,
    ) -> Dict[str, Any]:
        clause, args = self._period_clause("utc", start_utc, end_utc)
        with self.analytics._lock, self.analytics.connection() as con:
            row = con.execute(
                f"SELECT * FROM reconciliation_runs WHERE 1=1{clause} ORDER BY utc DESC LIMIT 1",
                args,
            ).fetchone()
        return dict(row) if row else {}

    def episode_replay(self, episode_id: str) -> Dict[str, Any]:
        with self.analytics._lock, self.analytics.connection() as con:
            episode = con.execute("SELECT * FROM trade_episodes WHERE episode_id=?", (episode_id,)).fetchone()
            quotes = con.execute("SELECT * FROM episode_quotes WHERE episode_id=? ORDER BY observed_ms", (episode_id,)).fetchall()
            # Do not require SQLite's optional JSON1 extension in the packaged
            # Windows runtime. LIKE narrows the candidates; Python verifies JSON.
            candidates = con.execute(
                "SELECT * FROM events WHERE payload_json LIKE ? ORDER BY id", (f'%{episode_id}%',)
            ).fetchall()
        events = []
        for raw in candidates:
            row = dict(raw)
            try:
                payload = json.loads(str(row.get("payload_json") or "{}"))
            except Exception:
                continue
            if str(payload.get("episode_id") or "") == str(episode_id):
                events.append(row)
        return {"episode": dict(episode) if episode else {}, "quotes": [dict(r) for r in quotes], "events": events}

    def dashboard(
        self,
        *,
        start_utc: Optional[str] = None,
        end_utc: Optional[str] = None,
        start_ms: Optional[int] = None,
        end_ms: Optional[int] = None,
        terminal_only: bool = True,
    ) -> Dict[str, Any]:
        episodes = self.recent_episodes(5000, start_utc=start_utc, end_utc=end_utc)
        shadow_closed = [r for r in episodes if r.get("shadow_status") == "CLOSED"]
        episode_real_closed = [r for r in episodes if r.get("real_status") == "CLOSED"]

        # Realized broker history is primary.  Closed forensic episodes are a
        # fallback for the short interval before the next history sync.  Matching
        # broker/episode identifiers are removed to prevent double counting.
        try:
            broker_closed = list(self.analytics.closed_broker_trades(
                5000, start_ms=start_ms, end_ms=end_ms, terminal_only=terminal_only,
            ))
        except Exception:
            broker_closed = []
        broker_ids: set[int] = set()
        for row in broker_closed:
            for key in ("position", "order_no", "order2"):
                value = _int(row.get(key), 0)
                if value > 0:
                    broker_ids.add(value)
        episode_fallback: List[Dict[str, Any]] = []
        duplicates_avoided = 0
        for row in episode_real_closed:
            episode_ids = {
                value for value in (
                    _int(row.get("real_order"), 0),
                    _int(row.get("real_position"), 0),
                ) if value > 0
            }
            if episode_ids and episode_ids.intersection(broker_ids):
                duplicates_avoided += 1
                continue
            episode_fallback.append(row)
        unified_real = [
            {
                "strategy": str(row.get("strategy") or "UNKNOWN"),
                "profit": _float(row.get("net_profit")),
                "source": "BROKER_HISTORY",
            }
            for row in broker_closed
        ] + [
            {
                "strategy": str(row.get("strategy") or "UNKNOWN"),
                "profit": _float(row.get("real_profit")),
                "source": "EPISODE_FALLBACK",
            }
            for row in episode_fallback
        ]

        outcome = Counter()
        for row in unified_real:
            pnl = _float(row.get("profit"))
            outcome["WIN" if pnl > 0 else "LOSS" if pnl < 0 else "FLAT"] += 1
        shadow_outcome = Counter()
        for row in shadow_closed:
            pnl = row.get("shadow_profit_currency")
            value = _float(pnl if pnl is not None else row.get("shadow_r_multiple"))
            shadow_outcome["WIN" if value > 0 else "LOSS" if value < 0 else "FLAT"] += 1
        pnl_by_strategy: Dict[str, float] = defaultdict(float)
        for row in unified_real:
            pnl_by_strategy[str(row.get("strategy") or "UNKNOWN")] += _float(row.get("profit"))
        shadow_r_by_strategy: Dict[str, float] = defaultdict(float)
        shadow_currency_by_strategy: Dict[str, float] = defaultdict(float)
        shadow_currency_count = 0
        for row in shadow_closed:
            strategy = str(row.get("strategy") or "UNKNOWN")
            shadow_r_by_strategy[strategy] += _float(row.get("shadow_r_multiple"))
            if row.get("shadow_profit_currency") is not None:
                shadow_currency_by_strategy[strategy] += _float(row.get("shadow_profit_currency"))
                shadow_currency_count += 1
        blocked = Counter(str(r.get("pie_reason") or "Portfolio guard") for r in episodes if r.get("pie_decision") == "BLOCK")
        risk_blocked = Counter(str(r.get("global_risk_reason") or "Global risk guard") for r in episodes if r.get("global_risk_decision") == "BLOCK")
        source_parts = []
        if broker_closed:
            source_parts.append("BROKER_HISTORY")
        if episode_fallback:
            source_parts.append("EPISODE_FALLBACK")
        return {
            "episodes": len(episodes), "open_shadow": sum(r.get("shadow_status") == "OPEN" for r in episodes),
            "closed_shadow": len(shadow_closed), "closed_real": len(unified_real),
            "real_net_profit": sum(_float(r.get("profit")) for r in unified_real),
            "shadow_net_profit": sum(_float(r.get("shadow_profit_currency")) for r in shadow_closed if r.get("shadow_profit_currency") is not None),
            "shadow_net_r": sum(_float(r.get("shadow_r_multiple")) for r in shadow_closed),
            "real_outcomes": dict(outcome), "shadow_outcomes": dict(shadow_outcome),
            "pnl_by_strategy": dict(sorted(pnl_by_strategy.items())),
            "shadow_r_by_strategy": dict(sorted(shadow_r_by_strategy.items())),
            "shadow_currency_by_strategy": dict(sorted(shadow_currency_by_strategy.items())),
            "shadow_currency_coverage": shadow_currency_count,
            "broker_history_closed": len(broker_closed),
            "episode_real_closed": len(episode_real_closed),
            "episode_real_fallback": len(episode_fallback),
            "real_duplicates_avoided": duplicates_avoided,
            "real_data_source": "+".join(source_parts) if source_parts else "NO_CLOSED_REAL_DATA",
            "last_broker_sync_utc": max((str(r.get("synced_utc") or "") for r in broker_closed), default=""),
            "blocked_reasons": [{"reason": k, "count": v} for k, v in blocked.most_common(12)],
            "risk_blocked_reasons": [{"reason": k, "count": v} for k, v in risk_blocked.most_common(12)],
            # A reconciliation run is performed now *for* the selected history
            # period, so its own UTC timestamp must not be filtered by that past
            # trade period.
            "latest_reconciliation": self.latest_reconciliation(),
            "period_start_utc": start_utc, "period_end_utc_exclusive": end_utc,
            "terminal_only": bool(terminal_only),
        }
