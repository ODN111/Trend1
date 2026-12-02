from __future__ import annotations

"""Structured trading telemetry and detailed report export for Trading Lab v8.

The immutable JSONL execution journal remains the fast local safety log.  This module
adds a SQLite analytics store for decisions, executions and broker reconciliation.
Reports are exported as a ZIP containing HTML + CSV + JSON so they are both human
readable and easy to feed back into Research Lab / ChatGPT later.
"""

import csv
import html
import json
import math
import os
import sqlite3
import tempfile
import threading
import time
import zipfile
from contextlib import contextmanager
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from excel_report import Column, Sheet, json_value, write_workbook

APP_DIR = Path(os.getenv("APPDATA", Path.home())) / "TechnoInvestSMC"
ANALYTICS_DB = APP_DIR / "analytics_v8.sqlite3"
REPORT_DIR = APP_DIR / "reports"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    except Exception:
        return json.dumps({"repr": repr(value)}, ensure_ascii=False)


def _strategy_from_comment(comment: str) -> str:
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


def _robot_trade(row: Mapping[str, Any]) -> bool:
    return _strategy_from_comment(str(row.get("customComment") or "")) != "EXTERNAL"


def _side(cmd: Any) -> str:
    try:
        return "LONG" if int(cmd) == 0 else "SHORT" if int(cmd) == 1 else str(cmd)
    except Exception:
        return str(cmd)


def _ms_to_iso(value: Any) -> str:
    try:
        n = int(value or 0)
        if n <= 0:
            return ""
        return datetime.fromtimestamp(n / 1000.0, timezone.utc).isoformat()
    except Exception:
        return ""


class AnalyticsJournal:
    def __init__(self, db_path: Path | str = ANALYTICS_DB, *, account_id: str = "MAIN"):
        self.db_path = Path(db_path)
        self.account_id = str(account_id or "MAIN").upper()
        self._lock = threading.RLock()
        self._dedupe: Dict[str, float] = {}
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self):
        con = sqlite3.connect(str(self.db_path), timeout=8)
        con.row_factory = sqlite3.Row
        return con

    @contextmanager
    def connection(self):
        """Transactional SQLite context that always closes the connection."""
        con = self._connect()
        try:
            with con:
                yield con
        finally:
            con.close()

    def _init_db(self):
        with self._lock, self.connection() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=NORMAL")
            con.execute(
                """CREATE TABLE IF NOT EXISTS events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id TEXT NOT NULL DEFAULT 'MAIN',
                    utc TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    mode TEXT,
                    strategy TEXT,
                    symbol TEXT,
                    timeframe TEXT,
                    side TEXT,
                    quality REAL,
                    regime TEXT,
                    decision TEXT,
                    reason TEXT,
                    payload_json TEXT NOT NULL
                )"""
            )
            con.execute("CREATE INDEX IF NOT EXISTS idx_events_utc ON events(utc)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_events_symbol ON events(symbol)")
            con.execute(
                """CREATE TABLE IF NOT EXISTS broker_trades(
                    trade_key TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL DEFAULT 'MAIN',
                    strategy TEXT,
                    symbol TEXT,
                    side TEXT,
                    volume REAL,
                    open_time_ms INTEGER,
                    close_time_ms INTEGER,
                    open_time TEXT,
                    close_time TEXT,
                    open_price REAL,
                    close_price REAL,
                    profit REAL,
                    commission REAL,
                    storage REAL,
                    net_profit REAL,
                    position INTEGER,
                    order_no INTEGER,
                    order2 INTEGER,
                    sl REAL,
                    tp REAL,
                    custom_comment TEXT,
                    comment TEXT,
                    raw_json TEXT NOT NULL,
                    synced_utc TEXT NOT NULL
                )"""
            )
            con.execute("CREATE INDEX IF NOT EXISTS idx_broker_close ON broker_trades(close_time_ms)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_broker_strategy ON broker_trades(strategy)")
            # Upgrade existing v8 databases in place. Secondary account DBs existed
            # before account_id was a first-class report field.
            for table in ("events", "broker_trades"):
                cols = {str(r[1]) for r in con.execute(f"PRAGMA table_info({table})").fetchall()}
                if "account_id" not in cols:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN account_id TEXT")
                con.execute(f"UPDATE {table} SET account_id=? WHERE account_id IS NULL OR account_id=''", (self.account_id,))
            con.commit()

    def record_event(
        self,
        event_type: str,
        payload: Optional[Mapping[str, Any]] = None,
        *,
        mode: str = "",
        strategy: str = "",
        symbol: str = "",
        timeframe: str = "",
        side: str = "",
        quality: Optional[float] = None,
        regime: str = "",
        decision: str = "",
        reason: str = "",
        dedupe_key: Optional[str] = None,
        min_interval_sec: float = 0.0,
    ) -> bool:
        if dedupe_key and min_interval_sec > 0:
            now_mono = time.monotonic()
            with self._lock:
                last = self._dedupe.get(dedupe_key, 0.0)
                if now_mono - last < min_interval_sec:
                    return False
                self._dedupe[dedupe_key] = now_mono
        row = dict(payload or {})
        with self._lock, self.connection() as con:
            con.execute(
                "INSERT INTO events(account_id,utc,event_type,mode,strategy,symbol,timeframe,side,quality,regime,decision,reason,payload_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.account_id, utc_now(), str(event_type), str(mode), str(strategy), str(symbol), str(timeframe), str(side),
                 None if quality is None else float(quality), str(regime), str(decision), str(reason), _json(row)),
            )
            con.commit()
        return True

    def record_execution_record(self, record: Mapping[str, Any]) -> None:
        self.record_event(
            "EXECUTION",
            record,
            mode=str(record.get("mode") or ""),
            strategy=str(record.get("strategy") or ""),
            symbol=str(record.get("symbol") or ""),
            side=str(record.get("side") or ""),
            quality=record.get("quality"),
            decision="ACCEPTED" if bool(record.get("accepted")) else str(record.get("status") or "REJECTED"),
            reason=str(record.get("message") or ""),
        )

    def upsert_broker_trades(self, rows: Iterable[Mapping[str, Any]], *, robot_only: bool = True) -> int:
        count = 0
        with self._lock, self.connection() as con:
            for t in rows or []:
                if robot_only and not _robot_trade(t):
                    continue
                try:
                    position = int(t.get("position") or 0)
                except Exception:
                    position = 0
                try:
                    order_no = int(t.get("order") or 0)
                except Exception:
                    order_no = 0
                try:
                    order2 = int(t.get("order2") or 0)
                except Exception:
                    order2 = 0
                try:
                    close_ms = int(t.get("close_time") or 0)
                except Exception:
                    close_ms = 0
                key = f"{self.account_id}|{position}|{order_no}|{order2}|{close_ms}"
                profit = float(t.get("profit", 0) or 0)
                commission = float(t.get("commission", 0) or 0)
                storage = float(t.get("storage", 0) or 0)
                strategy = _strategy_from_comment(str(t.get("customComment") or ""))
                con.execute(
                    """INSERT OR REPLACE INTO broker_trades(
                       trade_key,account_id,strategy,symbol,side,volume,open_time_ms,close_time_ms,open_time,close_time,
                       open_price,close_price,profit,commission,storage,net_profit,position,order_no,order2,sl,tp,
                       custom_comment,comment,raw_json,synced_utc)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        key, self.account_id, strategy, str(t.get("symbol") or ""), _side(t.get("cmd")), float(t.get("volume", 0) or 0),
                        int(t.get("open_time") or 0), close_ms, _ms_to_iso(t.get("open_time")), _ms_to_iso(close_ms),
                        float(t.get("open_price", 0) or 0), float(t.get("close_price", 0) or 0), profit, commission,
                        storage, profit + commission + storage, position, order_no, order2,
                        float(t.get("sl", 0) or 0), float(t.get("tp", 0) or 0),
                        str(t.get("customComment") or ""), str(t.get("comment") or ""), _json(dict(t)), utc_now(),
                    ),
                )
                count += 1
            con.commit()
        return count

    def sync_broker_history(self, client: Any, days: int = 90, *, robot_only: bool = True) -> int:
        start = int((datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))).timestamp() * 1000)
        rows = client.get_trades_history(start, 0)
        count = self.upsert_broker_trades(rows, robot_only=robot_only)
        self.record_event("BROKER_SYNC", {"days": int(days), "rows": count, "robot_only": bool(robot_only)}, decision="OK")
        return count

    def recent_events(self, limit: int = 250) -> List[Dict[str, Any]]:
        with self._lock, self.connection() as con:
            rows = con.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (max(1, int(limit)),)).fetchall()
        return [dict(r) for r in rows]

    def _broker_rows(self, start_utc: Optional[str] = None, end_utc: Optional[str] = None) -> List[Dict[str, Any]]:
        q = "SELECT * FROM broker_trades WHERE 1=1"
        args: List[Any] = []
        if start_utc:
            q += " AND close_time >= ?"
            args.append(start_utc)
        if end_utc:
            q += " AND close_time <= ?"
            args.append(end_utc)
        q += " ORDER BY close_time_ms, trade_key"
        with self._lock, self.connection() as con:
            rows = con.execute(q, args).fetchall()
        return [dict(r) for r in rows]

    def closed_broker_trades(
        self,
        limit: int = 5000,
        *,
        start_ms: Optional[int] = None,
        end_ms: Optional[int] = None,
        terminal_only: bool = True,
    ) -> List[Dict[str, Any]]:
        """Return broker-confirmed closed trades for the selected UTC period.

        Broker history is authoritative for realized P/L.  It stays independent
        from forensic episode matching so a recovery order or an older robot
        trade cannot disappear merely because its local intent was not linked.
        ``end_ms`` is exclusive so the operator's end date can remain inclusive.
        """
        query = "SELECT * FROM broker_trades WHERE close_time_ms > 0"
        args: List[Any] = []
        if start_ms is not None:
            query += " AND close_time_ms >= ?"
            args.append(int(start_ms))
        if end_ms is not None:
            query += " AND close_time_ms < ?"
            args.append(int(end_ms))
        if terminal_only:
            query += " AND UPPER(COALESCE(strategy,'')) <> 'EXTERNAL'"
        query += " ORDER BY close_time_ms DESC, trade_key DESC LIMIT ?"
        args.append(max(1, int(limit)))
        with self._lock, self.connection() as con:
            rows = con.execute(query, args).fetchall()
        return [dict(r) for r in rows]

    def closed_robot_trades(
        self,
        limit: int = 5000,
        *,
        start_ms: Optional[int] = None,
        end_ms: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Backwards-compatible MARK 2-only broker history accessor."""
        return self.closed_broker_trades(
            limit, start_ms=start_ms, end_ms=end_ms, terminal_only=True,
        )

    def export_forensic_excel(
        self,
        output_path: Path | str,
        *,
        start_utc: str,
        end_utc: str,
        start_ms: int,
        end_ms: int,
        date_from: str,
        date_to: str,
        terminal_only: bool,
        settings_snapshot: Mapping[str, Any],
        active_algorithms: Sequence[Mapping[str, Any]],
        version: str,
    ) -> Dict[str, Any]:
        """Export the selected Shadow & Audit slice as a styled Excel workbook."""
        real_rows = [{"account_id": self.account_id, **dict(r)} for r in self.closed_broker_trades(
            100000, start_ms=start_ms, end_ms=end_ms, terminal_only=terminal_only,
        )]
        with self._lock, self.connection() as con:
            def rows(sql: str, args: Sequence[Any] = ()) -> List[Dict[str, Any]]:
                return [dict(row) for row in con.execute(sql, tuple(args)).fetchall()]

            episodes = [{"account_id": self.account_id, **r} for r in rows(
                "SELECT * FROM trade_episodes WHERE detected_utc>=? AND detected_utc<? ORDER BY detected_utc",
                (start_utc, end_utc),
            )]
            all_episodes = [{"account_id": self.account_id, **r} for r in rows("SELECT * FROM trade_episodes ORDER BY detected_utc")]
            order_intents = [{"account_id": self.account_id, **r} for r in rows(
                "SELECT * FROM order_intents WHERE created_utc>=? AND created_utc<? ORDER BY created_utc",
                (start_utc, end_utc),
            )]
            all_reconciliation_runs = [{"account_id": self.account_id, **r} for r in rows("SELECT * FROM reconciliation_runs ORDER BY utc")]
            all_reconciliation_issues = [{"account_id": self.account_id, **r} for r in rows("SELECT * FROM reconciliation_issues ORDER BY id")]

        # Reconciliation is run at the present moment for a possibly historical
        # trade period. Prefer the period stored in summary_json; legacy runs are
        # matched by their own timestamp for backwards compatibility.
        reconciliation_runs: List[Dict[str, Any]] = []
        for run in all_reconciliation_runs:
            try:
                summary = json.loads(str(run.get("summary_json") or "{}"))
            except Exception:
                summary = {}
            exact_period = (
                int(summary.get("period_start_ms") or -1) == int(start_ms)
                and int(summary.get("period_end_ms_exclusive") or -1) == int(end_ms)
            )
            legacy_period = not summary.get("period_start_ms") and start_utc <= str(run.get("utc") or "") < end_utc
            if exact_period or legacy_period:
                reconciliation_runs.append(run)
        selected_run_ids = {str(row.get("run_id") or "") for row in reconciliation_runs}
        reconciliation_issues = [
            row for row in all_reconciliation_issues
            if str(row.get("run_id") or "") in selected_run_ids
        ]

        episode_by_broker_id: Dict[int, Dict[str, Any]] = {}
        for episode in all_episodes:
            for key in ("real_order", "real_position"):
                try:
                    identifier = int(episode.get(key) or 0)
                except (TypeError, ValueError):
                    identifier = 0
                if identifier > 0:
                    episode_by_broker_id[identifier] = episode

        real_export: List[Dict[str, Any]] = []
        linked_episode_ids: set[str] = set()
        for trade in real_rows:
            linked = None
            for key in ("position", "order_no", "order2"):
                try:
                    linked = episode_by_broker_id.get(int(trade.get(key) or 0)) or linked
                except (TypeError, ValueError):
                    pass
            enriched = dict(trade)
            if linked:
                linked_episode_ids.add(str(linked.get("episode_id") or ""))
                enriched.update({
                    "episode_id": linked.get("episode_id"),
                    "entry_reason": linked.get("entry_reason"),
                    "exit_reason": linked.get("real_exit_reason"),
                    "mae": linked.get("real_mae"),
                    "mfe": linked.get("real_mfe"),
                    "slippage": linked.get("real_slippage"),
                    "settings_hash": linked.get("settings_hash"),
                    "algorithms_hash": linked.get("algorithms_hash"),
                })
            try:
                opened = int(trade.get("open_time_ms") or 0)
                closed = int(trade.get("close_time_ms") or 0)
                enriched["duration_min"] = (closed - opened) / 60000.0 if closed > opened > 0 else None
            except (TypeError, ValueError):
                enriched["duration_min"] = None
            enriched["source"] = "MARK 2" if str(trade.get("strategy") or "").upper() != "EXTERNAL" else "ВНЕШНЯЯ"
            real_export.append(enriched)

        blocked = [
            row for row in episodes
            if str(row.get("pie_decision") or "").upper() == "BLOCK"
            or str(row.get("global_risk_decision") or "").upper() == "BLOCK"
        ]
        shadow_closed = [row for row in episodes if str(row.get("shadow_status") or "").upper() == "CLOSED"]

        def redact(key: Any, value: Any) -> Any:
            lowered = str(key).lower()
            if any(token in lowered for token in ("password", "secret", "token", "api_key", "private")):
                return "***REDACTED***"
            return value

        snapshot_sources: Dict[str, tuple[str, Mapping[str, Any]]] = {
            "CURRENT": ("Текущие настройки", dict(settings_snapshot or {}))
        }
        algorithm_sources: Dict[str, tuple[str, Sequence[Mapping[str, Any]]]] = {
            "CURRENT": ("Активные алгоритмы", list(active_algorithms or []))
        }
        for episode in all_episodes:
            episode_id = str(episode.get("episode_id") or "")
            if episode not in episodes and episode_id not in linked_episode_ids:
                continue
            settings_hash = str(episode.get("settings_hash") or "NO_HASH")
            algorithms_hash = str(episode.get("algorithms_hash") or "NO_HASH")
            try:
                snapshot = json.loads(str(episode.get("settings_json") or "{}"))
            except Exception:
                snapshot = {}
            try:
                algorithms = json.loads(str(episode.get("algorithms_json") or "[]"))
            except Exception:
                algorithms = []
            if isinstance(snapshot, Mapping):
                snapshot_sources.setdefault(settings_hash, (f"Снимок сделки {episode_id}", snapshot))
            if isinstance(algorithms, list):
                algorithm_sources.setdefault(algorithms_hash, (f"Снимок сделки {episode_id}", algorithms))

        settings_rows: List[Dict[str, Any]] = []
        for snapshot_hash, (scope, snapshot) in snapshot_sources.items():
            for key in sorted(snapshot):
                settings_rows.append({
                    "snapshot_hash": snapshot_hash,
                    "scope": scope,
                    "key": key,
                    "value": json_value(redact(key, snapshot.get(key))),
                })
        algorithm_rows: List[Dict[str, Any]] = []
        for algorithms_hash, (scope, algorithms) in algorithm_sources.items():
            if not algorithms:
                algorithm_rows.append({"algorithms_hash": algorithms_hash, "scope": scope, "status": "Нет активных пакетов"})
            for algorithm in algorithms:
                row = dict(algorithm) if isinstance(algorithm, Mapping) else {"value": algorithm}
                algorithm_rows.append({
                    "algorithms_hash": algorithms_hash,
                    "scope": scope,
                    "package_id": row.get("package_id"),
                    "name": row.get("name"),
                    "version": row.get("version"),
                    "author": row.get("author"),
                    "base_strategy": row.get("base_strategy"),
                    "status": "ACTIVE" if scope == "Активные алгоритмы" else "SNAPSHOT",
                    "parameters": json_value(row.get("parameters", {})),
                })

        run_by_id = {str(row.get("run_id") or ""): row for row in reconciliation_runs}
        reconciliation_export = []
        for issue in reconciliation_issues:
            enriched = dict(issue)
            run = run_by_id.get(str(issue.get("run_id") or ""), {})
            enriched["run_matched"] = run.get("matched")
            enriched["run_issues"] = run.get("issues")
            reconciliation_export.append(enriched)
        for run in reconciliation_runs:
            if not any(str(r.get("run_id")) == str(run.get("run_id")) for r in reconciliation_export):
                reconciliation_export.append({
                    "utc": run.get("utc"), "run_id": run.get("run_id"),
                    "severity": "OK" if not int(run.get("issues") or 0) else "SUMMARY",
                    "issue_type": "RECONCILIATION_RUN", "message": "Сводка полной сверки",
                    "run_matched": run.get("matched"), "run_issues": run.get("issues"),
                })

        real_columns = [
            Column("account_id", "Счёт", width=10), Column("close_time", "Закрытие UTC", "date", 20), Column("open_time", "Открытие UTC", "date", 20),
            Column("strategy", "Стратегия", width=20), Column("symbol", "Инструмент", width=13),
            Column("side", "Направление", width=12), Column("volume", "Лот", "number", 10),
            Column("open_price", "Цена входа", "number", 14), Column("close_price", "Цена выхода", "number", 14),
            Column("sl", "Stop Loss", "number", 14), Column("tp", "Take Profit", "number", 14),
            Column("profit", "Profit", "money", 12), Column("commission", "Комиссия", "money", 12),
            Column("storage", "Swap", "money", 12), Column("net_profit", "Net P/L", "money", 12),
            Column("duration_min", "Длительность, мин", "number", 15), Column("slippage", "Проскальзывание", "number", 16),
            Column("mae", "MAE", "number", 12), Column("mfe", "MFE", "number", 12),
            Column("entry_reason", "Причина входа", width=40), Column("exit_reason", "Причина выхода", width=32),
            Column("episode_id", "Episode ID", width=24), Column("settings_hash", "Settings hash", width=22),
            Column("algorithms_hash", "Algorithm hash", width=22), Column("order_no", "Order", "int", 13),
            Column("position", "Position", "int", 13), Column("custom_comment", "Метка брокера", width=28),
            Column("source", "Источник", width=14),
        ]
        shadow_columns = [
            Column("account_id", "Счёт", width=10), Column("detected_utc", "Сигнал UTC", "date", 20), Column("episode_id", "Episode ID", width=24),
            Column("strategy", "Стратегия", width=20), Column("symbol", "Инструмент", width=13),
            Column("timeframe", "TF", width=8), Column("side", "Направление", width=12),
            Column("quality", "Качество", "number", 11), Column("entry_reason", "Причина входа", width=42),
            Column("shadow_status", "Статус", width=12), Column("shadow_entry_price", "Вход", "number", 14),
            Column("shadow_exit_price", "Выход", "number", 14), Column("shadow_mae", "MAE", "number", 12),
            Column("shadow_mfe", "MFE", "number", 12), Column("shadow_profit_points", "Результат, points", "number", 17),
            Column("shadow_profit_currency", "Результат, валюта", "money", 17),
            Column("shadow_duration_sec", "Длительность, сек", "number", 16),
            Column("shadow_exit_reason", "Причина выхода", width=30), Column("settings_hash", "Settings hash", width=22),
            Column("shadow_r_multiple", "Результат, R", "number", 14), Column("algorithms_hash", "Algorithm hash", width=22),
        ]
        signal_columns = [
            Column("account_id", "Счёт", width=10), Column("detected_utc", "Сигнал UTC", "date", 20), Column("episode_id", "Episode ID", width=24),
            Column("deployment_mode", "Режим", width=10), Column("strategy", "Стратегия", width=20),
            Column("symbol", "Инструмент", width=13), Column("timeframe", "TF", width=8),
            Column("side", "Направление", width=12), Column("quality", "Качество", "number", 11),
            Column("signal_price", "Цена сигнала", "number", 14), Column("stop", "Stop", "number", 14),
            Column("target", "Target", "number", 14), Column("entry_reason", "Причина входа", width=42),
            Column("pie_decision", "PIE решение", width=12), Column("pie_reason", "PIE причина", width=42),
            Column("pie_multiplier", "PIE ×", "number", 10), Column("global_risk_decision", "GRK решение", width=12),
            Column("global_risk_reason", "GRK причина", width=42), Column("global_risk_multiplier", "GRK ×", "number", 10),
            Column("combined_risk_multiplier", "Итоговый риск ×", "number", 14),
            Column("settings_hash", "Settings hash", width=22), Column("algorithms_hash", "Algorithm hash", width=22),
        ]
        order_columns = [
            Column("account_id", "Счёт", width=10), Column("created_utc", "Создана UTC", "date", 20), Column("updated_utc", "Обновлена UTC", "date", 20),
            Column("intent_id", "Intent ID", width=24), Column("episode_id", "Episode ID", width=24),
            Column("idempotency_key", "Idempotency key", width=34), Column("state", "Состояние", width=12),
            Column("strategy", "Стратегия", width=20), Column("symbol", "Инструмент", width=13),
            Column("timeframe", "TF", width=8), Column("side", "Направление", width=12),
            Column("volume", "Лот", "number", 10), Column("expected_price", "Ожидаемая цена", "number", 16),
            Column("sl", "SL", "number", 13), Column("tp", "TP", "number", 13),
            Column("broker_order", "Broker order", "int", 14), Column("broker_position", "Broker position", "int", 15),
            Column("status_message", "Ответ брокера", width=40), Column("settings_hash", "Settings hash", width=22),
            Column("algorithms_hash", "Algorithm hash", width=22),
        ]
        reconciliation_columns = [
            Column("account_id", "Счёт", width=10), Column("utc", "UTC", "date", 20), Column("run_id", "Run ID", width=24),
            Column("severity", "Уровень", width=12), Column("issue_type", "Тип", width=28),
            Column("episode_id", "Episode ID", width=24), Column("intent_id", "Intent ID", width=24),
            Column("broker_order", "Broker order", "int", 14), Column("symbol", "Инструмент", width=13),
            Column("strategy", "Стратегия", width=20), Column("message", "Описание", width=55),
            Column("run_matched", "Matched", "int", 11), Column("run_issues", "Issues", "int", 10),
        ]
        report_meta = {
            "generated_utc": utc_now(), "version": version,
            "period_label": f"{date_from} — {date_to}", "terminal_only": bool(terminal_only),
            "real_trades": len(real_export), "real_net_profit": sum(float(r.get("net_profit") or 0) for r in real_export),
            "shadow_episodes": len(episodes), "shadow_net_r": sum(float(r.get("shadow_r_multiple") or 0) for r in shadow_closed),
            "blocked_signals": len(blocked), "reconciliation_issues": len(reconciliation_issues),
        }
        write_workbook(
            output_path,
            meta=report_meta,
            sheets=[
                Sheet("REAL сделки", "REAL · ЗАКРЫТЫЕ СДЕЛКИ БРОКЕРА", real_columns, real_export),
                Sheet("SHADOW эпизоды", "SHADOW · ВИРТУАЛЬНЫЕ ТОРГОВЫЕ ЭПИЗОДЫ", shadow_columns, episodes),
                Sheet("Сигналы и риск", "СИГНАЛ → PIE → GLOBAL RISK → РЕШЕНИЕ", signal_columns, episodes),
                Sheet("Блокировки", "ЗАБЛОКИРОВАННЫЕ СИГНАЛЫ И ПРИЧИНЫ", signal_columns, blocked),
                Sheet("Заявки", "ЛОКАЛЬНЫЕ ЗАЯВКИ И ОТВЕТЫ БРОКЕРА", order_columns, order_intents),
                Sheet("Сверка", "MARK 2 ↔ БРОКЕР · ДУБЛИ, ПОТЕРИ, НЕСОВПАДЕНИЯ", reconciliation_columns, reconciliation_export),
                Sheet("Настройки", "СНИМКИ НАСТРОЕК", [
                    Column("snapshot_hash", "Settings hash", width=24), Column("scope", "Источник", width=32),
                    Column("key", "Параметр", width=38), Column("value", "Значение", width=58),
                ], settings_rows),
                Sheet("Алгоритмы", "ВЕРСИИ И СНИМКИ АЛГОРИТМОВ", [
                    Column("algorithms_hash", "Algorithm hash", width=24), Column("scope", "Источник", width=32),
                    Column("package_id", "Package ID", width=28), Column("name", "Название", width=28),
                    Column("version", "Версия", width=12), Column("author", "Автор", width=22),
                    Column("base_strategy", "Базовая стратегия", width=22), Column("status", "Статус", width=14),
                    Column("parameters", "Параметры", width=60),
                ], algorithm_rows),
            ],
        )
        return report_meta

    def _event_rows(self, start_utc: Optional[str] = None, end_utc: Optional[str] = None) -> List[Dict[str, Any]]:
        q = "SELECT * FROM events WHERE 1=1"
        args: List[Any] = []
        if start_utc:
            q += " AND utc >= ?"; args.append(start_utc)
        if end_utc:
            q += " AND utc <= ?"; args.append(end_utc)
        q += " ORDER BY id"
        with self._lock, self.connection() as con:
            rows = con.execute(q, args).fetchall()
        return [dict(r) for r in rows]

    def _optional_table_rows(self, table: str, order_by: str = "rowid") -> List[Dict[str, Any]]:
        allowed = {
            "trade_episodes", "episode_quotes", "order_intents",
            "reconciliation_runs", "reconciliation_issues",
        }
        if table not in allowed:
            raise ValueError("Unsupported analytics table")
        with self._lock, self.connection() as con:
            exists = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            if not exists:
                return []
            rows = con.execute(f"SELECT * FROM {table} ORDER BY {order_by}").fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _summary(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
        closed = [r for r in rows if int(r.get("close_time_ms") or 0) > 0]
        pnl = [float(r.get("net_profit", 0) or 0) for r in closed]
        wins = [x for x in pnl if x > 0]
        losses = [x for x in pnl if x < 0]
        gross_profit = sum(wins)
        gross_loss = abs(sum(losses))
        pf = gross_profit / gross_loss if gross_loss > 1e-12 else (math.inf if gross_profit > 0 else 0.0)
        curve = 0.0; peak = 0.0; max_dd = 0.0
        consecutive_losses = 0; max_consecutive_losses = 0
        durations = []
        for r, x in zip(closed, pnl):
            curve += x; peak = max(peak, curve); max_dd = max(max_dd, peak - curve)
            if x < 0:
                consecutive_losses += 1; max_consecutive_losses = max(max_consecutive_losses, consecutive_losses)
            else:
                consecutive_losses = 0
            try:
                ot = int(r.get("open_time_ms") or 0); ct = int(r.get("close_time_ms") or 0)
                if ct > ot > 0:
                    durations.append((ct - ot) / 60000.0)
            except Exception:
                pass
        return {
            "closed_trades": len(closed), "net_profit": sum(pnl), "gross_profit": gross_profit, "gross_loss": gross_loss,
            "win_rate_pct": (len(wins) / len(closed) * 100.0) if closed else 0.0,
            "profit_factor": pf, "avg_trade": (sum(pnl) / len(pnl)) if pnl else 0.0,
            "avg_win": (sum(wins) / len(wins)) if wins else 0.0, "avg_loss": (sum(losses) / len(losses)) if losses else 0.0,
            "max_closed_pnl_drawdown": max_dd, "max_consecutive_losses": max_consecutive_losses,
            "avg_duration_min": (sum(durations) / len(durations)) if durations else 0.0,
            "commission": sum(float(r.get("commission", 0) or 0) for r in closed),
            "storage": sum(float(r.get("storage", 0) or 0) for r in closed),
        }

    @staticmethod
    def _group_summary(rows: Sequence[Mapping[str, Any]], key: str) -> List[Dict[str, Any]]:
        groups: Dict[str, List[Mapping[str, Any]]] = defaultdict(list)
        for r in rows:
            groups[str(r.get(key) or "UNKNOWN")].append(r)
        out = []
        for name, items in sorted(groups.items()):
            s = AnalyticsJournal._summary(items)
            s[key] = name
            out.append(s)
        return out

    def export_report(
        self,
        output_zip: Path | str,
        *,
        settings_snapshot: Optional[Mapping[str, Any]] = None,
        active_algorithms: Optional[Sequence[Mapping[str, Any]]] = None,
        start_utc: Optional[str] = None,
        end_utc: Optional[str] = None,
    ) -> Dict[str, Any]:
        output_zip = Path(output_zip)
        output_zip.parent.mkdir(parents=True, exist_ok=True)
        events = self._event_rows(start_utc, end_utc)
        trades = self._broker_rows(start_utc, end_utc)
        summary = self._summary(trades)
        by_strategy = self._group_summary(trades, "strategy")
        by_symbol = self._group_summary(trades, "symbol")
        pie = [e for e in events if e.get("event_type") == "PORTFOLIO_DECISION"]
        global_risk = [e for e in events if e.get("event_type") == "GLOBAL_RISK_DECISION"]
        executions = [e for e in events if e.get("event_type") == "EXECUTION"]
        signals = [e for e in events if e.get("event_type") == "SIGNAL"]
        recovery_events = [e for e in events if str(e.get("event_type") or "").upper().startswith(("HARE ", "GRID ", "LUIZA "))]
        def tag_account(rows):
            return [({"account_id": self.account_id, **dict(row)}) for row in rows]
        episodes = tag_account(self._optional_table_rows("trade_episodes", "detected_utc"))
        episode_quotes = tag_account(self._optional_table_rows("episode_quotes", "episode_id, observed_ms"))
        order_intents = tag_account(self._optional_table_rows("order_intents", "created_utc"))
        reconciliation_runs = tag_account(self._optional_table_rows("reconciliation_runs", "utc"))
        reconciliation_issues = tag_account(self._optional_table_rows("reconciliation_issues", "id"))
        blocked_signals = [r for r in episodes if str(r.get("pie_decision") or "") == "BLOCK"]
        global_risk_blocks = [r for r in episodes if str(r.get("global_risk_decision") or "") == "BLOCK"]
        shadow_closed = [r for r in episodes if str(r.get("shadow_status") or "") == "CLOSED"]
        real_episode_closed = [r for r in episodes if str(r.get("real_status") or "") == "CLOSED"]
        pie_export = [self._flatten_event_payload(e) for e in pie]
        global_risk_export = [self._flatten_event_payload(e) for e in global_risk]
        signal_export = [self._flatten_event_payload(e) for e in signals]
        execution_export = [self._flatten_event_payload(e) for e in executions]
        recovery_export = [self._flatten_event_payload(e) for e in recovery_events]
        pie_allow = sum(1 for e in pie if str(e.get("decision")).upper() == "ALLOW")
        pie_block = sum(1 for e in pie if str(e.get("decision")).upper().startswith("BLOCK"))
        exec_accept = sum(1 for e in executions if str(e.get("decision")).upper() == "ACCEPTED")
        exec_reject = len(executions) - exec_accept
        type_counts = Counter(str(e.get("event_type") or "UNKNOWN") for e in events)
        event_type_summary = [{"event_type": k, "count": v} for k, v in type_counts.most_common()]
        reason_counts = Counter(
            (str(e.get("event_type") or ""), str(e.get("decision") or ""), str(e.get("reason") or ""))
            for e in events if str(e.get("reason") or "").strip()
        )
        decision_reason_summary = [
            {"event_type": k[0], "decision": k[1], "reason": k[2], "count": v}
            for k, v in reason_counts.most_common()
        ]
        report_meta = {
            "generated_utc": utc_now(), "account_id": self.account_id, "period_start_utc": start_utc, "period_end_utc": end_utc,
            "summary": summary, "portfolio_decisions": {"total": len(pie), "allow": pie_allow, "block": pie_block},
            "global_risk_decisions": {
                "total": len(global_risk),
                "allow": sum(1 for e in global_risk if str(e.get("decision")).upper() == "ALLOW"),
                "reduce": sum(1 for e in global_risk if str(e.get("decision")).upper() == "REDUCE"),
                "block": sum(1 for e in global_risk if str(e.get("decision")).upper() == "BLOCK"),
            },
            "execution_events": {"total": len(executions), "accepted": exec_accept, "not_accepted": exec_reject},
            "by_strategy": by_strategy, "by_symbol": by_symbol,
            "event_type_summary": event_type_summary,
            "decision_reason_summary": decision_reason_summary,
            "forensic_audit": {
                "episodes": len(episodes), "blocked_signals": len(blocked_signals),
                "global_risk_blocks": len(global_risk_blocks),
                "shadow_closed": len(shadow_closed), "real_closed": len(real_episode_closed),
                "shadow_net_profit": sum(float(r.get("shadow_profit_currency") or 0) for r in shadow_closed),
                "real_net_profit": sum(float(r.get("real_profit") or 0) for r in real_episode_closed),
                "order_intents": len(order_intents), "reconciliation_issues": len(reconciliation_issues),
            },
        }

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write_csv(root / "broker_trades.csv", trades)
            self._write_csv(root / "events.csv", events)
            self._write_csv(root / "portfolio_decisions.csv", pie_export)
            self._write_csv(root / "global_risk_decisions.csv", global_risk_export)
            self._write_csv(root / "signals.csv", signal_export)
            self._write_csv(root / "executions.csv", execution_export)
            self._write_csv(root / "recovery_events.csv", recovery_export)
            self._write_csv(root / "trade_episodes.csv", episodes)
            self._write_csv(root / "blocked_signals.csv", blocked_signals)
            self._write_csv(root / "global_risk_blocks.csv", global_risk_blocks)
            self._write_csv(root / "episode_quotes.csv", episode_quotes)
            self._write_csv(root / "order_intents.csv", order_intents)
            self._write_csv(root / "reconciliation_runs.csv", reconciliation_runs)
            self._write_csv(root / "reconciliation_issues.csv", reconciliation_issues)
            self._write_csv(root / "event_type_summary.csv", event_type_summary)
            self._write_csv(root / "decision_reason_summary.csv", decision_reason_summary)
            self._write_csv(root / "summary_by_strategy.csv", by_strategy)
            self._write_csv(root / "summary_by_symbol.csv", by_symbol)
            (root / "report_manifest.json").write_text(json.dumps(report_meta, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            if settings_snapshot is not None:
                safe = dict(settings_snapshot)
                for k in list(safe):
                    if "password" in k.lower() or "secret" in k.lower() or "token" in k.lower():
                        safe[k] = "***REDACTED***"
                (root / "settings_snapshot.json").write_text(json.dumps(safe, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            if active_algorithms is not None:
                (root / "active_algorithms.json").write_text(json.dumps(list(active_algorithms), ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            (root / "report.html").write_text(self._html_report(report_meta, by_strategy, by_symbol, pie[-100:]), encoding="utf-8")
            (root / "README.txt").write_text(
                "TechnoInvest Trading Lab v8 detailed report\n\n"
                "broker_trades.csv — broker-confirmed closed robot trades after synchronization.\n"
                "events.csv — local decision/execution audit trail.\n"
                "portfolio_decisions.csv — flattened Portfolio Intelligence allow/block/allocation decisions.\n"
                "global_risk_decisions.csv — account-wide Global Risk Kernel ALLOW/REDUCE/BLOCK decisions.\n"
                "signals.csv — detected signal events and market context.\n"
                "executions.csv — flattened execution audit records.\n"
                "recovery_events.csv — HARE/Grid basket lifecycle events.\n"
                "trade_episodes.csv — end-to-end signal → PIE → shadow/real → result chain.\n"
                "blocked_signals.csv — PIE blocked signals and their counterfactual Shadow results.\n"
                "global_risk_blocks.csv — signals blocked by account-wide risk limits or FREEZE.\n"
                "episode_quotes.csv — replayable live quote observations with MAE/MFE path.\n"
                "order_intents.csv — local idempotent order intents and broker outcomes.\n"
                "reconciliation_runs.csv / reconciliation_issues.csv — MARK 2 ↔ broker position audit.\n"
                "event_type_summary.csv — event frequency breakdown.\n"
                "decision_reason_summary.csv — recurring block/error/decision reasons for failure-cluster analysis.\n"
                "summary_by_strategy.csv / summary_by_symbol.csv — aggregated results.\n"
                "report_manifest.json — compact machine-readable summary for future analysis.\n"
                "report.html — human-readable overview.\n\n"
                "Historical results and report metrics do not guarantee future performance.\n",
                encoding="utf-8",
            )
            with zipfile.ZipFile(output_zip, "w", zipfile.ZIP_DEFLATED) as z:
                for p in sorted(root.iterdir()):
                    z.write(p, p.name)
        return report_meta

    @staticmethod
    def _flatten_event_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
        out = dict(row)
        raw = out.pop("payload_json", "")
        try:
            payload = json.loads(raw or "{}")
        except Exception:
            payload = {}
        if isinstance(payload, Mapping):
            for k, v in payload.items():
                key = str(k) if str(k) not in out else f"payload_{k}"
                if isinstance(v, (dict, list, tuple)):
                    out[key] = json.dumps(v, ensure_ascii=False, separators=(",", ":"), default=str)
                else:
                    out[key] = v
        return out

    @staticmethod
    def _write_csv(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
        if not rows:
            path.write_text("", encoding="utf-8-sig")
            return
        fields: List[str] = []
        seen = set()
        for r in rows:
            for k in r.keys():
                if k not in seen:
                    seen.add(k); fields.append(k)
        with path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow({k: r.get(k, "") for k in fields})

    @staticmethod
    def _html_report(meta: Mapping[str, Any], by_strategy: Sequence[Mapping[str, Any]], by_symbol: Sequence[Mapping[str, Any]], pie: Sequence[Mapping[str, Any]]) -> str:
        s = meta["summary"]
        def fmt(v, n=2):
            if isinstance(v, float) and math.isinf(v): return "∞"
            try: return f"{float(v):,.{n}f}"
            except Exception: return html.escape(str(v))
        def table(rows, first_key):
            body = []
            for r in rows:
                body.append(
                    "<tr>" + "".join([
                        f"<td>{html.escape(str(r.get(first_key,'')))}</td>",
                        f"<td>{int(r.get('closed_trades',0))}</td>",
                        f"<td>{fmt(r.get('net_profit',0))}</td>",
                        f"<td>{fmt(r.get('win_rate_pct',0))}%</td>",
                        f"<td>{fmt(r.get('profit_factor',0))}</td>",
                        f"<td>{fmt(r.get('max_closed_pnl_drawdown',0))}</td>",
                    ]) + "</tr>"
                )
            return "".join(body) or "<tr><td colspan='6'>Нет синхронизированных закрытых сделок</td></tr>"
        pie_rows = "".join(
            f"<tr><td>{html.escape(str(r.get('utc','')))}</td><td>{html.escape(str(r.get('symbol','')))}</td>"
            f"<td>{html.escape(str(r.get('strategy','')))}</td><td>{html.escape(str(r.get('decision','')))}</td>"
            f"<td>{html.escape(str(r.get('reason','')))}</td></tr>" for r in reversed(list(pie[-30:]))
        ) or "<tr><td colspan='5'>Нет решений Portfolio Intelligence</td></tr>"
        return f"""<!doctype html><html><head><meta charset='utf-8'><title>TechnoInvest Trading Report</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;background:#071522;color:#eaf2f8;margin:30px}}h1,h2{{color:#f0bd55}}.grid{{display:grid;grid-template-columns:repeat(4,minmax(150px,1fr));gap:12px}}.kpi{{background:#0d263b;padding:16px;border-radius:10px}}.v{{font-size:24px;font-weight:700}}table{{width:100%;border-collapse:collapse;background:#0b2032;margin:12px 0 28px}}th,td{{padding:8px;border-bottom:1px solid #24445e;text-align:left;font-size:13px}}th{{color:#f0bd55}}small{{color:#9fb1c0}}</style></head><body>
<h1>TechnoInvest Trading Lab v8 — Detailed Trading Report</h1><small>Generated UTC: {html.escape(str(meta.get('generated_utc','')))}</small>
<div class='grid'>
<div class='kpi'>Closed trades<div class='v'>{int(s.get('closed_trades',0))}</div></div>
<div class='kpi'>Net P/L<div class='v'>{fmt(s.get('net_profit',0))}</div></div>
<div class='kpi'>Win rate<div class='v'>{fmt(s.get('win_rate_pct',0))}%</div></div>
<div class='kpi'>Profit factor<div class='v'>{fmt(s.get('profit_factor',0))}</div></div>
<div class='kpi'>Closed P/L max DD<div class='v'>{fmt(s.get('max_closed_pnl_drawdown',0))}</div></div>
<div class='kpi'>Max consecutive losses<div class='v'>{int(s.get('max_consecutive_losses',0))}</div></div>
<div class='kpi'>Commission<div class='v'>{fmt(s.get('commission',0))}</div></div>
<div class='kpi'>Storage / swap<div class='v'>{fmt(s.get('storage',0))}</div></div>
<div class='kpi'>Avg trade<div class='v'>{fmt(s.get('avg_trade',0))}</div></div>
<div class='kpi'>Avg duration, min<div class='v'>{fmt(s.get('avg_duration_min',0),1)}</div></div>
<div class='kpi'>PIE ALLOW / BLOCK<div class='v'>{int(meta.get('portfolio_decisions',{}).get('allow',0))} / {int(meta.get('portfolio_decisions',{}).get('block',0))}</div></div>
<div class='kpi'>GRK A / R / B<div class='v'>{int(meta.get('global_risk_decisions',{}).get('allow',0))} / {int(meta.get('global_risk_decisions',{}).get('reduce',0))} / {int(meta.get('global_risk_decisions',{}).get('block',0))}</div></div>
<div class='kpi'>Execution OK / other<div class='v'>{int(meta.get('execution_events',{}).get('accepted',0))} / {int(meta.get('execution_events',{}).get('not_accepted',0))}</div></div>
<div class='kpi'>Shadow episodes / closed<div class='v'>{int(meta.get('forensic_audit',{}).get('episodes',0))} / {int(meta.get('forensic_audit',{}).get('shadow_closed',0))}</div></div>
<div class='kpi'>Reconciliation issues<div class='v'>{int(meta.get('forensic_audit',{}).get('reconciliation_issues',0))}</div></div></div>
<h2>By strategy</h2><table><tr><th>Strategy</th><th>Trades</th><th>Net P/L</th><th>Win rate</th><th>PF</th><th>Max DD</th></tr>{table(by_strategy,'strategy')}</table>
<h2>By symbol</h2><table><tr><th>Symbol</th><th>Trades</th><th>Net P/L</th><th>Win rate</th><th>PF</th><th>Max DD</th></tr>{table(by_symbol,'symbol')}</table>
<h2>Recent Portfolio Intelligence decisions</h2><table><tr><th>UTC</th><th>Symbol</th><th>Strategy</th><th>Decision</th><th>Reason</th></tr>{pie_rows}</table>
<h2>Top decision / error reasons</h2><table><tr><th>Event</th><th>Decision</th><th>Count</th><th>Reason</th></tr>{''.join(f"<tr><td>{html.escape(str(r.get('event_type','')))}</td><td>{html.escape(str(r.get('decision','')))}</td><td>{int(r.get('count',0))}</td><td>{html.escape(str(r.get('reason','')))}</td></tr>" for r in meta.get('decision_reason_summary',[])[:30])}</table>
<p><small>Metrics are calculated from synchronized broker trade records. Closed-trade P/L drawdown is not the same as intraday equity drawdown. Historical performance does not guarantee future results.</small></p>
</body></html>"""
