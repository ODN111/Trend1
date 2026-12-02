"""Qt-safe state adapter for the MARK 2 PRO controller methods.

The legacy controller inherits its market, strategy, risk and execution logic
from :class:`app.App`, but deliberately does not construct a Tk window.  Small
in-memory widget adapters preserve the method contracts used by that logic.
This leaves Qt as the only native GUI/event loop in MARK 2 PRO.
"""

from __future__ import annotations

import heapq
import itertools
import queue
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Sequence

import app as legacy
from mtf_engine import SUPPORTED_MTF, sanitize_timeframes
from deployment_policy import sanitize_matrix
from forensic_filters import history_period


class StateVar:
    def __init__(self, value: Any = None):
        self._value = value

    def get(self) -> Any:
        return self._value

    def set(self, value: Any):
        self._value = value


class WidgetState:
    def __init__(self, **options: Any):
        self._options = dict(options)
        self.running = False

    def config(self, **options: Any):
        self._options.update(options)

    configure = config

    def cget(self, name: str) -> Any:
        return self._options.get(name, "")

    def __getitem__(self, name: str) -> Any:
        return self._options.get(name)

    def __setitem__(self, name: str, value: Any):
        self._options[name] = value

    def start(self, *_args: Any):
        self.running = True

    def stop(self):
        self.running = False

    def grid(self, *_args: Any, **_kwargs: Any):
        return None

    def grid_remove(self):
        return None


class TextState(WidgetState):
    def __init__(self):
        super().__init__(state="disabled")
        self.text = ""

    def delete(self, *_args: Any):
        self.text = ""

    def insert(self, _index: Any, text: Any):
        self.text = str(text)


class TreeState(WidgetState):
    def __init__(self, columns: Sequence[str], headings: Sequence[str]):
        super().__init__()
        self.columns = tuple(columns)
        self._headings = {str(col): str(title) for col, title in zip(columns, headings)}
        self._rows: OrderedDict[str, tuple[Any, ...]] = OrderedDict()
        self._selection: list[str] = []
        self._focus = ""
        self._ids = itertools.count(1)

    def __getitem__(self, name: str) -> Any:
        if name == "columns":
            return self.columns
        return super().__getitem__(name)

    def heading(self, column: str, **options: Any) -> dict[str, Any]:
        if "text" in options:
            self._headings[str(column)] = str(options["text"])
        return {"text": self._headings.get(str(column), str(column))}

    def column(self, *_args: Any, **_kwargs: Any):
        return None

    def insert(
        self,
        _parent: Any,
        index: Any,
        iid: str | None = None,
        values: Sequence[Any] = (),
        **_options: Any,
    ) -> str:
        item_id = str(iid or f"I{next(self._ids):06d}")
        row = tuple(values)
        if index == 0:
            self._rows = OrderedDict([(item_id, row), *self._rows.items()])
        else:
            self._rows[item_id] = row
        return item_id

    def get_children(self, *_args: Any) -> tuple[str, ...]:
        return tuple(self._rows)

    def delete(self, *item_ids: str):
        for item_id in item_ids:
            self._rows.pop(str(item_id), None)
            if str(item_id) in self._selection:
                self._selection.remove(str(item_id))
            if self._focus == str(item_id):
                self._focus = ""

    def item(self, item_id: str, option: str | None = None, **options: Any) -> Any:
        key = str(item_id)
        if "values" in options:
            self._rows[key] = tuple(options["values"])
        values = self._rows.get(key, ())
        if option == "values":
            return values
        return {"values": values}

    def selection(self) -> tuple[str, ...]:
        return tuple(self._selection)

    def selection_set(self, item_id: str):
        key = str(item_id)
        self._selection = [key] if key in self._rows else []

    def focus(self, item_id: str | None = None) -> str:
        if item_id is not None:
            key = str(item_id)
            self._focus = key if key in self._rows else ""
        return self._focus

    def bind(self, *_args: Any, **_kwargs: Any):
        return None


class ChartState:
    def __init__(self):
        self.candles: list[Any] = []
        self.signals: list[Any] = []
        self.symbol = "EURUSD"
        self.bias = "RANGE"
        self.levels: dict[str, float] = {}
        self.execution_tf = "M15"
        self.context_text = ""
        self.regime = ""

    def set_data(
        self,
        candles: Sequence[Any],
        signals: Sequence[Any],
        symbol: str,
        bias: str,
        levels: dict[str, float],
        _max_bars: int,
        *,
        execution_tf: str = "M15",
        context_text: str = "",
        regime: str = "",
    ):
        self.candles = list(candles)
        self.signals = list(signals)
        self.symbol = str(symbol)
        self.bias = str(bias)
        self.levels = dict(levels or {})
        self.execution_tf = str(execution_tf)
        self.context_text = str(context_text)
        self.regime = str(regime)


class CallbackScheduler:
    """Minimal Tk ``after`` equivalent, executed by Qt on the GUI thread."""

    def __init__(self):
        self._jobs: list[tuple[float, int, str, Callable[[], Any]]] = []
        self._cancelled: set[str] = set()
        self._sequence = itertools.count(1)
        self._closed = False

    def after(self, delay_ms: int, callback: Callable[[], Any]) -> str:
        sequence = next(self._sequence)
        job_id = f"after#{sequence}"
        deadline = time.monotonic() + max(0, int(delay_ms)) / 1000.0
        heapq.heappush(self._jobs, (deadline, sequence, job_id, callback))
        return job_id

    def cancel(self, job_id: str):
        self._cancelled.add(str(job_id))

    def run_pending(self, now: float | None = None, max_callbacks: int = 100):
        if self._closed:
            return
        moment = time.monotonic() if now is None else float(now)
        count = 0
        while self._jobs and self._jobs[0][0] <= moment and count < max_callbacks:
            _deadline, _sequence, job_id, callback = heapq.heappop(self._jobs)
            if job_id in self._cancelled:
                self._cancelled.discard(job_id)
                continue
            callback()
            count += 1

    def close(self):
        self._closed = True
        self._jobs.clear()
        self._cancelled.clear()


def _tree(columns: Sequence[str], headings: Sequence[str]) -> TreeState:
    return TreeState(columns, headings)


class HeadlessController(legacy.App):
    """The platform controller logic without a native Tk interpreter/window."""

    def __init__(self):
        # Do not call legacy.App.__init__: it would create the second GUI loop.
        self._owner_thread = threading.get_ident()
        self._scheduler = CallbackScheduler()
        self.s = legacy.load_settings()
        self.algorithms = legacy.AlgorithmLibrary()
        legacy.bootstrap_bundled(self.algorithms, legacy.ROOT / "algorithm_library")
        self.s = self.algorithms.apply_active(self.s)

        self.client = None
        self.trader = None
        self.grid_trader = None
        self.hare_trader = None
        self.luiza_trader = None
        self.last_genome_decision = None
        self.analytics = legacy.AnalyticsJournal()
        self.forensic_audit = legacy.ForensicAudit(self.analytics)
        self.trade_journal = legacy.TradeJournal(analytics=self.analytics)
        self.portfolio_engine = legacy.PortfolioIntelligenceEngine()
        self.last_portfolio_decisions: dict[Any, Any] = {}
        self.global_risk_kernel = legacy.GlobalRiskKernel()
        self.last_global_risk_decision = self.global_risk_kernel.snapshot()
        self.execution_readiness = {}
        self.last_execution_readiness = {}
        self.connected = False
        self.connected_mode = None
        self.symbols: list[dict[str, Any]] = []
        self.symbol_lookup: dict[str, str] = {}
        self.last_calendar: list[Any] = []
        self.last_candles: list[Any] = []
        self.last_signals: list[Any] = []
        self.last_analysis = None
        self.scan_cache: dict[str, Any] = {}
        self.global_outcomes: list[Any] = []
        self.q: queue.Queue[Any] = queue.Queue()
        self._busy_count = 0
        self._resize_job = None
        self._monitor_job = None
        self._chart_job = None
        self._heartbeat_job = None
        self._reconnect_job = None
        self._reconnect_attempt = 0
        self._reconnect_inflight = False
        self._reconnect_next_at = 0.0
        self._connection_degraded = False
        self._connection_degraded_since = 0.0
        self._connection_last_error = ""
        self._connection_last_status = None
        self._pending_connection = None
        self._last_forensic_reconcile_mono = 0.0
        self._poll_job = None
        self._closing = False
        self.scan_lock = threading.Lock()
        self.autotrade_armed = False
        self.real_armed = False
        self.notification_state = legacy.NotificationState()
        self.notifier = legacy.DesktopNotifier()
        self.multi_accounts = legacy.MultiAccountManager(event_callback=self._emit_event)

        self._build_state_contracts()
        self._poll_job = self.after(150, self._poll_queue)
        self.load_sample()

    def _build_state_contracts(self):
        s = self.s
        self.mode = StateVar(s.get("mode", "demo"))
        self.demo_url_var = StateVar(s.get("demo_url", ""))
        self.real_url_var = StateVar(s.get("real_url", ""))
        self.url = StateVar(self.demo_url_var.get() if self.mode.get() == "demo" else self.real_url_var.get())
        self.user = StateVar("")
        self.password = StateVar("")
        self.symbol = StateVar("EURUSD")
        self.strategy = StateVar(s.get("active_strategy", "SMART_MONEY"))
        self.macro_tf = StateVar(legacy.period_name(s.get("macro_period", 1440)))
        self.context_tf = StateVar(legacy.period_name(s.get("context_period", 240)))
        self.execution_tf = StateVar(legacy.period_name(s.get("execution_period", 15)))
        self.monitor_var = StateVar(False)
        self.auto_chart_var = StateVar(False)
        self.mtf_mode_var = StateVar(s.get("mtf_mode", "TREND_FILTER"))
        selected = set(sanitize_timeframes(s.get("analysis_timeframes")))
        self.mtf_tf_vars = {tf: StateVar(tf in selected) for tf in SUPPORTED_MTF}

        self.simple_profile_var = StateVar(s.get("simple_profile", "Умеренный"))
        self.simple_horizon_var = StateVar(s.get("simple_horizon", "Все таймфреймы"))
        self.simple_risk_var = StateVar(s.get("simple_risk_level", "Средний"))
        self.genome_style_var = StateVar(s.get("genome_luiza_style", "AUTO"))
        self.analytics_days_var = StateVar(str(s.get("analytics_broker_sync_days", 90)))
        self.position_sizing_var = StateVar(s.get("position_sizing", "risk_pct"))
        self.watch = StateVar(", ".join(s.get("watchlist", [])))
        self.notify_symbols = StateVar(", ".join(s.get("notification_symbols", [])))
        self.trade_symbols = StateVar(", ".join(s.get("autotrade_symbols", [])))

        self.setting_vars = {
            key: StateVar(str(value))
            for key, value in s.items()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        }
        self.text_vars: dict[str, StateVar] = {}
        self.bool_vars = {key: StateVar(value) for key, value in s.items() if isinstance(value, bool)}
        self.choice_vars = {
            key: StateVar(value)
            for key, value in s.items()
            if isinstance(value, str)
        }
        self.choice_vars["active_strategy"] = self.strategy
        self.choice_vars["position_sizing"] = self.position_sizing_var
        self.choice_vars["genome_luiza_style"] = self.genome_style_var
        strategies = tuple(legacy.VALID_STRATEGIES)
        enabled = set(s.get("enabled_strategies", []))
        weights = s.get("strategy_risk_weights", {})
        self.strategy_enabled_vars = {name: StateVar(name in enabled) for name in strategies}
        self.strategy_weight_vars = {name: StateVar(str(weights.get(name, 1.0))) for name in strategies}

        self.status_lbl = WidgetState(text="  DISCONNECTED  ", bg="#38485a")
        self.account_lbl = WidgetState(text="Аккаунт: —")
        self.mtf_summary_lbl = WidgetState(text="MTF: —")
        self.mtf_global_lbl = WidgetState(text="GLOBAL BIAS: —")
        self.portfolio_summary_lbl = WidgetState(text="PIE: ожидает live-решений")
        self.genome_preview_lbl = WidgetState(text="Текущий выбор Genome: —")
        self.analytics_status_lbl = WidgetState(text=f"Analytics DB: {self.analytics.db_path}")
        self.algo_status_lbl = WidgetState(text="")
        self.simple_status_lbl = WidgetState(text="")
        self.client_mtf_lbl = WidgetState(text="MTF AUTO: " + ", ".join(sorted(selected, key=legacy.PERIODS.get)))
        self.strategy_card_lbl = WidgetState(text=legacy.strategy_label(self.strategy.get()))
        self.setup_lbl = WidgetState(text="NO SETUP")
        self.grade_lbl = WidgetState(text="")
        self.regime_lbl = WidgetState(text="MTF: —")
        self.prob_lbl = WidgetState(text="Историческая срабатываемость: н/д")
        self.trade_state_lbl = WidgetState(text="  AUTO OFF  ", bg="#38485a")
        self.busy = WidgetState(value=0)
        self.quality_bar = WidgetState(value=0, maximum=100)
        self.symbol_box = WidgetState(values=list(s.get("watchlist", [])))
        self.detail = TextState()
        self.why = TextState()
        self.chart = ChartState()

        self.scan_tree = _tree(
            ("symbol", "strategy", "tf", "regime", "mtf", "align", "setup", "grade", "quality", "prob", "rr", "time", "news"),
            ("Инструмент", "Стратегия", "TF", "Режим", "MTF", "Align", "Сигнал", "Класс", "Качество", "История", "RR", "Время", "Новости"),
        )
        self.log_tree = _tree(
            ("time", "tf", "side", "grade", "quality", "prob", "entry", "stop", "target", "rr"),
            ("Время", "TF", "Side", "Класс", "Качество", "История", "Entry", "SL", "TP", "RR"),
        )
        self.trade_tree = _tree(
            ("time", "mode", "strategy", "symbol", "side", "volume", "status", "order", "price", "sl", "tp", "message"),
            ("Время", "Режим", "Стратегия", "Инструмент", "Side", "Lot", "Статус", "Order", "Цена", "SL", "TP", "Сообщение"),
        )
        self.alert_tree = _tree(
            ("time", "type", "symbol", "tf", "quality", "message"),
            ("Время", "Тип", "Инструмент", "TF", "Качество", "Сообщение"),
        )
        self.cal_tree = _tree(
            ("time", "country", "title", "impact", "previous", "forecast"),
            ("Время", "Страна", "Событие", "Impact", "Prev", "Forecast"),
        )
        self.mtf_tree = _tree(
            ("symbol", "tf", "bias", "consensus", "align", "regime", "strategy", "signal", "quality"),
            ("Symbol", "TF", "Bias TF", "MTF Bias", "Align", "Regime", "Strategy", "Signal", "Quality"),
        )
        self.portfolio_tree = _tree(
            ("time", "symbol", "strategy", "cluster", "regime", "decision", "score", "mult", "budget", "reason"),
            ("Время", "Инструмент", "Стратегия", "Кластер", "Режим", "Решение", "Score", "Risk ×", "Budget", "Причина"),
        )
        self.analytics_tree = _tree(
            ("utc", "type", "symbol", "strategy", "decision", "regime", "reason"),
            ("UTC", "Тип", "Инструмент", "Стратегия", "Решение", "Режим", "Причина / сообщение"),
        )
        self.shadow_tree = _tree(
            ("episode", "utc", "strategy", "symbol", "tf", "side", "deployment", "pie", "grk", "risk_mult", "shadow", "real", "mae", "mfe", "slip", "duration", "result", "exit"),
            ("Episode", "UTC", "Стратегия", "Инструмент", "TF", "Side", "Deploy", "PIE", "GRK", "Risk ×", "Shadow", "Real", "MAE", "MFE", "Slippage", "Duration", "Результат", "Выход"),
        )
        self.blocked_tree = _tree(
            ("utc", "episode", "strategy", "symbol", "tf", "side", "deployment", "guard", "quality", "reason", "shadow", "result"),
            ("UTC", "Episode", "Стратегия", "Инструмент", "TF", "Side", "Deploy", "Guard", "Quality", "Причина BLOCK", "Shadow", "Контрфакт"),
        )
        self.reconciliation_tree = _tree(
            ("utc", "severity", "type", "order", "strategy", "symbol", "episode", "message"),
            ("UTC", "Уровень", "Тип", "Order", "Стратегия", "Инструмент", "Episode", "Описание"),
        )
        self.broker_closed_tree = _tree(
            ("close", "strategy", "symbol", "side", "volume", "profit", "commission", "storage", "net", "order", "position", "source"),
            ("Закрытие UTC", "Стратегия", "Инструмент", "Side", "Lot", "Profit", "Commission", "Swap", "Net P/L", "Order", "Position", "Источник"),
        )
        self.algo_tree = _tree(
            ("id", "name", "base", "version", "author", "status", "research"),
            ("ID", "Название", "Движок", "Версия", "Автор", "Статус", "Research"),
        )
        self.genome_tree = _tree(
            ("symbol", "slow", "neutral", "aggressive", "status"),
            ("Инструмент", "Luiza Slow", "Luiza Neutral", "Luiza Agressive", "Research status"),
        )
        for symbol in ("US500", "US100", "GOLD", "USDJPY", "GBPUSD", "EURUSD", "DE40"):
            self.genome_tree.insert("", "end", values=(symbol, "✓", "✓", "✓", "HEURISTIC_UNVALIDATED"))
        self._refresh_algorithm_tree()
        self._refresh_analytics_tree()
        self._refresh_forensic_tables()
        self._refresh_portfolio_table()
        self._update_simple_status()

    def _refresh_forensic_tables(self):
        period = history_period(self.s)
        for tree in (self.shadow_tree, self.blocked_tree, self.reconciliation_tree, self.broker_closed_tree):
            for item in tree.get_children():
                tree.delete(item)
        try:
            episodes = self.forensic_audit.recent_episodes(
                300, start_utc=period["start_utc"], end_utc=period["end_utc"],
            )
        except Exception:
            episodes = []
        for row in episodes:
            real_result = row.get("real_profit")
            shadow_result = row.get("shadow_profit_currency")
            if real_result is not None:
                result = f"REAL {float(real_result):+.2f}"
            elif shadow_result is not None:
                result = f"SH {float(shadow_result):+.2f}"
            else:
                result = f"SH {float(row.get('shadow_r_multiple') or 0):+.2f}R" if row.get("shadow_status") == "CLOSED" else "—"
            duration = float(row.get("real_duration_sec") or row.get("shadow_duration_sec") or 0) / 60.0
            self.shadow_tree.insert("", "end", values=(
                row.get("episode_id", ""), row.get("detected_utc", ""), row.get("strategy", ""),
                row.get("symbol", ""), row.get("timeframe", ""), row.get("side", ""),
                row.get("deployment_mode", ""), row.get("pie_decision", ""),
                row.get("global_risk_decision", ""),
                f"{float(row.get('combined_risk_multiplier') or 0):.2f}",
                row.get("shadow_status", ""), row.get("real_status", ""),
                f"{float(row.get('real_mae') or row.get('shadow_mae') or 0):.6g}",
                f"{float(row.get('real_mfe') or row.get('shadow_mfe') or 0):.6g}",
                f"{float(row.get('real_slippage') or 0):.6g}", f"{duration:.1f}m", result,
                row.get("real_exit_reason") or row.get("shadow_exit_reason") or "",
            ))
        try:
            blocked = self.forensic_audit.blocked_signals(
                250, start_utc=period["start_utc"], end_utc=period["end_utc"],
            )
        except Exception:
            blocked = []
        for row in blocked:
            shadow_result = row.get("shadow_profit_currency")
            result = f"{float(shadow_result):+.2f}" if shadow_result is not None else (
                f"{float(row.get('shadow_r_multiple') or 0):+.2f}R" if row.get("shadow_status") == "CLOSED" else "—"
            )
            pie_blocked = str(row.get("pie_decision") or "").upper() == "BLOCK"
            risk_blocked = str(row.get("global_risk_decision") or "").upper() == "BLOCK"
            guard = "PIE + GRK" if pie_blocked and risk_blocked else "PIE" if pie_blocked else "GRK"
            reason = "; ".join(filter(None, (
                str(row.get("pie_reason") or "") if pie_blocked else "",
                str(row.get("global_risk_reason") or "") if risk_blocked else "",
            )))
            self.blocked_tree.insert("", "end", values=(
                row.get("detected_utc", ""), row.get("episode_id", ""), row.get("strategy", ""),
                row.get("symbol", ""), row.get("timeframe", ""), row.get("side", ""),
                row.get("deployment_mode", ""), guard,
                f"{float(row.get('quality') or 0):.0f}", reason,
                row.get("shadow_status", ""), result,
            ))
        try:
            issues = self.forensic_audit.reconciliation_issues(250)
        except Exception:
            issues = []
        for row in issues:
            self.reconciliation_tree.insert("", "end", values=(
                row.get("utc", ""), row.get("severity", ""), row.get("issue_type", ""),
                row.get("broker_order", ""), row.get("strategy", ""), row.get("symbol", ""),
                row.get("episode_id", ""), row.get("message", ""),
            ))
        try:
            broker_closed = self.analytics.closed_broker_trades(
                500,
                start_ms=period["start_ms"],
                end_ms=period["end_ms"],
                terminal_only=period["terminal_only"],
            )
        except Exception:
            broker_closed = []
        for row in broker_closed:
            self.broker_closed_tree.insert("", "end", values=(
                row.get("close_time", ""), row.get("strategy", ""), row.get("symbol", ""),
                row.get("side", ""), f"{float(row.get('volume') or 0):.3f}",
                f"{float(row.get('profit') or 0):+.2f}", f"{float(row.get('commission') or 0):+.2f}",
                f"{float(row.get('storage') or 0):+.2f}", f"{float(row.get('net_profit') or 0):+.2f}",
                row.get("order_no", ""), row.get("position", ""),
                "MARK 2 · BROKER" if str(row.get("strategy") or "").upper() != "EXTERNAL" else "ВНЕШНЯЯ · BROKER",
            ))

    def _reconcile_forensic_ui(self):
        if not self.connected or not self.client:
            legacy.messagebox.showinfo("Shadow & Audit", "Для полной сверки сначала подключитесь к xAPI.")
            return
        period = history_period(self.s)
        days = max(1, int(float(self.s.get("audit_reconcile_history_days", 90) or 90)))
        grace = max(0.0, float(self.s.get("audit_order_grace_sec", 20.0) or 20.0))
        self._thread(lambda: ("forensic_reconcile", self.forensic_audit.reconcile(
            self.client,
            history_days=days,
            grace_sec=grace,
            start_ms=period["start_ms"],
            end_ms=period["end_ms"],
            dashboard_terminal_only=period["terminal_only"],
        )))

    def forensic_episode_payload(self, episode_id: str):
        return self.forensic_audit.episode_replay(episode_id)

    def forensic_dashboard(self):
        period = history_period(self.s)
        return self.forensic_audit.dashboard(
            start_utc=period["start_utc"], end_utc=period["end_utc"],
            start_ms=period["start_ms"], end_ms=period["end_ms"],
            terminal_only=period["terminal_only"],
        )

    def export_forensic_excel(self, output_path: str):
        period = history_period(self.s)
        active_algorithms = [
            package.to_dict() for package in self.algorithms.active_packages().values()
        ]
        return self.analytics.export_forensic_excel(
            output_path,
            start_utc=period["start_utc"], end_utc=period["end_utc"],
            start_ms=period["start_ms"], end_ms=period["end_ms"],
            date_from=period["date_from_iso"], date_to=period["date_to_iso"],
            terminal_only=period["terminal_only"],
            settings_snapshot=self.s,
            active_algorithms=active_algorithms,
            version="MARK 2 PRO v10.4.4-HF1",
        )

    def global_risk_snapshot(self):
        return self.global_risk_kernel.snapshot()

    def set_global_risk_freeze(self, frozen: bool):
        self.s["global_risk_manual_freeze"] = bool(frozen)
        if "global_risk_manual_freeze" in self.bool_vars:
            self.bool_vars["global_risk_manual_freeze"].set(bool(frozen))
        self.global_risk_kernel.invalidate()
        self.disarm_autotrade(silent=True)
        legacy.save_settings(self.s)

    def apply_deployment_matrix(self, matrix: Any):
        self.s["deployment_matrix"] = sanitize_matrix(matrix)
        self.disarm_autotrade(silent=True)
        legacy.save_settings(self.s)

    def after(self, delay_ms: int, callback: Callable[[], Any]) -> str:
        return self._scheduler.after(delay_ms, callback)

    def after_cancel(self, job_id: str):
        self._scheduler.cancel(job_id)

    def run_pending(self, now: float | None = None):
        if threading.get_ident() != self._owner_thread:
            raise RuntimeError("HeadlessController callbacks must run on the Qt GUI thread")
        self._scheduler.run_pending(now)

    def update_idletasks(self):
        return None

    def update(self):
        self.run_pending()

    def save_settings(self):
        """Run legacy validation/persistence without creating a Tk message box."""
        notices: list[tuple[str, str, str]] = []
        original_info = legacy.messagebox.showinfo
        original_error = legacy.messagebox.showerror
        original_warning = legacy.messagebox.showwarning
        legacy.messagebox.showinfo = lambda title, message, **_kwargs: notices.append(("info", str(title), str(message)))
        legacy.messagebox.showerror = lambda title, message, **_kwargs: notices.append(("error", str(title), str(message)))
        legacy.messagebox.showwarning = lambda title, message, **_kwargs: notices.append(("warning", str(title), str(message)))
        try:
            legacy.App.save_settings(self)
        finally:
            legacy.messagebox.showinfo = original_info
            legacy.messagebox.showerror = original_error
            legacy.messagebox.showwarning = original_warning
        failure = next((message for kind, _title, message in notices if kind == "error"), None)
        if failure:
            raise ValueError(failure)

    def withdraw(self):
        return None

    def destroy(self):
        self._closing = True
        self._scheduler.close()

    def winfo_width(self) -> int:
        return 1600

    def _on_resize(self, *_args: Any):
        return None
