from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Dict, List

from chart_widget import BG, BLUE, GOLD, GREEN, RED, TEXT, WHITE, CandleChart
from algorithm_packages import AlgorithmLibrary, bootstrap_bundled, package_from_settings, save_package
from market_context import adaptive_parameters, analyze_timeframes, apply_mtf_quality
from models import MTFAnalysis, Signal, TradeResult
from notifications import DesktopNotifier, NotificationState, parse_symbols
from sample_data import grid_sample_candles, old_money_sample_candles, sample_candles, sample_signal
from settings import GRID_PROFILES, VALID_STRATEGIES, apply_grid_profile, load_settings, save_settings
from smc_engine import (
    attach_historical_probability,
    detect_signals,
    estimate_hit_rate,
    outcome_records,
    reference_levels,
    signal_outcome,
)
from trading import TradingController, TradingGuardError, TradeJournal, signal_key
from grid_martingale import GridMartingaleController, parse_fib_ratios
from herman_recovery import HermanAdaptiveRecoveryController, detect_herman_recovery_signals, recovery_as_grid_settings
from luiza_strategy import LuizaStrategyController, detect_luiza_signals, luiza_as_hare_settings
from strategy_genome import select_package as genome_select_package, apply_decision as genome_apply_decision
from strategy_engines import detect_grid_seed_signals, detect_old_money_signals, strategy_label
from risk_manager import risk_summary, strategy_risk_budget
from analytics_log import AnalyticsJournal, REPORT_DIR
from audit_engine import ForensicAudit
from portfolio_intelligence import PortfolioIntelligenceEngine, apply_portfolio_decision
from deployment_policy import deployment_permission, deployment_scope_summary
from execution_readiness import evaluate_execution_readiness, readiness_summary, with_execution_result
from global_risk import GlobalRiskDecision, GlobalRiskKernel, apply_global_risk_decision
from multi_account import MultiAccountManager
from ui_utils import ScrollableFrame
from xapi_client import (
    PERIODS,
    PERIOD_NAMES,
    XApiClient,
    is_transient_xapi_error,
    is_permanent_xapi_error,
    ms_days_ago,
    transient_http_status,
    transient_xapi_summary,
)
from mtf_engine import SUPPORTED_MTF, build_execution_analysis, filter_directional_signals, sanitize_timeframes, global_bias, timeframe_risk_share
from simple_profiles import HORIZONS, PROFILES, RISK_MULTIPLIERS, apply_simple_profile

ROOT = Path(__file__).resolve().parent
CARD_BG = "#0c2034"
RECOVERY_STRATEGIES = ("GRID_MARTINGALE", "HERMAN_RECOVERY", "LUIZA")
XAPI_RECONNECT_DELAYS_SEC = (5, 10, 20, 40, 60, 120, 180, 300)


def period_name(value: int) -> str:
    return PERIOD_NAMES.get(int(value), f"{value}m")


class App(tk.Tk):
    EDITION = "DEVELOPER"
    VERSION = "10.4.4-HF1"

    def __init__(self):
        super().__init__()
        self.title(f"Mark 2 {self.VERSION} — {self.EDITION} • TechnoInvest Trading Lab")
        self.configure(bg=BG)
        self._configure_window()
        try:
            self.iconphoto(True, tk.PhotoImage(file=str(ROOT / "assets" / "logo.png")))
        except Exception:
            pass

        self.s = load_settings()
        self.algorithms = AlgorithmLibrary()
        bootstrap_bundled(self.algorithms, ROOT / "algorithm_library")
        self.s = self.algorithms.apply_active(self.s)
        self.client = None
        self.trader = None
        self.grid_trader = None
        self.hare_trader = None
        self.luiza_trader = None
        self.last_genome_decision = None
        self.analytics = AnalyticsJournal()
        self.forensic_audit = ForensicAudit(self.analytics)
        self.trade_journal = TradeJournal(analytics=self.analytics)
        self.portfolio_engine = PortfolioIntelligenceEngine()
        self.last_portfolio_decisions = {}
        self.global_risk_kernel = GlobalRiskKernel()
        self.last_global_risk_decision = self.global_risk_kernel.snapshot()
        self.execution_readiness = {}
        self.last_execution_readiness = {}
        self.connected = False
        self.connected_mode = None
        self.symbols = []
        self.symbol_lookup: Dict[str, str] = {}
        self.last_calendar = []
        self.last_candles = []
        self.last_signals: List[Signal] = []
        self.last_analysis: MTFAnalysis | None = None
        self.scan_cache = {}
        self.global_outcomes = []
        self.q = queue.Queue()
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
        self.notification_state = NotificationState()
        self.notifier = DesktopNotifier()
        self.multi_accounts = MultiAccountManager(event_callback=self._emit_event)

        self._build_style()
        self._build_ui()
        self._poll_job = self.after(150, self._poll_queue)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Configure>", self._on_resize)
        self.load_sample()

    # ---------- window / styles ----------
    def _configure_window(self):
        self.update_idletasks()
        sw = max(1024, self.winfo_screenwidth())
        sh = max(700, self.winfo_screenheight())
        w = min(1600, max(930, int(sw * 0.94)))
        h = min(1000, max(620, int(sh * 0.90)))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(860, 590)
        try:
            dpi = self.winfo_fpixels("1i")
            if dpi > 0:
                self.tk.call("tk", "scaling", max(1.0, min(2.3, dpi / 72.0)))
        except Exception:
            pass

    def _build_style(self):
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure("TFrame", background=BG)
        st.configure("TLabel", background=BG, foreground=WHITE, font=("Segoe UI", 9))
        st.configure("Muted.TLabel", foreground=TEXT)
        st.configure("Title.TLabel", foreground=WHITE, font=("Segoe UI Semibold", 18))
        st.configure("Section.TLabel", foreground=GOLD, font=("Segoe UI Semibold", 11))
        st.configure("Card.TFrame", background=CARD_BG)
        st.configure("Card.TLabel", background=CARD_BG, foreground=WHITE)
        st.configure("TLabelframe", background=BG, foreground=TEXT, bordercolor="#17314b")
        st.configure("TLabelframe.Label", background=BG, foreground=TEXT, font=("Segoe UI Semibold", 9))
        st.configure("TButton", font=("Segoe UI Semibold", 9), padding=(9, 6), background="#163958", foreground=WHITE, borderwidth=0)
        st.map("TButton", background=[("active", BLUE)])
        st.configure("Accent.TButton", background=BLUE, foreground="white")
        st.map("Accent.TButton", background=[("active", "#3c97ff")])
        st.configure("Danger.TButton", background="#8d2630", foreground="white")
        st.map("Danger.TButton", background=[("active", RED)])
        st.configure("TEntry", fieldbackground="#0e263c", foreground=WHITE, insertcolor=WHITE, bordercolor="#294b68")
        st.configure("TCombobox", fieldbackground="#0e263c", background="#0e263c", foreground=WHITE, arrowcolor=WHITE)
        st.configure("TCheckbutton", background=BG, foreground=WHITE)
        st.configure("Treeview", background="#0b1d2f", fieldbackground="#0b1d2f", foreground=WHITE,
                     rowheight=26, borderwidth=0, font=("Segoe UI", 9))
        st.configure("Treeview.Heading", background="#12314d", foreground=WHITE, font=("Segoe UI Semibold", 8))
        st.map("Treeview", background=[("selected", "#194e78")])
        st.configure("TNotebook", background=BG, borderwidth=0)
        st.configure("TNotebook.Tab", background="#0e263c", foreground=TEXT, padding=(11, 7))
        st.map("TNotebook.Tab", background=[("selected", "#173b5d")], foreground=[("selected", WHITE)])
        st.configure("Quality.Horizontal.TProgressbar", troughcolor="#10263b", background=BLUE, borderwidth=0)

    # ---------- UI ----------
    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        top = ttk.Frame(self)
        top.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 4))
        top.grid_columnconfigure(4, weight=1)
        try:
            self.logo = tk.PhotoImage(file=str(ROOT / "assets" / "logo.png")).subsample(10, 10)
            ttk.Label(top, image=self.logo).grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, 8))
        except Exception:
            pass
        ttk.Label(top, text=f"MARK 2 {self.VERSION} • {self.EDITION}", style="Title.TLabel").grid(row=0, column=1, sticky="w")
        tk.Label(top, text="by from Herman Batts", bg=BG, fg=GOLD, font=("Segoe UI Semibold", 9)).grid(row=1, column=1, sticky="w", pady=(0, 2))
        self.status_lbl = tk.Label(top, text="  ПРИМЕР  ", fg="#0b1722", bg=GOLD, font=("Segoe UI Semibold", 8))
        self.status_lbl.grid(row=0, column=2, sticky="w", padx=10)
        self.trade_state_lbl = tk.Label(top, text="  AUTO OFF  ", fg=WHITE, bg="#38485a", font=("Segoe UI Semibold", 8))
        self.trade_state_lbl.grid(row=0, column=3, sticky="w", padx=(0, 10))
        self.tagline = ttk.Label(top, text="Multi-TF M5→D1 • Portfolio Intelligence • Luiza • HARE • Strategy Genome", style="Muted.TLabel")
        self.tagline.grid(row=0, column=5, sticky="e")

        conn = ttk.LabelFrame(self, text="Подключение и торговый режим", padding=(8, 5))
        conn.grid(row=1, column=0, sticky="ew", padx=12, pady=2)
        conn.grid_columnconfigure(3, weight=1)
        ttk.Label(conn, text="Режим").grid(row=0, column=0, sticky="w")
        self.mode = tk.StringVar(value=self.s["mode"])
        mode_box = ttk.Combobox(conn, textvariable=self.mode, values=["demo", "real"], state="readonly", width=7)
        mode_box.grid(row=0, column=1, sticky="w", padx=(5, 10))
        mode_box.bind("<<ComboboxSelected>>", lambda e: self._mode_changed())
        ttk.Label(conn, text="URL").grid(row=0, column=2, sticky="w")
        self.url = tk.StringVar(value=self.s["demo_url"] if self.mode.get() == "demo" else self.s["real_url"])
        ttk.Entry(conn, textvariable=self.url).grid(row=0, column=3, sticky="ew", padx=(5, 10))
        ttk.Label(conn, text="User ID").grid(row=0, column=4, sticky="w")
        self.user = tk.StringVar()
        ttk.Entry(conn, textvariable=self.user, width=13).grid(row=0, column=5, sticky="w", padx=(5, 8))
        ttk.Label(conn, text="Пароль").grid(row=0, column=6, sticky="w")
        self.password = tk.StringVar()
        ttk.Entry(conn, textvariable=self.password, show="•", width=14).grid(row=0, column=7, sticky="w", padx=(5, 8))
        self.connect_btn = ttk.Button(conn, text="Подключить", style="Accent.TButton", command=self.connect_api)
        self.connect_btn.grid(row=0, column=8, sticky="e")

        self.account_lbl = ttk.Label(conn, text="Аккаунт: —", style="Muted.TLabel")
        self.account_lbl.grid(row=1, column=0, columnspan=4, sticky="w", pady=(5, 0))
        self.monitor_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(conn, text="Мониторинг сигналов", variable=self.monitor_var, command=self._monitor_changed).grid(row=1, column=4, columnspan=2, sticky="e", pady=(5, 0), padx=6)
        ttk.Button(conn, text="Включить автоторговлю", command=self.arm_autotrade).grid(row=1, column=6, sticky="e", pady=(5, 0), padx=4)
        ttk.Button(conn, text="СТОП АВТО", style="Danger.TButton", command=self.disarm_autotrade).grid(row=1, column=7, sticky="e", pady=(5, 0), padx=4)
        ttk.Button(conn, text="Отключить", command=self.disconnect_api).grid(row=1, column=8, sticky="e", pady=(5, 0))

        toolbar = ttk.Frame(self)
        toolbar.grid(row=2, column=0, sticky="ew", padx=12, pady=(4, 5))
        toolbar.grid_columnconfigure(11, weight=1)
        ttk.Label(toolbar, text="Инструмент").grid(row=0, column=0, sticky="w")
        self.symbol = tk.StringVar(value="EURUSD")
        self.symbol_box = ttk.Combobox(toolbar, textvariable=self.symbol, values=self.s["watchlist"], width=16)
        self.symbol_box.grid(row=0, column=1, sticky="w", padx=(5, 10))
        self.symbol_box.bind("<<ComboboxSelected>>", lambda e: self.refresh_symbol())

        tf_values = list(PERIODS.keys())
        ttk.Label(toolbar, text="Macro").grid(row=0, column=2, sticky="w")
        self.macro_tf = tk.StringVar(value=period_name(self.s["macro_period"]))
        self.macro_box = ttk.Combobox(toolbar, textvariable=self.macro_tf, values=tf_values, state="readonly", width=6)
        self.macro_box.grid(row=0, column=3, padx=(4, 8))
        ttk.Label(toolbar, text="Context").grid(row=0, column=4, sticky="w")
        self.context_tf = tk.StringVar(value=period_name(self.s["context_period"]))
        self.context_box = ttk.Combobox(toolbar, textvariable=self.context_tf, values=tf_values, state="readonly", width=6)
        self.context_box.grid(row=0, column=5, padx=(4, 8))
        ttk.Label(toolbar, text="Signal").grid(row=0, column=6, sticky="w")
        self.execution_tf = tk.StringVar(value=period_name(self.s["execution_period"]))
        self.exec_box = ttk.Combobox(toolbar, textvariable=self.execution_tf, values=tf_values, state="readonly", width=6)
        self.exec_box.grid(row=0, column=7, padx=(4, 8))
        self.exec_box.bind("<<ComboboxSelected>>", lambda e: self.refresh_symbol())
        ttk.Button(toolbar, text="Обновить график", command=self.refresh_symbol).grid(row=0, column=8, padx=3)
        ttk.Button(toolbar, text="Сканировать", command=self.scan_watchlist).grid(row=0, column=9, padx=3)
        ttk.Button(toolbar, text="Учебный пример", command=self.load_sample).grid(row=0, column=10, padx=3)
        self.busy = ttk.Progressbar(toolbar, mode="indeterminate", length=100)
        self.busy.grid(row=0, column=12, sticky="e", padx=4)

        ttk.Label(toolbar, text="Стратегия").grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.strategy = tk.StringVar(value=self.s.get("active_strategy", "SMART_MONEY"))
        self.strategy_box = ttk.Combobox(toolbar, textvariable=self.strategy,
                                         values=list(VALID_STRATEGIES),
                                         state="readonly", width=18)
        self.strategy_box.grid(row=1, column=1, sticky="w", padx=(5, 10), pady=(4, 0))
        self.strategy_box.bind("<<ComboboxSelected>>", lambda e: self._strategy_changed())
        self.auto_chart_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(toolbar, text="Автообновление графика", variable=self.auto_chart_var,
                        command=self._auto_chart_changed).grid(row=1, column=2, columnspan=3, sticky="w", pady=(4, 0))
        self.mtf_summary_lbl = ttk.Label(toolbar, text="MTF: —", style="Muted.TLabel")
        self.mtf_summary_lbl.grid(row=1, column=5, columnspan=7, sticky="w", pady=(4, 0), padx=(8, 0))

        # Algorithm TF selection is independent from the chart TF selectors above.
        # This is the key v9 change: the scanner/auto-trader evaluates all checked
        # timeframes in one pass and the chart can stay on any convenient TF.
        self.mtf_tf_vars = {}
        selected = set(sanitize_timeframes(self.s.get("analysis_timeframes")))
        for tf in SUPPORTED_MTF:
            self.mtf_tf_vars[tf] = tk.BooleanVar(value=tf in selected)
        self.mtf_mode_var = tk.StringVar(value=str(self.s.get("mtf_mode", "TREND_FILTER")))
        if self.EDITION == "DEVELOPER":
            ttk.Label(toolbar, text="Алгоритм TF").grid(row=2, column=0, sticky="w", pady=(4, 0))
            col = 1
            for tf in SUPPORTED_MTF:
                ttk.Checkbutton(toolbar, text=tf, variable=self.mtf_tf_vars[tf]).grid(row=2, column=col, sticky="w", padx=(2, 5), pady=(4, 0))
                col += 1
            ttk.Combobox(toolbar, textvariable=self.mtf_mode_var, values=["INDEPENDENT", "CONFIRMATION", "TREND_FILTER"], state="readonly", width=15).grid(row=2, column=7, columnspan=2, sticky="w", padx=(6, 4), pady=(4,0))
            ttk.Label(toolbar, text="Trend Filter: старшие TF задают направление", style="Muted.TLabel").grid(row=2, column=9, columnspan=4, sticky="w", pady=(4,0))
        else:
            self.client_mtf_lbl = ttk.Label(toolbar, text="MTF AUTO: " + ", ".join(sorted(selected, key=lambda x: PERIODS[x])), style="Muted.TLabel")
            self.client_mtf_lbl.grid(row=2, column=0, columnspan=8, sticky="w", pady=(4,0))

        self.vertical = ttk.Panedwindow(self, orient="vertical")
        self.vertical.grid(row=3, column=0, sticky="nsew", padx=12, pady=(0, 9))
        center = ttk.Panedwindow(self.vertical, orient="horizontal")
        self.vertical.add(center, weight=4)
        left = ttk.Frame(center)
        right = ttk.Frame(center, width=330)
        center.add(left, weight=4)
        center.add(right, weight=1)
        self.chart = CandleChart(left)
        self.chart.pack(fill="both", expand=True)
        self._build_signal_card(right)

        self.nb = ttk.Notebook(self.vertical)
        self.vertical.add(self.nb, weight=1)
        self.simple_tab = ttk.Frame(self.nb)
        self.mtf_tab = ttk.Frame(self.nb)
        self.scan_tab = ttk.Frame(self.nb)
        self.log_tab = ttk.Frame(self.nb)
        self.trade_tab = ttk.Frame(self.nb)
        self.alert_tab = ttk.Frame(self.nb)
        self.cal_tab = ttk.Frame(self.nb)
        self.algo_tab = ttk.Frame(self.nb)
        self.genome_tab = ttk.Frame(self.nb)
        self.portfolio_tab = ttk.Frame(self.nb)
        self.analytics_tab = ttk.Frame(self.nb)
        self.research_tab = ttk.Frame(self.nb)
        self.set_tab = ttk.Frame(self.nb)
        self.help_tab = ttk.Frame(self.nb)
        tab_defs = [
            (self.simple_tab, "Простой режим"), (self.mtf_tab, "MTF Dashboard"),
            (self.scan_tab, "Сканер"), (self.log_tab, "Сигналы"), (self.trade_tab, "Автосделки"),
            (self.alert_tab, "Уведомления"), (self.cal_tab, "Календарь"),
        ]
        if self.EDITION == "DEVELOPER":
            tab_defs += [
                (self.algo_tab, "Алгоритмы .tialgo"), (self.genome_tab, "Strategy Genome / Luiza"),
                (self.portfolio_tab, "Portfolio Intelligence"), (self.analytics_tab, "Журнал / Отчеты"),
                (self.research_tab, "Research 20Y"), (self.set_tab, "Настройки"),
            ]
        tab_defs += [(self.help_tab, "Классы / безопасность")]
        for frame, text in tab_defs:
            self.nb.add(frame, text=text)
        self._build_simple_tab()
        self._build_mtf_tab()
        self._build_tables()
        if self.EDITION == "DEVELOPER":
            self._build_algorithm_tab()
            self._build_genome_tab()
            self._build_portfolio_tab()
            self._build_analytics_tab()
            self._build_research_tab()
            self._build_settings_tab()
        self._build_quality_help()
        if self.EDITION != "DEVELOPER":
            try:
                self.strategy_box.configure(state="disabled")
                self.macro_box.configure(state="disabled")
                self.context_box.configure(state="disabled")
            except Exception:
                pass

    def _build_simple_tab(self):
        f = ttk.Frame(self.simple_tab, padding=16)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="MARK 2 • ПРОСТОЙ РЕЖИМ", style="Title.TLabel").grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 12))
        ttk.Label(f, text="Сложные параметры риска, лота, множителей и MTF рассчитываются автоматически.", style="Muted.TLabel").grid(row=1, column=0, columnspan=4, sticky="w", pady=(0, 14))
        ttk.Label(f, text="Торговый профиль", style="Section.TLabel").grid(row=2, column=0, sticky="w")
        self.simple_profile_var = tk.StringVar(value=str(self.s.get("simple_profile", "Умеренный")))
        ttk.Combobox(f, textvariable=self.simple_profile_var, values=list(PROFILES.keys()), state="readonly", width=22).grid(row=3, column=0, sticky="w", pady=(4, 12))
        ttk.Label(f, text="Горизонт / таймфреймы", style="Section.TLabel").grid(row=2, column=1, sticky="w", padx=(20,0))
        self.simple_horizon_var = tk.StringVar(value=str(self.s.get("simple_horizon", "Все таймфреймы")))
        ttk.Combobox(f, textvariable=self.simple_horizon_var, values=list(HORIZONS.keys()), state="readonly", width=22).grid(row=3, column=1, sticky="w", padx=(20,0), pady=(4,12))
        ttk.Label(f, text="Размер риска", style="Section.TLabel").grid(row=2, column=2, sticky="w", padx=(20,0))
        self.simple_risk_var = tk.StringVar(value=str(self.s.get("simple_risk_level", "Средний")))
        ttk.Combobox(f, textvariable=self.simple_risk_var, values=list(RISK_MULTIPLIERS.keys()), state="readonly", width=16).grid(row=3, column=2, sticky="w", padx=(20,0), pady=(4,12))
        ttk.Button(f, text="ПРИМЕНИТЬ ПРОФИЛЬ", style="Accent.TButton", command=self._apply_simple_profile).grid(row=3, column=3, sticky="w", padx=(20,0), pady=(4,12))
        self.simple_status_lbl = ttk.Label(f, text="", style="Muted.TLabel", wraplength=950, justify="left")
        self.simple_status_lbl.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(4,12))
        ttk.Separator(f).grid(row=5, column=0, columnspan=4, sticky="ew", pady=8)
        ttk.Label(f, text="Что делает Mark 2 автоматически", style="Section.TLabel").grid(row=6, column=0, columnspan=4, sticky="w")
        ttk.Label(f, text=(
            "• анализирует выбранные M5–D1 одновременно;\n"
            "• использует старшие TF как фильтр направления либо подтверждение;\n"
            "• включает динамический расчет объема от risk-budget;\n"
            "• ограничивает число позиций и портфельную экспозицию;\n"
            "• для Grid/HARE/Luiza выбирает лучший MTF seed, чтобы разные TF не управляли одной recovery-корзиной одновременно."
        ), style="Muted.TLabel", justify="left").grid(row=7, column=0, columnspan=4, sticky="w", pady=(6,0))
        for c in range(4): f.grid_columnconfigure(c, weight=1 if c < 3 else 0)
        self._update_simple_status()

    def _apply_simple_profile(self):
        self.s = apply_simple_profile(self.s, self.simple_profile_var.get(), self.simple_horizon_var.get(), self.simple_risk_var.get())
        selected = set(sanitize_timeframes(self.s.get("analysis_timeframes")))
        self.s["strategy_timeframes"] = {
            strategy_name: list(sanitize_timeframes(selected)) for strategy_name in VALID_STRATEGIES
        }
        if hasattr(self, "mtf_tf_vars"):
            for tf, var in self.mtf_tf_vars.items(): var.set(tf in selected)
        if hasattr(self, "mtf_mode_var"):
            self.mtf_mode_var.set(str(self.s.get("mtf_mode", "TREND_FILTER")))
        if hasattr(self, "client_mtf_lbl"):
            self.client_mtf_lbl.config(text="MTF AUTO: " + ", ".join(sanitize_timeframes(self.s.get("analysis_timeframes"))))
        # Keep profile-dependent Grid hard values synchronized.
        try:
            from settings import apply_grid_profile
            apply_grid_profile(self.s, str(self.s.get("grid_profile", "MODERATE")))
        except Exception:
            pass
        save_settings(self.s)
        self.disarm_autotrade(silent=True)
        self._sync_setting_widgets_from_state()
        self._update_simple_status()
        messagebox.showinfo("Mark 2", "Простой профиль применен. Автоторговля разоружена — перед запуском проверьте параметры и подтвердите ARM.")

    def _update_simple_status(self):
        if not hasattr(self, "simple_status_lbl"): return
        tfs = ", ".join(sanitize_timeframes(self.s.get("analysis_timeframes")))
        self.simple_status_lbl.config(text=(
            f"Профиль: {self.s.get('simple_profile','Умеренный')} • Риск: {self.s.get('simple_risk_level','Средний')} • "
            f"TF: {tfs} • MTF: {self.s.get('mtf_mode','TREND_FILTER')} • "
            f"Portfolio risk: {float(self.s.get('portfolio_risk_pct',1.0)):.2f}% • Auto Lot: ON"
        ))

    def _build_mtf_tab(self):
        cols=("symbol","tf","bias","consensus","align","regime","strategy","signal","quality")
        heads=("Symbol","TF","Bias TF","MTF Bias","Align","Regime","Strategy","Signal","Quality")
        widths=(95,65,85,90,65,85,130,75,75)
        self.mtf_tree = self._tree(self.mtf_tab, cols, heads, widths, height=8)
        self.mtf_global_lbl = ttk.Label(self.mtf_tab, text="GLOBAL BIAS: —", style="Section.TLabel")
        self.mtf_global_lbl.pack(anchor="w", padx=8, pady=6)

    def _build_signal_card(self, parent):
        card = ttk.Frame(parent, style="Card.TFrame", padding=11)
        card.pack(fill="both", expand=True, padx=(8, 0))
        ttk.Label(card, text="ТЕКУЩИЙ СЦЕНАРИЙ", style="Card.TLabel", font=("Segoe UI Semibold", 10)).pack(anchor="w")
        self.strategy_card_lbl = tk.Label(card, text="Smart Money", bg=CARD_BG, fg=GOLD, font=("Segoe UI Semibold", 9))
        self.strategy_card_lbl.pack(anchor="w", pady=(2, 0))
        self.setup_lbl = tk.Label(card, text="NO SETUP", bg=CARD_BG, fg=TEXT, font=("Segoe UI Semibold", 20))
        self.setup_lbl.pack(anchor="w", pady=(8, 0))
        self.grade_lbl = tk.Label(card, text="", bg=CARD_BG, fg=GOLD, font=("Segoe UI Semibold", 11))
        self.grade_lbl.pack(anchor="w")
        self.regime_lbl = tk.Label(card, text="MTF: —", bg=CARD_BG, fg=TEXT, font=("Segoe UI", 8), wraplength=310, justify="left")
        self.regime_lbl.pack(anchor="w", pady=(3, 2))
        self.quality_bar = ttk.Progressbar(card, style="Quality.Horizontal.TProgressbar", maximum=100, value=0)
        self.quality_bar.pack(fill="x", pady=(5, 2))
        self.prob_lbl = tk.Label(card, text="Историческая срабатываемость: н/д", bg=CARD_BG, fg=TEXT,
                                 font=("Segoe UI Semibold", 9))
        self.prob_lbl.pack(anchor="w", pady=(2, 3))
        self.detail = tk.Text(card, height=7, bg=CARD_BG, fg=WHITE, insertbackground=WHITE, bd=0,
                              font=("Consolas", 9), wrap="word")
        self.detail.pack(fill="x", pady=4)
        self.detail.config(state="disabled")
        ttk.Separator(card).pack(fill="x", pady=4)
        self.why = tk.Text(card, height=7, bg=CARD_BG, fg=TEXT, bd=0, font=("Segoe UI", 8), wrap="word")
        self.why.pack(fill="both", expand=True)
        self.why.config(state="disabled")
        tk.Label(card, text="Качество — confluence score. % по истории — статистика прошлых сигналов, не гарантия будущего результата.",
                 bg=CARD_BG, fg="#ef9a9a", font=("Segoe UI", 7), wraplength=310, justify="left").pack(anchor="w", pady=(4, 0))

    def _tree(self, parent, cols, heads, widths, height=7):
        holder = ttk.Frame(parent)
        holder.pack(fill="both", expand=True)
        tree = ttk.Treeview(holder, columns=cols, show="headings", height=height)
        for c, h, w in zip(cols, heads, widths):
            tree.heading(c, text=h)
            tree.column(c, width=w, minwidth=max(55, min(90, w // 2)), anchor="w" if c in ("title", "message") else "center", stretch=True)
        v = ttk.Scrollbar(holder, orient="vertical", command=tree.yview)
        hbar = ttk.Scrollbar(holder, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=v.set, xscrollcommand=hbar.set)
        tree.grid(row=0, column=0, sticky="nsew")
        v.grid(row=0, column=1, sticky="ns")
        hbar.grid(row=1, column=0, sticky="ew")
        holder.grid_rowconfigure(0, weight=1)
        holder.grid_columnconfigure(0, weight=1)
        return tree

    def _build_tables(self):
        cols = ("symbol", "strategy", "tf", "regime", "mtf", "align", "setup", "grade", "quality", "prob", "rr", "time", "news")
        self.scan_tree = self._tree(
            self.scan_tab, cols,
            ("Инструмент", "Стратегия", "TF", "Режим", "MTF", "Align", "Сигнал", "Класс", "Качество", "История", "RR", "Время", "Новости"),
            (110, 110, 55, 85, 85, 65, 75, 60, 80, 95, 60, 115, 80),
        )
        self.scan_tree.bind("<Double-1>", self._scanner_open)
        cols2 = ("time", "tf", "side", "grade", "quality", "prob", "entry", "stop", "target", "rr")
        self.log_tree = self._tree(
            self.log_tab, cols2,
            ("Время", "TF", "Side", "Класс", "Качество", "История", "Entry", "SL", "TP", "RR"),
            (130, 55, 65, 60, 80, 110, 100, 100, 100, 60),
        )
        self.trade_tree = self._tree(
            self.trade_tab,
            ("time", "mode", "strategy", "symbol", "side", "volume", "status", "order", "price", "sl", "tp", "message"),
            ("Время", "Режим", "Стратегия", "Инструмент", "Side", "Lot", "Статус", "Order", "Цена", "SL", "TP", "Сообщение"),
            (130, 65, 105, 100, 65, 70, 85, 85, 90, 90, 90, 260),
        )
        self.alert_tree = self._tree(
            self.alert_tab,
            ("time", "type", "symbol", "tf", "quality", "message"),
            ("Время", "Тип", "Инструмент", "TF", "Качество", "Сообщение"),
            (130, 85, 100, 55, 80, 480),
        )
        self.cal_tree = self._tree(
            self.cal_tab,
            ("time", "country", "title", "impact", "previous", "forecast"),
            ("Время", "Страна", "Событие", "Impact", "Prev", "Forecast"),
            (120, 70, 380, 70, 90, 90),
        )


    # ---------- Portfolio Intelligence / analytics ----------
    def _build_portfolio_tab(self):
        outer = ttk.Frame(self.portfolio_tab, padding=10)
        outer.pack(fill="both", expand=True)
        outer.grid_columnconfigure(0, weight=1)
        outer.grid_rowconfigure(3, weight=1)
        ttk.Label(outer, text="PORTFOLIO INTELLIGENCE ENGINE", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        text = (
            "PIE находится над торговыми стратегиями. Он оценивает account drawdown, margin load, концентрацию по "
            "инструменту/кластеру, market regime, volatility, MTF alignment и качество/статус Genome. "
            "PIE может только уменьшить risk-budget или запретить НОВЫЙ риск — увеличить пользовательские hard limits он не может. "
            "Даже при BLOCK существующая корзина продолжает управляться: TP/SL/close/kill-switch остаются активны."
        )
        ttk.Label(outer, text=text, style="Muted.TLabel", wraplength=1150, justify="left").grid(row=1, column=0, sticky="ew", pady=(4, 8))
        bar = ttk.Frame(outer); bar.grid(row=2, column=0, sticky="ew", pady=(0, 7))
        ttk.Button(bar, text="Обновить решения", command=self._refresh_portfolio_table).pack(side="left", padx=(0, 5))
        self.portfolio_summary_lbl = ttk.Label(bar, text="PIE: ожидает live-решений", style="Muted.TLabel")
        self.portfolio_summary_lbl.pack(side="left", padx=8)
        holder = ttk.Frame(outer); holder.grid(row=3, column=0, sticky="nsew")
        holder.grid_rowconfigure(0, weight=1); holder.grid_columnconfigure(0, weight=1)
        cols=("time","symbol","strategy","cluster","regime","decision","score","mult","budget","reason")
        heads=("Время","Инструмент","Стратегия","Кластер","Режим","Решение","Score","Risk ×","Budget","Причина")
        widths=(130,90,120,100,80,100,65,65,100,440)
        self.portfolio_tree=ttk.Treeview(holder,columns=cols,show="headings",height=8)
        for c,h,w in zip(cols,heads,widths):
            self.portfolio_tree.heading(c,text=h); self.portfolio_tree.column(c,width=w,minwidth=55,anchor="w",stretch=True)
        vs=ttk.Scrollbar(holder,orient="vertical",command=self.portfolio_tree.yview)
        hs=ttk.Scrollbar(holder,orient="horizontal",command=self.portfolio_tree.xview)
        self.portfolio_tree.configure(yscrollcommand=vs.set,xscrollcommand=hs.set)
        self.portfolio_tree.grid(row=0,column=0,sticky="nsew"); vs.grid(row=0,column=1,sticky="ns"); hs.grid(row=1,column=0,sticky="ew")
        self._refresh_portfolio_table()

    def _build_analytics_tab(self):
        outer=ttk.Frame(self.analytics_tab,padding=10)
        outer.pack(fill="both",expand=True)
        outer.grid_columnconfigure(0,weight=1); outer.grid_rowconfigure(3,weight=1)
        ttk.Label(outer,text="FORENSIC TRADE JOURNAL / ДЕТАЛИЗИРОВАННЫЕ ОТЧЕТЫ",style="Section.TLabel").grid(row=0,column=0,sticky="w")
        ttk.Label(outer,text=(
            "Локальный SQLite-журнал сохраняет сигналы, Portfolio Intelligence решения, заявки/отказы и события корзин. "
            "Кнопка синхронизации дополнительно получает broker-confirmed закрытые сделки, включая фактический P/L, commission и storage/swap. "
            "Экспорт создает ZIP: report.html + CSV + JSON snapshot — удобно для дальнейшего анализа и улучшения алгоритмов."
        ),style="Muted.TLabel",wraplength=1150,justify="left").grid(row=1,column=0,sticky="ew",pady=(4,8))
        bar=ttk.Frame(outer); bar.grid(row=2,column=0,sticky="ew",pady=(0,7))
        ttk.Label(bar,text="Период, дней").pack(side="left")
        self.analytics_days_var=tk.StringVar(value=str(self.s.get("analytics_broker_sync_days",90)))
        ttk.Entry(bar,textvariable=self.analytics_days_var,width=7).pack(side="left",padx=(5,10))
        ttk.Button(bar,text="Синхронизировать broker history",command=self._sync_broker_history_ui).pack(side="left",padx=4)
        ttk.Button(bar,text="Экспорт детального отчета",style="Accent.TButton",command=self._export_detailed_report).pack(side="left",padx=4)
        ttk.Button(bar,text="Открыть папку отчетов",command=self._open_report_folder).pack(side="left",padx=4)
        ttk.Button(bar,text="Обновить журнал",command=self._refresh_analytics_tree).pack(side="left",padx=4)
        self.analytics_status_lbl=ttk.Label(outer,text=f"Analytics DB: {self.analytics.db_path}",style="Muted.TLabel")
        self.analytics_status_lbl.grid(row=4,column=0,sticky="w",pady=(5,0))
        holder=ttk.Frame(outer); holder.grid(row=3,column=0,sticky="nsew")
        holder.grid_rowconfigure(0,weight=1); holder.grid_columnconfigure(0,weight=1)
        cols=("utc","type","symbol","strategy","decision","regime","reason")
        heads=("UTC","Тип","Инструмент","Стратегия","Решение","Режим","Причина / сообщение")
        widths=(165,125,90,120,100,80,520)
        self.analytics_tree=ttk.Treeview(holder,columns=cols,show="headings",height=8)
        for c,h,w in zip(cols,heads,widths):
            self.analytics_tree.heading(c,text=h); self.analytics_tree.column(c,width=w,minwidth=60,anchor="w",stretch=True)
        vs=ttk.Scrollbar(holder,orient="vertical",command=self.analytics_tree.yview)
        hs=ttk.Scrollbar(holder,orient="horizontal",command=self.analytics_tree.xview)
        self.analytics_tree.configure(yscrollcommand=vs.set,xscrollcommand=hs.set)
        self.analytics_tree.grid(row=0,column=0,sticky="nsew"); vs.grid(row=0,column=1,sticky="ns"); hs.grid(row=1,column=0,sticky="ew")
        self._refresh_analytics_tree()

    def _refresh_analytics_tree(self):
        if not hasattr(self,"analytics_tree"): return
        for x in self.analytics_tree.get_children(): self.analytics_tree.delete(x)
        try: rows=self.analytics.recent_events(300)
        except Exception: rows=[]
        for r in rows:
            self.analytics_tree.insert("","end",values=(r.get("utc",""),r.get("event_type",""),r.get("symbol",""),r.get("strategy",""),r.get("decision",""),r.get("regime",""),r.get("reason","") or ""))

    def _refresh_portfolio_table(self):
        if not hasattr(self,"portfolio_tree"): return
        for x in self.portfolio_tree.get_children(): self.portfolio_tree.delete(x)
        rows=[]
        try:
            rows=[r for r in self.analytics.recent_events(500) if r.get("event_type")=="PORTFOLIO_DECISION"][:200]
        except Exception:
            pass
        allow=block=0
        for r in rows:
            try: payload=__import__('json').loads(r.get("payload_json") or "{}")
            except Exception: payload={}
            dec=str(r.get("decision") or "")
            allow += int(dec=="ALLOW"); block += int(dec.startswith("BLOCK"))
            self.portfolio_tree.insert("","end",values=(
                r.get("utc",""),r.get("symbol",""),r.get("strategy",""),payload.get("cluster",""),r.get("regime",""),dec,
                payload.get("score",""),f"{float(payload.get('risk_multiplier',0)):.2f}" if payload else "",
                f"{float(payload.get('adjusted_strategy_budget',0)):.2f}" if payload else "",r.get("reason","")
            ))
        if hasattr(self,"portfolio_summary_lbl"):
            self.portfolio_summary_lbl.config(text=f"Последние решения: {len(rows)} • ALLOW {allow} • BLOCK {block}")

    def _show_portfolio_decision(self, decision):
        self.last_portfolio_decisions[(decision.symbol,decision.strategy)] = decision
        self._refresh_portfolio_table()
        self._refresh_analytics_tree()

    def _record_portfolio_decision(self, decision, timeframe="", quality=None):
        if not bool(self.s.get("analytics_enabled",True)) or not bool(self.s.get("analytics_log_portfolio_decisions",True)):
            return
        d=decision.as_dict()
        key=f"PIE|{decision.symbol}|{decision.strategy}|{decision.allowed}|{decision.score}|{decision.reason}"
        recorded=self.analytics.record_event(
            "PORTFOLIO_DECISION",d,mode=self.connected_mode or self.mode.get().lower(),strategy=decision.strategy,
            symbol=decision.symbol,timeframe=timeframe,quality=quality,regime=decision.regime,
            decision="ALLOW" if decision.allowed else "BLOCK",reason=decision.reason,dedupe_key=key,min_interval_sec=180.0,
        )
        if recorded: self.q.put(("ok",("portfolio",decision),False))

    def _record_global_risk_decision(self, decision, strategy="", symbol="", timeframe=""):
        self.last_global_risk_decision = decision.as_dict()
        if not bool(self.s.get("analytics_enabled", True)):
            return
        try:
            payload = decision.as_dict()
            payload.update({"strategy": strategy, "symbol": symbol, "timeframe": timeframe})
            self.analytics.record_event(
                "GLOBAL_RISK_DECISION", payload,
                mode=self.connected_mode or self.mode.get().lower(), strategy=strategy,
                symbol=symbol, timeframe=timeframe, decision=decision.decision,
                reason=decision.reason,
                dedupe_key=f"GRK|{decision.decision}|{decision.reason[:160]}", min_interval_sec=30.0,
            )
        except Exception:
            pass

    def _store_execution_readiness(self, payload):
        if not isinstance(payload, dict) or not payload.get("key"):
            return
        self.execution_readiness[str(payload["key"])] = dict(payload)
        self.last_execution_readiness = dict(payload)
        if len(self.execution_readiness) > 1000:
            oldest = next(iter(self.execution_readiness))
            self.execution_readiness.pop(oldest, None)

    def _sync_broker_history_ui(self):
        if not self.connected or not self.client:
            messagebox.showinfo("Отчет","Для синхронизации broker-confirmed history сначала подключитесь к xAPI.")
            return
        try: days=max(1,int(float(self.analytics_days_var.get())))
        except Exception: days=90
        robot_only=bool(self.s.get("analytics_robot_trades_only",True))
        self._thread(lambda:("broker_sync",self.analytics.sync_broker_history(self.client,days,robot_only=robot_only)))

    def _active_algorithm_snapshot(self):
        rows=[]
        for pkg in self.algorithms.list():
            if pkg.active:
                rows.append({"package_id":pkg.package_id,"name":pkg.name,"version":pkg.version,"author":pkg.author,"base_strategy":pkg.base_strategy,"research":pkg.research,"routing":pkg.routing})
        return rows

    def _export_detailed_report(self):
        REPORT_DIR.mkdir(parents=True,exist_ok=True)
        default=REPORT_DIR / f"TechnoInvest_Trading_Report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
        path=filedialog.asksaveasfilename(parent=self,title="Экспорт детального торгового отчета",initialdir=str(REPORT_DIR),initialfile=default.name,defaultextension=".zip",filetypes=[("ZIP report","*.zip")])
        if not path: return
        try: days=max(1,int(float(self.analytics_days_var.get())))
        except Exception: days=90
        start=(datetime.now(timezone.utc)-timedelta(days=days)).isoformat()
        def worker():
            sync_rows=None
            if self.connected and self.client:
                try: sync_rows=self.analytics.sync_broker_history(self.client,days,robot_only=bool(self.s.get("analytics_robot_trades_only",True)))
                except Exception: sync_rows=None
            meta=self.analytics.export_report(path,settings_snapshot=self.s,active_algorithms=self._active_algorithm_snapshot(),start_utc=start)
            return "report_done",(path,meta,sync_rows)
        self._thread(worker)

    def _open_report_folder(self):
        REPORT_DIR.mkdir(parents=True,exist_ok=True)
        try:
            if sys.platform.startswith("win"): os.startfile(str(REPORT_DIR))
            elif sys.platform=="darwin": subprocess.Popen(["open",str(REPORT_DIR)])
            else: subprocess.Popen(["xdg-open",str(REPORT_DIR)])
        except Exception as e: messagebox.showerror("Reports",str(e))


    # ---------- portable algorithm packages (.tialgo) ----------
    def _build_algorithm_tab(self):
        outer = ttk.Frame(self.algo_tab, padding=10)
        outer.pack(fill="both", expand=True)
        outer.grid_columnconfigure(0, weight=1)
        outer.grid_rowconfigure(2, weight=1)

        ttk.Label(outer, text="БИБЛИОТЕКА ТОРГОВЫХ АЛГОРИТМОВ", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        info = (
            "Файл .tialgo — переносимый профиль одного из проверенных движков. Он может менять параметры стратегии, "
            "но не может включить REAL, сохранить пароль или повысить глобальные hard-risk лимиты. После активации "
            "профиль применяется сразу; автоторговля разоружается и требует нового подтверждения."
        )
        ttk.Label(outer, text=info, style="Muted.TLabel", wraplength=1100, justify="left").grid(row=1, column=0, sticky="ew", pady=(4, 8))

        holder = ttk.Frame(outer)
        holder.grid(row=2, column=0, sticky="nsew")
        holder.grid_columnconfigure(0, weight=1)
        holder.grid_rowconfigure(0, weight=1)
        cols = ("id", "name", "base", "version", "author", "status", "research")
        self.algo_tree = ttk.Treeview(holder, columns=cols, show="headings", height=8)
        headings = ("ID", "Название", "Движок", "Версия", "Автор", "Статус", "Research")
        widths = (220, 260, 130, 70, 150, 90, 190)
        for c, h, w in zip(cols, headings, widths):
            self.algo_tree.heading(c, text=h)
            self.algo_tree.column(c, width=w, minwidth=60, anchor="w", stretch=True)
        vs = ttk.Scrollbar(holder, orient="vertical", command=self.algo_tree.yview)
        hs = ttk.Scrollbar(holder, orient="horizontal", command=self.algo_tree.xview)
        self.algo_tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        self.algo_tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        hs.grid(row=1, column=0, sticky="ew")

        bar = ttk.Frame(outer)
        bar.grid(row=3, column=0, sticky="ew", pady=(8, 4))
        ttk.Button(bar, text="Импорт .tialgo", style="Accent.TButton", command=self._import_algorithm).pack(side="left", padx=(0, 5))
        ttk.Button(bar, text="Активировать", command=self._activate_algorithm).pack(side="left", padx=4)
        ttk.Button(bar, text="Деактивировать", command=self._deactivate_algorithm).pack(side="left", padx=4)
        ttk.Button(bar, text="Экспорт текущих настроек", command=self._export_current_algorithm).pack(side="left", padx=4)
        ttk.Button(bar, text="Открыть папку", command=self._open_algorithm_folder).pack(side="left", padx=4)
        ttk.Button(bar, text="Обновить", command=self._refresh_algorithm_tree).pack(side="left", padx=4)
        self.algo_status_lbl = ttk.Label(outer, text="", style="Muted.TLabel")
        self.algo_status_lbl.grid(row=4, column=0, sticky="w", pady=(4, 0))
        self._refresh_algorithm_tree()

    def _refresh_algorithm_tree(self):
        if not hasattr(self, "algo_tree"):
            return
        for item in self.algo_tree.get_children():
            self.algo_tree.delete(item)
        for pkg in self.algorithms.list():
            research_status = str(pkg.research.get("status", "")) if isinstance(pkg.research, dict) else ""
            self.algo_tree.insert("", "end", iid=pkg.package_id, values=(
                pkg.package_id, pkg.name, pkg.base_strategy, pkg.version, pkg.author,
                "ACTIVE" if pkg.active else "installed", research_status,
            ))
        if hasattr(self, "algo_status_lbl"):
            self.algo_status_lbl.config(text="Активные профили: " + self.algorithms.status_text())

    def _selected_algorithm_id(self):
        if not hasattr(self, "algo_tree"):
            return None
        sel = self.algo_tree.selection()
        return sel[0] if sel else None

    def _import_algorithm(self):
        path = filedialog.askopenfilename(
            parent=self, title="Импорт торгового алгоритма",
            filetypes=[("TechnoInvest algorithm", "*.tialgo"), ("Все файлы", "*.*")],
        )
        if not path:
            return
        try:
            pkg, ignored = self.algorithms.install(path)
            self._refresh_algorithm_tree()
            text = f"Импортирован: {pkg.name} v{pkg.version}\nДвижок: {pkg.base_strategy}"
            if ignored:
                text += "\n\nИз соображений безопасности проигнорированы параметры: " + ", ".join(ignored)
            messagebox.showinfo("Алгоритм", text)
        except Exception as e:
            messagebox.showerror("Алгоритм", str(e))

    def _sync_setting_widgets_from_state(self):
        if hasattr(self, "simple_profile_var"): self.simple_profile_var.set(str(self.s.get("simple_profile", "Умеренный")))
        if hasattr(self, "simple_horizon_var"): self.simple_horizon_var.set(str(self.s.get("simple_horizon", "Все таймфреймы")))
        if hasattr(self, "simple_risk_var"): self.simple_risk_var.set(str(self.s.get("simple_risk_level", "Средний")))
        if hasattr(self, "mtf_mode_var"): self.mtf_mode_var.set(str(self.s.get("mtf_mode", "TREND_FILTER")))
        if hasattr(self, "mtf_tf_vars"):
            selected=set(sanitize_timeframes(self.s.get("analysis_timeframes")))
            for tf,var in self.mtf_tf_vars.items(): var.set(tf in selected)
        if hasattr(self, "client_mtf_lbl"):
            self.client_mtf_lbl.config(text="MTF AUTO: " + ", ".join(sanitize_timeframes(self.s.get("analysis_timeframes"))))
        self._update_simple_status()
        # Update already-created settings widgets after an algorithm profile is activated.
        for key, var in getattr(self, "setting_vars", {}).items():
            if key in self.s:
                var.set(str(self.s[key]))
        for key, var in getattr(self, "text_vars", {}).items():
            if key in self.s:
                var.set(str(self.s[key]))
        for key, var in getattr(self, "bool_vars", {}).items():
            if key in self.s:
                var.set(bool(self.s[key]))
        for key, var in getattr(self, "choice_vars", {}).items():
            if key in self.s and key != "active_strategy":
                var.set(str(self.s[key]))
        if hasattr(self, "macro_tf"):
            self.macro_tf.set(period_name(int(self.s.get("macro_period", 1440))))
        if hasattr(self, "context_tf"):
            self.context_tf.set(period_name(int(self.s.get("context_period", 240))))
        if hasattr(self, "execution_tf"):
            self.execution_tf.set(period_name(int(self.s.get("execution_period", 15))))

    def _activate_algorithm(self):
        pid = self._selected_algorithm_id()
        if not pid:
            messagebox.showinfo("Алгоритм", "Выберите профиль в таблице.")
            return
        try:
            pkg = self.algorithms.activate(pid)
            self.s = self.algorithms.apply_active(self.s)
            enabled = list(self.s.get("enabled_strategies", []))
            if pkg.base_strategy not in enabled:
                enabled.append(pkg.base_strategy)
            self.s["enabled_strategies"] = enabled
            if hasattr(self, "strategy_enabled_vars") and pkg.base_strategy in self.strategy_enabled_vars:
                self.strategy_enabled_vars[pkg.base_strategy].set(True)
            self.strategy.set(pkg.base_strategy)
            self.s["active_strategy"] = pkg.base_strategy
            self._sync_setting_widgets_from_state()
            self.disarm_autotrade(silent=True)
            self._refresh_algorithm_tree()
            if self.connected:
                self.refresh_symbol()
            messagebox.showinfo(
                "Алгоритм активирован",
                f"{pkg.name} v{pkg.version}\n\nПараметры {pkg.base_strategy} применены. AUTO разоружен; "
                "для торговли необходимо повторно подтвердить ARM.",
            )
        except Exception as e:
            messagebox.showerror("Алгоритм", str(e))

    def _deactivate_algorithm(self):
        pid = self._selected_algorithm_id()
        if not pid:
            messagebox.showinfo("Алгоритм", "Выберите профиль в таблице.")
            return
        try:
            pkg = self.algorithms.deactivate(pid)
            # Restore persisted manual settings, then overlay any other still-active packages.
            self.s = self.algorithms.apply_active(load_settings())
            self._sync_setting_widgets_from_state()
            self.disarm_autotrade(silent=True)
            self._refresh_algorithm_tree()
            if self.connected:
                self.refresh_symbol()
            messagebox.showinfo("Алгоритм", f"Профиль {pkg.name} деактивирован. Восстановлены ручные настройки.")
        except Exception as e:
            messagebox.showerror("Алгоритм", str(e))

    def _export_current_algorithm(self):
        base = self._active_strategy()
        default_name = f"{base}_Herman_profile_v1.tialgo"
        path = filedialog.asksaveasfilename(
            parent=self, title="Экспорт профиля", defaultextension=".tialgo",
            initialfile=default_name,
            filetypes=[("TechnoInvest algorithm", "*.tialgo")],
        )
        if not path:
            return
        try:
            pkg = package_from_settings(
                base, self.s, name=f"{strategy_label(base)} — Herman custom",
                version="1.0", author="Herman Batts",
                description="Экспортировано из TechnoInvest Trading Lab 8.0.",
                research={"status": "USER_PROFILE_NOT_VALIDATED"},
            )
            save_package(pkg, path)
            messagebox.showinfo("Экспорт", f"Профиль сохранен:\n{path}")
        except Exception as e:
            messagebox.showerror("Экспорт", str(e))

    def _open_algorithm_folder(self):
        try:
            self.algorithms.library_dir.mkdir(parents=True, exist_ok=True)
            os.startfile(str(self.algorithms.library_dir))
        except Exception as e:
            messagebox.showerror("Папка", str(e))

    # ---------- research lab ----------

    def _build_genome_tab(self):
        sf = ScrollableFrame(self.genome_tab, padding=12)
        sf.pack(fill="both", expand=True)
        f = sf.inner
        f.grid_columnconfigure(0, weight=1)
        ttk.Label(f, text="STRATEGY GENOME / MARKET REGIME ENGINE", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        text = (
            "Strategy Genome определяет режим рынка (TREND / RANGE / HIGH_VOL), MTF alignment и относительную волатильность, "
            "после чего выбирает совместимый .tialgo для Herman Adaptive Recovery. Валидированные walk-forward/OOS пакеты всегда "
            "имеют приоритет над эвристическими. Если статистически валидированного профиля еще нет, Luiza AUTO использует "
            "прозрачное правило риска: HIGH_VOL/сильный тренд -> Slow, спокойный RANGE -> Agressive, остальное -> Neutral."
        )
        ttk.Label(f, text=text, style="Muted.TLabel", wraplength=1100, justify="left").grid(row=1, column=0, sticky="ew", pady=(4,10))

        controls = ttk.Frame(f)
        controls.grid(row=2, column=0, sticky="w", pady=(0,10))
        ttk.Label(controls, text="Luiza mode").pack(side="left")
        self.genome_style_var = tk.StringVar(value=str(self.s.get("genome_luiza_style","AUTO")))
        ttk.Combobox(controls, textvariable=self.genome_style_var, values=["AUTO","AGGRESSIVE","NEUTRAL","SLOW"], state="readonly", width=14).pack(side="left", padx=6)
        ttk.Button(controls, text="Применить в настройках", command=self._apply_genome_style).pack(side="left", padx=5)
        ttk.Button(controls, text="Проверить текущий инструмент", command=self._preview_genome).pack(side="left", padx=5)

        ttk.Label(f, text="Luiza presets в комплекте", style="Section.TLabel").grid(row=3, column=0, sticky="w", pady=(6,5))
        cols=("symbol","slow","neutral","aggressive","status")
        self.genome_tree=ttk.Treeview(f, columns=cols, show="headings", height=8)
        for c,h,w in zip(cols,("Инструмент","Luiza Slow","Luiza Neutral","Luiza Agressive","Research status"),(110,180,180,180,250)):
            self.genome_tree.heading(c,text=h); self.genome_tree.column(c,width=w,anchor="w",stretch=True)
        self.genome_tree.grid(row=4,column=0,sticky="nsew")
        for sym in ("US500","US100","GOLD","USDJPY","GBPUSD","EURUSD","DE40"):
            self.genome_tree.insert("","end",values=(sym,"✓","✓","✓","HEURISTIC_UNVALIDATED"))

        self.genome_preview_lbl = ttk.Label(f, text="Текущий выбор Genome: —", style="Muted.TLabel", wraplength=1100, justify="left")
        self.genome_preview_lbl.grid(row=5,column=0,sticky="ew",pady=(10,4))
        warn=(
            "Важно: 21 встроенный профиль Luiza является стартовым исследовательским набором, а не результатом уже выполненного 20-летнего OOS-теста. "
            "Когда Research Lab экспортирует пакет со stability_score и WALK_FORWARD_TICK_VALIDATED/OOS metadata, Genome автоматически поставит его выше эвристического профиля."
        )
        tk.Label(f,text=warn,bg=BG,fg="#ef9a9a",wraplength=1100,justify="left",font=("Segoe UI",9)).grid(row=6,column=0,sticky="ew",pady=(4,0))

    def _apply_genome_style(self):
        self.s["genome_luiza_style"] = self.genome_style_var.get().upper()
        if hasattr(self, "choice_vars") and "genome_luiza_style" in self.choice_vars:
            self.choice_vars["genome_luiza_style"].set(self.s["genome_luiza_style"])
        self.disarm_autotrade(silent=True)
        if self.connected:
            self.refresh_symbol()

    def _preview_genome(self):
        if not self.last_analysis:
            self.genome_preview_lbl.config(text="Сначала загрузите график/подключитесь к xAPI, чтобы определить режим рынка.")
            return
        sym=self.symbol.get().strip()
        decision=genome_select_package(self.algorithms,sym,self.last_analysis.execution_tf,self.last_analysis,self.genome_style_var.get(),"HERMAN_RECOVERY")
        if decision.package:
            self.genome_preview_lbl.config(text=f"{sym}: {decision.package.name} • validated={decision.validated} • {decision.reason}")
        else:
            self.genome_preview_lbl.config(text=f"{sym}: {decision.reason}")

    def _build_research_tab(self):
        sf = ScrollableFrame(self.research_tab, padding=12)
        sf.pack(fill="both", expand=True)
        f = sf.inner
        f.grid_columnconfigure(0, weight=1)
        ttk.Label(f, text="RESEARCH LAB — 20Y / TICK EXECUTION", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        text = (
            "Research Lab отделен от live-движка. Он умеет строить свечи из внешних Bid/Ask ticks, "
            "искать сигналы без использования будущих higher-timeframe данных, а затем проверять Entry/SL/TP "
            "по реальному порядку тиков. Для длинных оптимизаций используется двухэтапный процесс: быстрый bar-screening "
            "кандидатов и точная tick-validation лучших наборов параметров."
        )
        ttk.Label(f, text=text, style="Muted.TLabel", wraplength=1100, justify="left").grid(row=1, column=0, sticky="ew", pady=(5, 8))

        warn = (
            "Важно: xAPI не предоставляет 20-летнюю историю тиков. В этой версии Research Lab принимает внешние tick CSV. "
            "Опциональный загрузчик использует dukascopy-node. Для DE40 в этом источнике история начинается позже, поэтому "
            "полные 20 лет для DE40 потребуют другого лицензированного массива данных."
        )
        tk.Label(f, text=warn, bg=BG, fg="#ef9a9a", wraplength=1100, justify="left", font=("Segoe UI", 9)).grid(row=2, column=0, sticky="ew", pady=(0, 9))

        buttons = ttk.Frame(f)
        buttons.grid(row=3, column=0, sticky="w", pady=5)
        ttk.Button(buttons, text="Открыть Research Lab", style="Accent.TButton", command=self._launch_research_lab).pack(side="left", padx=(0,5))
        ttk.Button(buttons, text="Загрузчик tick data", command=self._launch_tick_downloader).pack(side="left", padx=5)
        ttk.Button(buttons, text="Папка Research Data", command=self._open_research_data).pack(side="left", padx=5)

        ttk.Label(f, text="Целевая вселенная исследования", style="Section.TLabel").grid(row=4, column=0, sticky="w", pady=(14, 5))
        universe = (
            "US100 • US500 • EURUSD • GBPUSD • USDJPY • DE40 • GOLD\n"
            "Базовый горизонт: до 20 лет там, где поставщик tick data реально имеет такую глубину. "
            "Результаты должны оцениваться walk-forward, отдельно по инструментам и рыночным режимам; единого 'идеального' "
            "набора параметров без out-of-sample проверки программа не присваивает."
        )
        ttk.Label(f, text=universe, style="Muted.TLabel", wraplength=1100, justify="left").grid(row=5, column=0, sticky="ew")

        ttk.Label(f, text="Выход исследования", style="Section.TLabel").grid(row=6, column=0, sticky="w", pady=(14, 5))
        out = (
            "• metrics.csv / trades.csv / equity.csv\n"
            "• train / validation / out-of-sample статистика\n"
            "• Max Drawdown, Profit Factor, Expectancy, Win Rate, Average R, число сделок\n"
            "• лучший устойчивый набор параметров, а не максимум исторической прибыли\n"
            "• автоматически экспортируемый .tialgo профиль с метаданными backtest"
        )
        ttk.Label(f, text=out, style="Muted.TLabel", justify="left").grid(row=7, column=0, sticky="w")

    def _research_data_dir(self):
        p = self.algorithms.library_dir.parent / "research_data"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _launch_research_lab(self):
        try:
            if getattr(sys, "frozen", False):
                exe = Path(sys.executable).resolve().parent / "TechnoInvestResearchLab.exe"
                if not exe.exists():
                    raise FileNotFoundError(f"Research helper not found: {exe}")
                subprocess.Popen([str(exe)], cwd=str(exe.parent))
            else:
                subprocess.Popen([sys.executable, str(ROOT / "research_lab_gui.py")], cwd=str(ROOT))
        except Exception as e:
            messagebox.showerror("Research Lab", str(e))

    def _launch_tick_downloader(self):
        try:
            if getattr(sys, "frozen", False):
                exe = Path(sys.executable).resolve().parent / "TechnoInvestTickDownloader.exe"
                if not exe.exists():
                    raise FileNotFoundError(f"Tick downloader helper not found: {exe}")
                subprocess.Popen([str(exe)], cwd=str(exe.parent))
            else:
                subprocess.Popen([sys.executable, str(ROOT / "download_20y_ticks.py")], cwd=str(ROOT))
        except Exception as e:
            messagebox.showerror("Tick downloader", str(e))

    def _open_research_data(self):
        try:
            os.startfile(str(self._research_data_dir()))
        except Exception as e:
            messagebox.showerror("Research Data", str(e))

    def _section(self, f, row, text):
        ttk.Separator(f).grid(row=row, column=0, columnspan=4, sticky="ew", pady=(12, 7))
        ttk.Label(f, text=text, style="Section.TLabel").grid(row=row + 1, column=0, columnspan=4, sticky="w", pady=(0, 5))
        return row + 2

    def _build_settings_tab(self):
        sf = ScrollableFrame(self.set_tab, padding=12)
        sf.pack(fill="both", expand=True)
        f = sf.inner
        f.grid_columnconfigure(1, weight=1)
        f.grid_columnconfigure(3, weight=1)
        self.setting_vars = {}
        self.text_vars = {}
        self.bool_vars = {}
        self.choice_vars = {}
        self.strategy_enabled_vars = {}
        self.strategy_weight_vars = {}
        row = 0

        def field(key, label, tip):
            nonlocal row
            ttk.Label(f, text=label).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
            v = tk.StringVar(value=str(self.s[key]))
            self.setting_vars[key] = v
            ttk.Entry(f, textvariable=v, width=14).grid(row=row, column=1, sticky="ew", pady=4, padx=(0, 18))
            ttk.Label(f, text=tip, style="Muted.TLabel", wraplength=480, justify="left").grid(row=row, column=2, columnspan=2, sticky="w", pady=4)
            row += 1

        def text_field(key, label, tip):
            nonlocal row
            ttk.Label(f, text=label).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
            v = tk.StringVar(value=str(self.s[key]))
            self.text_vars[key] = v
            ttk.Entry(f, textvariable=v, width=22).grid(row=row, column=1, sticky="ew", pady=4, padx=(0, 18))
            ttk.Label(f, text=tip, style="Muted.TLabel", wraplength=480, justify="left").grid(row=row, column=2, columnspan=2, sticky="w", pady=4)
            row += 1

        def check(key, label, tip):
            nonlocal row
            v = tk.BooleanVar(value=bool(self.s[key]))
            self.bool_vars[key] = v
            ttk.Checkbutton(f, text=label, variable=v).grid(row=row, column=0, columnspan=2, sticky="w", pady=4)
            ttk.Label(f, text=tip, style="Muted.TLabel", wraplength=480, justify="left").grid(row=row, column=2, columnspan=2, sticky="w", pady=4)
            row += 1

        def choice(key, label, values, tip, width=18):
            nonlocal row
            ttk.Label(f, text=label).grid(row=row, column=0, sticky="w", pady=4)
            v = tk.StringVar(value=str(self.s[key]))
            self.choice_vars[key] = v
            ttk.Combobox(f, textvariable=v, values=list(values), state="readonly", width=width).grid(row=row, column=1, sticky="w", pady=4)
            ttk.Label(f, text=tip, style="Muted.TLabel", wraplength=480, justify="left").grid(row=row, column=2, columnspan=2, sticky="w", pady=4)
            row += 1
            return v

        row = self._section(f, row, "СТРАТЕГИИ И ПОРТФЕЛЬНЫЙ РЕЖИМ")
        ttk.Label(f, text="Стратегия на графике").grid(row=row, column=0, sticky="w", pady=4)
        self.choice_vars["active_strategy"] = self.strategy
        ttk.Combobox(f, textvariable=self.strategy, values=list(VALID_STRATEGIES),
                     state="readonly", width=20).grid(row=row, column=1, sticky="w", pady=4)
        ttk.Label(f, text="Выбор здесь определяет только текущий график. В портфельном режиме несколько стратегий могут одновременно мониторить и торговать на одном аккаунте.",
                  style="Muted.TLabel", wraplength=480, justify="left").grid(row=row, column=2, columnspan=2, sticky="w", pady=4)
        row += 1
        check("multi_strategy_enabled", "Разрешить несколько стратегий на одном аккаунте", "При включении AUTO/Scanner работают все отмеченные ниже стратегии. Их сделки разделяются strategy-aware комментариями и лимитами.")

        enabled_now = set(str(x).upper() for x in self.s.get("enabled_strategies", []))
        ttk.Label(f, text="Активные стратегии AUTO").grid(row=row, column=0, sticky="nw", pady=4)
        box = ttk.Frame(f)
        box.grid(row=row, column=1, sticky="w", pady=4)
        for i, (key, title) in enumerate((("SMART_MONEY","Smart Money"),("OLD_MONEY","Old Money"),("GRID_MARTINGALE","Grid Martingale"),("HERMAN_RECOVERY","Herman Recovery"),("LUIZA","Luiza Strategy"))):
            v = tk.BooleanVar(value=key in enabled_now)
            self.strategy_enabled_vars[key] = v
            ttk.Checkbutton(box, text=title, variable=v).grid(row=0, column=i, sticky="w", padx=(0, 10))
        ttk.Label(f, text="Можно одновременно включить SMC + Old Money + Grid + Herman Recovery. Глобальные лимиты позиций/маржи продолжают действовать на весь аккаунт.", style="Muted.TLabel", wraplength=480, justify="left").grid(row=row, column=2, columnspan=2, sticky="w", pady=4)
        row += 1

        row = self._section(f, row, "АВТОРИСК ОТ УКАЗАННОГО ДЕПОЗИТА")
        check("auto_risk_from_deposit", "Рассчитывать риск от указанного депозита", "Расчетный капитал может отличаться от фактического equity. Если выключено, для risk_pct используется equity аккаунта.")
        field("reference_deposit", "Расчетный депозит", "Капитал-база для автоматического риска и размера позиции, например 10 000 USD/EUR в валюте счета.")
        field("portfolio_risk_pct", "Риск портфеля на цикл, %", "Общий риск-бюджет, который распределяется между включенными стратегиями. Это не обещание максимального фактического убытка при гэпах/проскальзывании.")
        field("portfolio_risk_hard_cap_pct", "Жесткий cap портфельного риска, %", "Программа не позволит portfolio_risk_pct быть выше этого значения.")
        choice("risk_allocation_mode", "Распределение риска", ["equal", "weights"], "equal делит бюджет поровну; weights — пропорционально весам ниже.")
        ttk.Label(f, text="Веса стратегий").grid(row=row, column=0, sticky="w", pady=4)
        wbox = ttk.Frame(f); wbox.grid(row=row, column=1, sticky="w", pady=4)
        weights = self.s.get("strategy_risk_weights", {})
        for i, key in enumerate(VALID_STRATEGIES):
            ttk.Label(wbox, text={"SMART_MONEY":"SMC","OLD_MONEY":"OLD","GRID_MARTINGALE":"GRID","HERMAN_RECOVERY":"HARE","LUIZA":"LUIZA"}[key]).grid(row=0, column=i*2, padx=(0,3))
            v = tk.StringVar(value=str(weights.get(key, 1.0)))
            self.strategy_weight_vars[key] = v
            ttk.Entry(wbox, textvariable=v, width=6).grid(row=0, column=i*2+1, padx=(0,8))
        ttk.Label(f, text="Например 1 / 1 / 0.5 / 0.5 даст Grid и HARE меньший risk-budget, чем направленным стратегиям. В режиме equal эти поля не используются.", style="Muted.TLabel", wraplength=480, justify="left").grid(row=row, column=2, columnspan=2, sticky="w", pady=4)
        row += 1

        row = self._section(f, row, "PORTFOLIO INTELLIGENCE ENGINE")
        check("portfolio_intelligence_enabled", "Включить Portfolio Intelligence", "PIE оценивает концентрацию, regime/volatility, MTF, account DD и margin load. Может только снизить или заблокировать новый риск, но не повысить hard limits.")
        field("portfolio_max_cluster_baskets", "Max корзин в кластере", "Логические корзины/стратегии считаются по кластерам: US500+US100, USD FX majors, DE40, GOLD и т.д. Recovery levels одной корзины не считаются отдельными системами.")
        field("portfolio_max_symbol_strategies", "Max стратегий на инструмент", "Ограничивает одновременное наложение разных алгоритмов на один символ.")
        field("portfolio_drawdown_brake_pct", "Account DD brake, %", "При превышении PIE уменьшает новый risk-budget примерно вдвое.")
        field("portfolio_drawdown_stop_pct", "Account DD stop new risk, %", "При превышении новый риск блокируется. Существующие позиции продолжают управляться/закрываться.")
        field("portfolio_margin_brake_pct", "Margin-use brake, %", "При высокой загрузке маржи новый risk-budget автоматически сокращается.")
        field("portfolio_margin_stop_pct", "Margin-use stop new risk, %", "Выше уровня PIE запрещает новый риск до разгрузки счета.")
        field("portfolio_high_vol_ratio", "HIGH_VOL threshold, x", "Порог относительной волатильности для защитного режима Portfolio Intelligence.")
        check("portfolio_block_recovery_start_high_vol", "Не стартовать новые Grid/HARE в HIGH_VOL", "Уже открытая корзина продолжает работать под hard stop/TP; запрет относится только к новому старту.")
        field("portfolio_min_risk_multiplier", "Minimum PIE risk multiplier", "Если совокупные факторы снижают разрешенный риск ниже этого множителя, новый риск блокируется полностью. Диапазон 0..1.")

        row = self._section(f, row, "FORENSIC LOGGING / ОТЧЕТЫ")
        check("analytics_enabled", "Вести детализированный analytics-журнал", "SQLite audit trail: сигналы, portfolio decisions, заявки, отказы, Grid/HARE actions. Ошибка телеметрии не должна блокировать safety/execution flow.")
        field("analytics_broker_sync_days", "Broker history sync, дней", "Период по умолчанию для подтягивания фактических закрытых сделок в отчет.")
        check("analytics_robot_trades_only", "В отчетах только сделки робота", "Фильтр по customComment TechnoInvest. Ручные/внешние позиции при этом все равно учитываются Portfolio Intelligence как концентрация.")
        check("analytics_log_portfolio_decisions", "Логировать решения PIE", "Сохраняет причины ALLOW/BLOCK, risk multiplier, regime, cluster, DD и margin state для последующего анализа.")

        row = self._section(f, row, "MULTI-TIMEFRAME И SMART MONEY")
        check("mtf_enabled", "Использовать Multi-Timeframe контекст", "Macro + Context + Signal TF формируют общий bias и alignment.")
        check("adaptive_regime", "Адаптировать фильтры к режиму рынка", "HIGH_VOL и RANGE делают входы строже; базовая логика SMC не меняется.")
        check("strategy_genome_enabled", "Strategy Genome: автоматически выбирать Luiza .tialgo", "Для Herman Recovery выбирает пакет по instrument + TF + market regime + volatility. Validated OOS пакеты имеют приоритет.")
        choice("genome_luiza_style", "Luiza risk style", ["AUTO", "AGGRESSIVE", "NEUTRAL", "SLOW"], "AUTO сам снижает риск в HIGH_VOL/сильном тренде и допускает более активный профиль в спокойном RANGE.")
        check("genome_require_validated", "Genome: использовать только validated пакеты", "Если включено, HEURISTIC_UNVALIDATED Luiza profiles не применяются автоматически.")
        check("genome_preserve_user_timeframes", "Genome: сохранять выбранные пользователем TF", "Пакет меняет параметры HARE, но не переключает Macro/Context/Signal TF во время live scan.")
        field("history_days_macro", "История Macro, дней", "Для D1/W1/MN1 приложение при необходимости автоматически берет более длинный минимум.")
        field("history_days_context", "История Context, дней", "Для H4/H1. Учитывайте ограничения глубины xAPI.")
        field("history_days_execution", "История M1-M30, дней", "Для младших TF приложение ограничивает запрос 30 днями.")
        field("min_rr", "Минимальный RR", "Фильтр отображаемых SMC сигналов.")
        field("min_quality_score", "Мин. качество, %", "90=A+, 80=A, 70=B, 60=C.")
        field("displacement_atr", "Displacement × ATR", "Минимальный импульс относительно ATR.")
        field("stop_buffer_atr", "Stop buffer × ATR", "Буфер за структурой.")
        field("swing_left", "Swing left", "Свечей слева для pivot.")
        field("swing_right", "Swing right", "Свечей справа для подтверждения pivot.")
        field("atr_period", "ATR period", "Период ATR.")
        field("max_retrace_bars", "Max retrace bars", "Сколько свечей ждать возврат в FVG/OB.")
        field("max_signal_age_bars", "Актуальность сигнала", "Максимальный возраст текущего сетапа в барах Signal TF.")

        row = self._section(f, row, "OLD MONEY — TREND / PULLBACK")
        field("old_fast_ema", "Fast EMA", "Быстрая EMA для определения устойчивого тренда.")
        field("old_slow_ema", "Slow EMA", "Медленная EMA; по умолчанию 200.")
        field("old_pullback_ema", "Pullback EMA", "Средняя, к которой ожидается коррекция перед входом.")
        field("old_rsi_period", "Old Money RSI period", "Период RSI для подтверждения восстановления momentum.")
        field("old_rsi_long_trigger", "RSI LONG trigger", "Восстановление RSI вверх через этот уровень.")
        field("old_rsi_short_trigger", "RSI SHORT trigger", "Восстановление RSI вниз через этот уровень.")
        field("old_pullback_atr", "Pullback tolerance × ATR", "Допустимая зона возврата к Pullback EMA.")
        field("old_stop_atr", "Old Money Stop × ATR", "Дополнительный ATR-буфер структурного стопа.")
        field("old_min_rr", "Old Money min RR", "Минимальная расчетная доходность к риску.")
        field("old_min_quality", "Old Money min quality", "Минимальный класс сигнала.")
        field("old_slope_bars", "Slow EMA slope bars", "На скольких барах проверяется наклон медленной EMA.")
        field("old_swing_lookback", "Swing lookback", "Окно для структурного Stop Loss.")
        check("old_allow_short", "Разрешить SHORT в Old Money", "Можно отключить, если стратегия должна работать только в LONG.")

        row = self._section(f, row, "GRID MARTINGALE — ПРОФИЛЬ И ТИП СЕТКИ")
        profile_var = choice("grid_profile", "Профиль Grid", ["CONSERVATIVE", "MODERATE", "AGGRESSIVE", "CUSTOM"], "Готовые профили меняют multiplier, уровни, лимит basket loss, margin, spread и Fibonacci ladder.")
        spacing_var = choice("grid_spacing_mode", "Способ построения сетки", ["ATR", "FIBONACCI"], "ATR — равномерный шаг в ATR. FIBONACCI — L1/L2/... открываются на adverse Fibonacci-отступах от первой сделки, рассчитанных от диапазона lookback.")
        field("grid_fib_lookback", "Fibonacci lookback, баров", "Диапазон Highest High − Lowest Low за это окно используется как база Fibonacci grid.")
        text_field("grid_fib_ratios", "Fibonacci уровни", "Через запятую: например 0.236,0.382,0.618,0.786. L0 — стартовая сделка, далее L1/L2/... по этим коэффициентам.")
        field("grid_boll_period", "Bollinger period", "Период средней для стартового mean-reversion сигнала.")
        field("grid_boll_std", "Bollinger σ", "Отклонение для начального экстремума.")
        field("grid_rsi_period", "Grid RSI period", "RSI используется только для старта новой корзины.")
        field("grid_rsi_long", "Grid RSI LONG", "Порог перепроданности для LONG корзины.")
        field("grid_rsi_short", "Grid RSI SHORT", "Порог перекупленности для SHORT корзины.")
        check("grid_allow_countertrend", "Разрешить Grid против MTF тренда", "Повышает риск; aggressive preset включает, conservative/moderate — нет.")
        field("grid_min_quality", "Grid seed min quality", "Минимальное качество стартового сигнала новой корзины.")
        field("grid_base_lot", "Grid base lot", "Используется как fallback. При deposit-auto Grid может рассчитать L0 так, чтобы проектный whole-basket loss укладывался в выделенный риск-бюджет.")
        field("grid_multiplier", "Martingale multiplier", "Множитель следующего уровня. Бесконечное удвоение не поддерживается.")
        field("grid_multiplier_hard_cap", "Multiplier hard cap", "Жесткий верхний предел множителя, максимум 2.0.")
        field("grid_max_levels", "Max grid levels", "Жесткий предел количества позиций в одной корзине.")
        field("grid_max_total_positions", "Max total Grid positions", "Общий лимит Grid-позиций по аккаунту.")
        field("grid_spacing_atr", "ATR spacing", "Используется только при grid_spacing_mode=ATR.")
        field("grid_target_atr", "Basket target × ATR", "Общий TP от средневзвешенной цены корзины.")
        field("grid_hard_stop_atr", "Hard stop × ATR", "Общий hard SL якорится к первой позиции и не отодвигается дальше.")
        field("grid_max_lot", "Grid max lot", "Максимальный объем одного уровня независимо от множителя.")
        field("grid_max_basket_loss_pct", "Max basket loss, % equity", "Дополнительный kill-switch профиля. При deposit-risk применяется более строгий из доступных лимитов.")
        field("grid_max_margin_use_pct", "Grid max free margin, %", "Максимальная доля свободной маржи для нового уровня.")
        field("grid_max_spread_pct", "Grid max spread, %", "При большем spread новый уровень не открывается.")
        check("grid_pause_news", "Не добавлять уровни около high-impact новостей", "Открытые позиции остаются под broker-side SL/TP, но усреднение ставится на паузу.")
        check("grid_risk_from_deposit", "Grid: рассчитывать L0 из депозитного risk-budget", "Оценивает проектный убыток всей запланированной корзины до hard stop через getProfitCalculation и подбирает L0. Гэпы/проскальзывание могут увеличить фактический убыток.")

        def apply_profile_ui():
            profile = profile_var.get().upper()
            if profile == "CUSTOM":
                return
            tmp = dict(self.s)
            apply_grid_profile(tmp, profile)
            for k, val in tmp.items():
                if k in self.setting_vars and k.startswith("grid_"):
                    self.setting_vars[k].set(str(val))
                if k in self.text_vars and k.startswith("grid_"):
                    self.text_vars[k].set(str(val))
                if k in self.bool_vars and k.startswith("grid_"):
                    self.bool_vars[k].set(bool(val))
            messagebox.showinfo("Grid profile", f"Параметры профиля {profile} загружены в форму. Нажмите 'Сохранить настройки' для применения.")

        ttk.Button(f, text="Применить профиль Grid", command=apply_profile_ui).grid(row=row, column=0, columnspan=2, sticky="w", pady=(6, 2))
        ttk.Label(f, text="Conservative: меньший multiplier/риск и меньше уровней. Moderate: базовый профиль. Aggressive: больше уровней/объема и более широкий риск-бюджет — самый рискованный.", style="Muted.TLabel", wraplength=480, justify="left").grid(row=row, column=2, columnspan=2, sticky="w", pady=(6, 2))
        row += 1

        row = self._section(f, row, "HERMAN ADAPTIVE RECOVERY / LEGACY LUIZA PROFILES")
        choice("hare_entry_model", "Entry Engine", ["AUTO", "BOLLINGER", "FRACTAL", "SMART_MONEY", "HYBRID"], "AUTO: RANGE->Bollinger, TREND->Smart Money, HIGH_VOL->Hybrid. Entry logic отделена от геометрии recovery-сетки.")
        choice("hare_spacing_mode", "Recovery spacing", ["ATR", "FIBONACCI"], "ATR — адаптивный равномерный шаг. FIBONACCI — уровни adverse recovery от диапазона lookback.")
        choice("hare_volume_mode", "Volume mode", ["LINEAR", "PROGRESSIVE"], "LINEAR держит одинаковый объем; PROGRESSIVE использует ограниченный multiplier.")
        check("hare_allow_long", "HARE: разрешить LONG", "Можно исследовать LONG и SHORT отдельно.")
        check("hare_allow_short", "HARE: разрешить SHORT", "Можно отключить направление, если Research показывает асимметрию.")
        check("hare_allow_countertrend", "HARE: разрешить countertrend recovery", "Высокий tail risk. Luiza presets по умолчанию не разрешают контртрендовое усреднение.")
        field("hare_min_quality", "HARE min seed quality", "Минимальное качество стартового recovery-сигнала.")
        field("hare_boll_period", "HARE Bollinger period", "Mean-reversion модель для RANGE.")
        field("hare_boll_std", "HARE Bollinger sigma", "Чем выше, тем реже и дальше от средней старт корзины.")
        field("hare_rsi_period", "HARE RSI period", "RSI для Bollinger/Fractal seed filters.")
        field("hare_rsi_long", "HARE RSI LONG", "Порог перепроданности Bollinger entry.")
        field("hare_rsi_short", "HARE RSI SHORT", "Порог перекупленности Bollinger entry.")
        field("hare_fractal_left", "Fractal left", "Pivot confirmation left bars.")
        field("hare_fractal_right", "Fractal right", "Pivot confirmation right bars; избегает repaint после подтверждения.")
        field("hare_fractal_rsi_long", "Fractal RSI LONG", "Дополнительный фильтр fractal sweep/reclaim.")
        field("hare_fractal_rsi_short", "Fractal RSI SHORT", "Дополнительный фильтр fractal sweep/reject.")
        field("hare_smc_displacement_atr", "HARE SMC displacement", "Минимальный displacement для Smart Money seed внутри recovery engine.")
        field("hare_smc_min_rr", "HARE SMC min RR", "Фильтр самого seed, а не basket return probability.")
        field("hare_smc_max_retrace_bars", "HARE SMC retrace bars", "Сколько ждать возврат в FVG/OB для Smart Money seed.")
        field("hare_hybrid_window_bars", "Hybrid window bars", "Максимальное расстояние между подтверждениями разных entry models.")
        field("hare_hybrid_min_models", "Hybrid min models", "Сколько моделей должны согласиться для HYBRID seed.")
        field("hare_base_lot", "HARE fallback base lot", "При Deposit Auto используется только fallback; основной L0 рассчитывается из projected basket loss.")
        field("hare_multiplier", "HARE progressive multiplier", "Используется только при PROGRESSIVE. Luiza caps не допускают unlimited doubling.")
        field("hare_multiplier_hard_cap", "HARE multiplier hard cap", "Жесткий предел прогрессии; для Luiza максимум 1.70.")
        field("hare_max_levels", "HARE max recovery levels", "Жесткое ограничение числа позиций корзины.")
        field("hare_max_total_positions", "HARE max total positions", "Глобальный лимит HARE-позиций по аккаунту.")
        field("hare_spacing_atr", "HARE ATR spacing", "Используется при ATR spacing.")
        field("hare_fib_lookback", "HARE Fibonacci lookback", "Диапазон для Fibonacci recovery ladder.")
        text_field("hare_fib_ratios", "HARE Fibonacci ratios", "Например 0.236,0.382,0.618,0.786.")
        check("hare_rollback_enabled", "Rollback confirmation перед усреднением", "После достижения уровня новый ордер не открывается сразу: робот ждет обратный откат.")
        field("hare_rollback_atr", "Rollback confirmation × ATR", "Минимальный возврат от adverse extreme до добавления уровня.")
        check("hare_rollback_candle", "Требовать reversal candle для rollback", "LONG: бычья свеча; SHORT: медвежья.")
        field("hare_target_atr", "HARE base basket target × ATR", "TP от weighted average entry.")
        field("hare_target_decay_per_level", "Target decay per level", "С ростом числа позиций basket TP приближается к средней цене, но не ниже min target.")
        field("hare_min_target_atr", "HARE minimum target × ATR", "Нижний предел динамического TP.")
        field("hare_hard_stop_atr", "HARE hard stop × ATR", "Якорится к первой позиции и не отодвигается дальше.")
        field("hare_max_lot", "HARE max lot per level", "Жесткий лимит объема одной позиции.")
        field("hare_max_basket_loss_pct", "HARE max basket loss, % equity", "Kill-switch корзины; применяется вместе с portfolio risk budget.")
        field("hare_max_margin_use_pct", "HARE max free margin use, %", "Лимит для нового recovery level.")
        field("hare_max_spread_pct", "HARE max spread, %", "При большем spread новый уровень блокируется.")
        check("hare_pause_news", "HARE: пауза уровней около high-impact news", "Broker-side SL/TP остаются; новые усреднения временно не добавляются.")
        check("hare_risk_from_deposit", "HARE: рассчитывать L0 из deposit risk budget", "Моделирует потерю всей запланированной корзины до hard stop и подбирает L0.")

        ttk.Label(f, text="Luiza profiles", style="Muted.TLabel").grid(row=row, column=0, sticky="w", pady=(6,2))
        ttk.Label(f, text="21 bundled .tialgo: US500, US100, GOLD, USDJPY, GBPUSD, EURUSD, DE40 × Luiza Agressive / Neutral / Slow. Это стартовые heuristic presets до 20Y walk-forward/tick validation.", style="Muted.TLabel", wraplength=760, justify="left").grid(row=row, column=1, columnspan=3, sticky="w", pady=(6,2))
        row += 1

        row = self._section(f, row, "ИСТОРИЧЕСКАЯ ОЦЕНКА")
        field("probability_min_sample", "Мин. выборка истории", "Показывать историческую срабатываемость только при достаточном n.")
        field("backtest_horizon_bars", "Горизонт TP/SL, баров", "Сколько баров ждать исход исторического сигнала.")

        row = self._section(f, row, "МОНИТОРИНГ И УВЕДОМЛЕНИЯ")
        check("xapi_always_on", "Автовосстановление xAPI 24/7", "При закрытом рынке, 503, timeout или обрыве MARK остаётся запущен и переподключается до восстановления. Новые заявки во время outage заблокированы.")
        field("xapi_heartbeat_sec", "Heartbeat xAPI, сек", "Фоновая проверка MAIN и дополнительных счетов. Рекомендуется 120 секунд.")
        field("xapi_reconnect_max_sec", "Макс. пауза reconnect, сек", "После быстрого backoff MARK продолжает попытки бесконечно с паузой не больше этого значения.")
        check("notifications_enabled", "Включить Windows-уведомления", "Для новых сигналов по выбранным инструментам.")
        check("notification_sound", "Звук уведомления", "Системный звук Windows, если доступен.")
        check("notify_watch_signals", "Уведомления по торговым сигналам", "Отключает только уведомления о новых сигналах; сами сигналы и AUTO продолжают работать.")
        check("notify_trade_execution", "Уведомлять об автосделках", "Отдельное уведомление о принятии/отклонении заявки.")
        check("notify_grid_actions", "Уведомлять о действиях Grid", "START / ADD / CLOSE / BLOCK для выбранных инструментов.")
        field("notification_min_quality", "Мин. качество уведомления, %", "Слабые WATCH-сигналы можно не показывать.")
        field("monitor_interval_sec", "Интервал мониторинга, сек", "Не менее 20 секунд; при трех стратегиях запросов больше.")
        field("news_block_minutes", "News block, минут", "Окно вокруг high-impact события.")

        row = self._section(f, row, "АВТОМАТИЧЕСКАЯ ТОРГОВЛЯ")
        check("autotrade_enabled", "Разрешить модуль автоторговли", "После каждого запуска требуется отдельный ARM. REAL никогда не включается автоматически.")
        check("autotrade_require_history", "Блокировать сделки по историческому hit-rate", "Если выключено, история продолжает считаться и отображаться, но не блокирует Smart Money/Old Money.")
        check("autotrade_block_news", "Блокировать сделки около high-impact новостей", "Рекомендуется оставить включенным.")
        field("autotrade_min_quality", "Мин. качество AUTO, %", "Рекомендуемый стартовый фильтр 85%.")
        field("autotrade_min_rr", "Мин. live RR для AUTO", "Для направленных стратегий пересчитывается от текущего Bid/Ask.")
        field("autotrade_min_history_rate", "Мин. история для AUTO, %", "Эмпирический прошлый hit-rate, не гарантия будущего результата.")
        field("autotrade_min_history_sample", "Мин. n для AUTO", "Минимум завершенных сопоставимых сигналов.")
        field("risk_per_trade_pct", "Риск на сделку, % equity", "Используется в legacy risk_pct режиме.")
        field("max_risk_per_trade_pct", "Жесткий max риск одной стратегии, %", "Дополнительный cap после портфельного распределения.")
        field("fixed_lot", "Фиксированный лот", "Используется только в режиме fixed_lot.")
        field("max_open_trades", "Макс. открытых сделок", "Глобальный лимит по всему аккаунту для AUTO-модуля.")
        field("max_open_per_symbol", "Макс. позиций на инструмент", "Глобальный лимит; позволяет разным стратегиям сосуществовать до этого количества.")
        field("max_open_per_symbol_per_strategy", "Макс. на инструмент / стратегию", "Например SMC и Old Money могут иметь по одной позиции на одном инструменте.")
        field("max_daily_trades", "Макс. AUTO операций в день", "Общий лимит на направленные сделки и Grid levels.")
        field("max_margin_use_pct", "Макс. доля free margin, %", "Ожидаемая маржа новой направленной сделки не должна превышать этот лимит.")
        field("max_spread_pct", "Макс. spread, % цены", "Универсальный защитный фильтр.")
        field("trade_status_timeout_sec", "Timeout статуса сделки, сек", "Сколько ждать окончательный ACCEPTED/REJECTED после tradeTransaction.")

        ttk.Label(f, text="Position sizing").grid(row=row, column=0, sticky="w", pady=4)
        self.position_sizing_var = tk.StringVar(value=self.s["position_sizing"])
        self.choice_vars["position_sizing"] = self.position_sizing_var
        ttk.Combobox(f, textvariable=self.position_sizing_var, values=["deposit_auto", "risk_pct", "fixed_lot"], state="readonly", width=14).grid(row=row, column=1, sticky="w", pady=4)
        ttk.Label(f, text="deposit_auto — риск от указанного депозита/портфельного бюджета; risk_pct — от equity; fixed_lot — заданный лот.", style="Muted.TLabel", wraplength=480).grid(row=row, column=2, columnspan=2, sticky="w")
        row += 1

        row = self._section(f, row, "СПИСКИ И API")
        ttk.Label(f, text="Watchlist").grid(row=row, column=0, sticky="nw", pady=4)
        self.watch = tk.StringVar(value=", ".join(self.s["watchlist"]))
        ttk.Entry(f, textvariable=self.watch).grid(row=row, column=1, columnspan=3, sticky="ew", pady=4)
        row += 1
        ttk.Label(f, text="Уведомления: инструменты").grid(row=row, column=0, sticky="nw", pady=4)
        self.notify_symbols = tk.StringVar(value=", ".join(self.s["notification_symbols"]))
        ttk.Entry(f, textvariable=self.notify_symbols).grid(row=row, column=1, columnspan=3, sticky="ew", pady=4)
        row += 1
        ttk.Label(f, text="Автоторговля: инструменты").grid(row=row, column=0, sticky="nw", pady=4)
        self.trade_symbols = tk.StringVar(value=", ".join(self.s["autotrade_symbols"]))
        ttk.Entry(f, textvariable=self.trade_symbols).grid(row=row, column=1, columnspan=3, sticky="ew", pady=4)
        row += 1
        ttk.Label(f, text="URL DEMO").grid(row=row, column=0, sticky="w", pady=4)
        self.demo_url_var = tk.StringVar(value=self.s["demo_url"])
        ttk.Entry(f, textvariable=self.demo_url_var).grid(row=row, column=1, columnspan=3, sticky="ew", pady=4)
        row += 1
        ttk.Label(f, text="URL REAL").grid(row=row, column=0, sticky="w", pady=4)
        self.real_url_var = tk.StringVar(value=self.s["real_url"])
        ttk.Entry(f, textvariable=self.real_url_var).grid(row=row, column=1, columnspan=3, sticky="ew", pady=4)
        row += 1
        field("auto_refresh_sec", "Автообновление графика, сек", "Отдельно от фонового мониторинга watchlist.")
        field("chart_bars", "Свечей на графике", "Отображаемое число баров адаптируется к ширине окна.")

        ttk.Button(f, text="Сохранить настройки", style="Accent.TButton", command=self.save_settings).grid(row=row, column=0, columnspan=2, pady=(14, 22), sticky="w")
        ttk.Label(f, text="Пароль/User ID не сохраняются. REAL auto-trading всегда требует нового подтверждения после запуска приложения.", style="Muted.TLabel", wraplength=560).grid(row=row, column=2, columnspan=2, sticky="w", pady=(14, 22))

    def _build_quality_help(self):
        sf = ScrollableFrame(self.help_tab, padding=14)
        sf.pack(fill="both", expand=True)
        f = sf.inner
        f.grid_columnconfigure(0, weight=1)
        ttk.Label(f, text="HARE, Luiza, Strategy Genome, портфельный риск и безопасность", style="Title.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
        text = (
            "TechnoInvest Trading Lab • by from Herman Batts\n\n"
            "Верхний переключатель определяет стратегию текущего графика. При multi-strategy режиме Smart Money, Old Money, Grid Martingale и Herman Adaptive Recovery могут одновременно мониторить/торговать на одном аккаунте в пределах глобальных лимитов риска.\n\n"
            "HERMAN ADAPTIVE RECOVERY (HARE) отделяет качество первого входа от recovery-сетки. Entry Engine: AUTO / Bollinger / Fractal / Smart Money / Hybrid. Recovery: ATR или Fibonacci, LINEAR или bounded PROGRESSIVE, rollback-confirmation перед усреднением, dynamic basket TP, hard stop, max-level/lot/margin/spread/news/basket-loss guards.\n\n"
            "HARE LEGACY LUIZA PROFILES — 21 встроенный .tialgo для US500, US100, GOLD, USDJPY, GBPUSD, EURUSD и DE40. Это старые профили HARE со статусом HEURISTIC_UNVALIDATED. Новая стратегия LUIZA имеет отдельный движок, параметры, журнал и broker ownership.\n\n"
            "STRATEGY GENOME анализирует symbol + execution TF + MTF alignment + TREND/RANGE/HIGH_VOL + relative volatility. AUTO становится Slow при high-vol/сильном тренде, Agressive только в спокойном RANGE, Neutral — в остальных ситуациях. Пакеты с OOS/WALK_FORWARD_TICK_VALIDATED и stability_score получают приоритет.\n\n"
            "RESEARCH LAB 8.0 умеет оптимизировать HARE и после OOS tick-validation экспортирует BEST .tialgo со stability_score, затем автоматически устанавливает его в Algorithm Library для последующего Genome-routing.\n\n"
            "QUALITY 0–100% — внутренний confluence score, а не вероятность прибыли. A+ 90–100% • A 80–89% • B 70–79% • C 60–69% • WATCH 50–59%. Историческая/OOS статистика показывается отдельно и не гарантирует будущий результат.\n\n"
            "Deposit Auto Risk распределяет общий portfolio risk между включенными стратегиями. Для HARE L0 может рассчитываться по проектному убытку всей плановой корзины до hard stop. Если минимальный брокерский lot уже превышает разрешенный бюджет, сделка пропускается.\n\n"
            "REAL AUTO всегда начинается OFF и требует нового ARM. Grid требует MARTINGALE REAL, HARE — HARE REAL, multi recovery — MULTI RECOVERY REAL. СТОП АВТО блокирует новые действия, но не закрывает уже открытые позиции. Перед REAL обязательно проведите DEMO forward-test."
        )
        ttk.Label(f, text=text, style="Muted.TLabel", wraplength=980, justify="left").grid(row=1, column=0, sticky="nw")

    # ---------- responsiveness ----------
    def _on_resize(self, event):
        if event.widget is not self:
            return
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(120, self._apply_responsive)

    def _apply_responsive(self):
        w = self.winfo_width()
        try:
            if w < 1120:
                self.tagline.grid_remove()
            else:
                self.tagline.grid()
        except Exception:
            pass

    # ---------- threading ----------
    def _set_busy(self, on):
        if on:
            self._busy_count += 1
            if self._busy_count == 1:
                self.busy.start(12)
        else:
            self._busy_count = max(0, self._busy_count - 1)
            if self._busy_count == 0:
                self.busy.stop()

    def _thread(self, fn, *args, busy=True):
        if busy:
            self._set_busy(True)
        threading.Thread(target=self._run_worker, args=(fn, args, busy), daemon=True).start()

    def _run_worker(self, fn, args, busy):
        try:
            self.q.put(("ok", fn(*args), busy))
        except Exception as e:
            if is_transient_xapi_error(e):
                self.q.put(("ok", ("connection_degraded", {
                    "message": transient_xapi_summary(e),
                    "status_code": transient_http_status(e),
                }), busy))
            else:
                self.q.put(("err", e, busy))

    def _poll_queue(self):
        try:
            while True:
                kind, data, busy = self.q.get_nowait()
                if busy:
                    self._set_busy(False)
                if kind == "err":
                    self._reconnect_inflight = False
                    messagebox.showerror(f"Mark 2 {self.VERSION}", str(data))
                    continue
                action, payload = data
                if action == "connected":
                    self._connected(payload)
                elif action == "connection_degraded":
                    self._handle_connection_degraded(payload)
                elif action == "connection_recovered":
                    self._handle_connection_recovered(payload)
                elif action == "connection_reconnect_failed":
                    self._handle_connection_reconnect_failed(payload)
                elif action == "connection_reconnect_wait":
                    self._handle_connection_reconnect_wait(payload)
                elif action == "symbol":
                    self._show_symbol(*payload)
                elif action == "scan":
                    self._show_scan(payload)
                elif action == "event":
                    self._show_event(payload)
                elif action == "trade":
                    self._show_trade(payload)
                elif action == "portfolio":
                    self._show_portfolio_decision(payload)
                elif action == "broker_sync":
                    if hasattr(self, "analytics_status_lbl"):
                        self.analytics_status_lbl.config(text=f"Broker history synchronized: {payload} robot trade records")
                    self._refresh_analytics_tree()
                elif action == "report_done":
                    path, meta, sync_rows = payload
                    if hasattr(self, "analytics_status_lbl"):
                        self.analytics_status_lbl.config(text=f"Report ready: {path}")
                    self._refresh_analytics_tree(); self._refresh_portfolio_table()
                    messagebox.showinfo("Детальный отчет", f"Отчет создан:\n{path}\n\nЗакрытых broker trades: {meta.get('summary',{}).get('closed_trades',0)}\nNet P/L: {meta.get('summary',{}).get('net_profit',0):.2f}\nBroker sync rows: {sync_rows if sync_rows is not None else 'n/a'}")
                elif action == "forensic_reconcile":
                    if hasattr(self, "_refresh_forensic_tables"):
                        self._refresh_forensic_tables()
                    if hasattr(self, "analytics_status_lbl"):
                        self.analytics_status_lbl.config(
                            text=f"Reconciliation: matched {payload.get('matched',0)} • issues {payload.get('issues',0)}"
                        )
                    messagebox.showinfo(
                        "Полная сверка MARK 2 ↔ брокер",
                        f"Сверка завершена.\n\nЛокальных заявок: {payload.get('local_intents',0)}\n"
                        f"Открытых позиций MARK 2 у брокера: {payload.get('broker_open',0)}\n"
                        f"Совпадений: {payload.get('matched',0)}\nПроблем: {payload.get('issues',0)}",
                    )
        except queue.Empty:
            pass
        if not self._closing:
            self._poll_job = self.after(150, self._poll_queue)

    def _emit_event(self, payload):
        already_recorded = bool(payload.get("_analytics_recorded", False))
        clean_payload = {k:v for k,v in payload.items() if not str(k).startswith("_")}
        if bool(self.s.get("analytics_enabled", True)) and not already_recorded:
            try:
                etype = str(clean_payload.get("type", "EVENT"))
                self.analytics.record_event(
                    etype, clean_payload, mode=self.connected_mode or self.mode.get().lower(),
                    strategy=str(clean_payload.get("strategy", "")), symbol=str(clean_payload.get("symbol", "")),
                    timeframe=str(clean_payload.get("tf", "")), quality=clean_payload.get("quality") if clean_payload.get("quality", "") != "" else None,
                    regime=str(clean_payload.get("regime", "")), decision=str(clean_payload.get("decision", "")),
                    reason=str(clean_payload.get("message", "")),
                )
            except Exception:
                pass
        self.q.put(("ok", ("event", clean_payload), False))

    def _emit_trade(self, result: TradeResult):
        self.q.put(("ok", ("trade", result), False))

    # ---------- strategy selection ----------
    def _active_strategy(self) -> str:
        value = self.strategy.get() if hasattr(self, "strategy") else self.s.get("active_strategy", "SMART_MONEY")
        value = str(value).upper()
        return value if value in VALID_STRATEGIES else "SMART_MONEY"

    def _enabled_strategies(self) -> List[str]:
        if not bool(self.s.get("multi_strategy_enabled", True)):
            return [self._active_strategy()]
        values = []
        if hasattr(self, "strategy_enabled_vars"):
            for name, var in self.strategy_enabled_vars.items():
                if bool(var.get()):
                    values.append(name)
        if not values:
            values = [str(x).upper() for x in self.s.get("enabled_strategies", []) if str(x).upper() in VALID_STRATEGIES]
        return values or [self._active_strategy()]

    def _scan_enabled_strategies(self) -> List[str]:
        values = list(self._enabled_strategies())
        if bool(self.s.get("multi_account_enabled", True)) and self.__dict__.get("multi_accounts") is not None:
            for name in self.multi_accounts.enabled_strategy_union():
                if name in VALID_STRATEGIES and name not in values:
                    values.append(name)
        return values

    def _scan_symbols(self) -> List[str]:
        values = [str(x).upper() for x in self.s.get("watchlist", []) if str(x).strip()]
        if bool(self.s.get("multi_account_enabled", True)) and self.__dict__.get("multi_accounts") is not None:
            for symbol in self.multi_accounts.symbol_union():
                symbol = str(symbol).upper().strip()
                if symbol and symbol not in values:
                    values.append(symbol)
        return values

    def _strategy_changed(self):
        # In v5 this selector controls the chart view. It does not change the set of
        # strategies running on the account when multi-strategy mode is enabled.
        new_strategy = self._active_strategy()
        if self.autotrade_armed and not bool(self.s.get("multi_strategy_enabled", True)):
            self.disarm_autotrade(silent=True)
            messagebox.showinfo("Стратегия", "Стратегия изменена. Автоторговля разоружена; для новой стратегии потребуется повторный ARM.")
        self.s["active_strategy"] = new_strategy
        if hasattr(self, "strategy_card_lbl"):
            self.strategy_card_lbl.config(text=strategy_label(new_strategy))
        if self.connected:
            self.refresh_symbol()

    # ---------- API ----------
    def _mode_changed(self):
        self.disarm_autotrade(silent=True)
        selected = self.mode.get().lower()
        if self.connected and self.connected_mode and selected != self.connected_mode:
            # Never let the UI say REAL while the socket is still authenticated to DEMO (or vice versa).
            self.disconnect_api()
        self.url.set(self.demo_url_var.get() if hasattr(self, "demo_url_var") and selected == "demo" else
                     self.real_url_var.get() if hasattr(self, "real_url_var") else
                     self.s["demo_url"] if selected == "demo" else self.s["real_url"])

    def connect_api(self):
        user_id = self.user.get().strip()
        password = self.password.get()
        url = self.url.get().strip()
        if not user_id or not password:
            messagebox.showwarning("Данные", "Введите User ID и пароль xAPI.")
            return
        self._reset_connection_recovery(cancel_job=True)
        # Retained only in process memory while an initial handshake is retried.
        # After login the XApiClient owns the in-memory recovery credentials.
        self._pending_connection = (url, user_id, password)
        # Tk variables are read only on the UI thread; the worker receives plain strings.
        self._thread(self._connect_worker, url, user_id, password)

    def _connect_worker(self, url: str, user_id: str, password: str):
        c = XApiClient(url)
        c.connect()
        c.login(user_id, password)
        syms = c.get_all_symbols()
        cal = c.get_calendar()
        margin = c.get_margin_level()
        user_data = c.get_current_user_data()
        return "connected", (c, syms, cal, margin, user_data)

    @staticmethod
    def _norm_symbol(name: str) -> str:
        return re.sub(r"[^A-Z0-9]", "", (name or "").upper())

    def _build_symbol_lookup(self, names: List[str]):
        lookup = {}
        for name in names:
            u = name.upper()
            lookup.setdefault(u, name)
            lookup.setdefault(self._norm_symbol(name), name)
            head = re.split(r"[._-]", u)[0]
            lookup.setdefault(head, name)
            lookup.setdefault(self._norm_symbol(head), name)
        self.symbol_lookup = lookup

    def _resolve_symbol(self, requested: str) -> str:
        req = (requested or "").strip().upper()
        if not self.symbol_lookup:
            return req
        return self.symbol_lookup.get(req) or self.symbol_lookup.get(self._norm_symbol(req)) or req

    def _connected(self, payload):
        old = self.client
        self.client, self.symbols, self.last_calendar, margin, user_data = payload
        if old and old is not self.client:
            try:
                old.close()
            except Exception:
                pass
        self.connected = True
        self.connected_mode = self.mode.get().lower()
        self._pending_connection = None
        self._reset_connection_recovery(cancel_job=True)
        self.trader = TradingController(self.client, self.trade_journal)
        self.grid_trader = GridMartingaleController(self.client, self.trade_journal)
        self.hare_trader = HermanAdaptiveRecoveryController(self.client, self.trade_journal)
        self.luiza_trader = LuizaStrategyController(self.client, self.trade_journal)
        names = sorted({s.get("symbol") for s in self.symbols if s.get("symbol")})
        self._build_symbol_lookup(names)
        self.symbol_box["values"] = names
        col = GREEN if self.mode.get() == "demo" else RED
        self.status_lbl.config(text=f"  {self.mode.get().upper()} CONNECTED  ", bg=col)
        self._fill_calendar()
        eq = float(margin.get('equity',0) or 0)
        self.global_risk_kernel.reset_session(eq)
        self.last_global_risk_decision = self.global_risk_kernel.snapshot()
        try:
            risk_txt = risk_summary(self.s, eq)
        except Exception as exc:
            risk_txt = f"Risk: {exc}"
        self.account_lbl.config(text=(
            f"Аккаунт: {user_data.get('currency','')} • Equity {eq:,.2f} • "
            f"Free margin {float(margin.get('margin_free',0) or 0):,.2f} • {risk_txt}"
        ))
        self._schedule_heartbeat()
        self.refresh_symbol()

    def disconnect_api(self):
        self.disarm_autotrade(silent=True)
        self.monitor_var.set(False)
        self._pending_connection = None
        self._reset_connection_recovery(cancel_job=True)
        if self._heartbeat_job:
            try:
                self.after_cancel(self._heartbeat_job)
            except Exception:
                pass
            self._heartbeat_job = None
        if self.client:
            try:
                self.client.close()
            except Exception:
                pass
        self.client = None
        self.trader = None
        self.grid_trader = None
        self.hare_trader = None
        self.luiza_trader = None
        self.last_genome_decision = None
        self.analytics = AnalyticsJournal()
        self.forensic_audit = ForensicAudit(self.analytics)
        self.trade_journal = TradeJournal(analytics=self.analytics)
        self.portfolio_engine = PortfolioIntelligenceEngine()
        self.last_portfolio_decisions = {}
        self.global_risk_kernel = GlobalRiskKernel()
        self.last_global_risk_decision = self.global_risk_kernel.snapshot()
        self.connected = False
        self.connected_mode = None
        self.status_lbl.config(text="  DISCONNECTED  ", bg="#38485a")
        self.account_lbl.config(text="Аккаунт: —")

    # ---------- MTF fetching / signals ----------
    def _history_days_for_tf(self, tf: str) -> int:
        p = PERIODS.get(tf, 15)
        base_macro = int(self.s.get("history_days_macro", 420))
        if p >= PERIODS["MN1"]:
            return max(3650, base_macro)  # enough monthly bars for structure detection
        if p >= PERIODS["W1"]:
            return max(1200, base_macro)
        if p >= PERIODS["D1"]:
            return max(420, base_macro)
        if p >= PERIODS["H4"]:
            return int(self.s.get("history_days_context", 180))
        if p >= PERIODS["H1"]:
            return min(180, max(60, int(self.s.get("history_days_context", 180))))
        return min(30, max(7, int(self.s.get("history_days_execution", 30))))

    def _selected_tfs(self):
        macro = self.macro_tf.get()
        context = self.context_tf.get()
        execution = self.execution_tf.get()
        ordered = []
        for tf in (macro, context, execution):
            if tf not in ordered:
                ordered.append(tf)
        return macro, context, execution, ordered

    def _selected_algorithm_tfs(self, strategy=None):
        strategy = str(strategy or "").upper()
        strategy_map = self.s.get("strategy_timeframes", {})
        if strategy in VALID_STRATEGIES and isinstance(strategy_map, dict):
            values = strategy_map.get(strategy, self.s.get("analysis_timeframes"))
        elif hasattr(self, "mtf_tf_vars"):
            values = [tf for tf, var in self.mtf_tf_vars.items() if bool(var.get())]
        else:
            values = self.s.get("analysis_timeframes")
        return sanitize_timeframes(values)

    def _fetch_frames_for_tfs(self, symbol, tfs):
        if not self.client:
            raise RuntimeError("Нет подключения к xAPI")
        actual = self._resolve_symbol(symbol)
        frames = {}
        for tf in sanitize_timeframes(tfs):
            frames[tf] = self.client.get_chart_last(actual, PERIODS[tf], ms_days_ago(self._history_days_for_tf(tf)))
        return actual, frames

    def _fetch_market_data(self, symbol, tf_snapshot=None):
        if not self.client:
            raise RuntimeError("Нет подключения к xAPI")
        actual = self._resolve_symbol(symbol)
        if tf_snapshot is None:
            macro = period_name(self.s.get("macro_period", 1440))
            context = period_name(self.s.get("context_period", 240))
            execution = period_name(self.s.get("execution_period", 15))
            tfs = []
            for tf in (macro, context, execution):
                if tf not in tfs:
                    tfs.append(tf)
        else:
            macro, context, execution, tfs = tf_snapshot
        frames = {}
        for tf in tfs:
            frames[tf] = self.client.get_chart_last(actual, PERIODS[tf], ms_days_ago(self._history_days_for_tf(tf)))
        analysis = analyze_timeframes(
            frames,
            execution,
            int(self.s["swing_left"]),
            int(self.s["swing_right"]),
            int(self.s["atr_period"]),
        )
        if not bool(self.s.get("mtf_enabled", True)):
            analysis.consensus = analysis.biases.get(context, "RANGE")
            analysis.alignment = 100 if analysis.consensus != "RANGE" else 0
            analysis.context_text = f"{context}:{analysis.consensus}"
        return actual, frames, analysis

    def _effective_strategy_settings(self, actual, analysis, strategy):
        """Return per-symbol strategy settings after optional Strategy Genome routing.

        Genome selection is dynamic and never arms trading or changes hard portfolio caps.
        Manual .tialgo activation remains the base layer; Genome may overlay only the
        selected HERMAN_RECOVERY package for this symbol/TF/regime.
        """
        eff = dict(self.s)
        decision = None
        if strategy == "HERMAN_RECOVERY" and bool(self.s.get("strategy_genome_enabled", True)):
            decision = genome_select_package(
                self.algorithms, actual, analysis.execution_tf, analysis,
                str(self.s.get("genome_luiza_style", "AUTO")), "HERMAN_RECOVERY",
            )
            if decision.package:
                if bool(self.s.get("genome_require_validated", False)) and not decision.validated:
                    decision = type(decision)(None, decision.requested_style, decision.resolved_style,
                                              decision.regime, decision.volatility_ratio, False,
                                              decision.stability_score,
                                              "Genome requires validated package; heuristic Luiza profile not applied")
                else:
                    eff = genome_apply_decision(
                        eff, decision,
                        preserve_timeframes=bool(self.s.get("genome_preserve_user_timeframes", True)),
                    )
            self.last_genome_decision = decision
        return eff, decision

    def _signals_for_strategy(self, actual, candles, analysis, strategy_snapshot):
        strategy = str(strategy_snapshot or self.s.get("active_strategy", "SMART_MONEY")).upper()
        eff, genome = self._effective_strategy_settings(actual, analysis, strategy)
        if strategy == "SMART_MONEY":
            disp = float(eff["displacement_atr"])
            stop_buf = float(eff["stop_buffer_atr"])
            min_rr = float(eff["min_rr"])
            max_retrace = int(eff["max_retrace_bars"])
            if bool(eff.get("adaptive_regime", True)):
                disp, stop_buf, min_rr, max_retrace = adaptive_parameters(analysis.regime, disp, stop_buf, min_rr, max_retrace)
            sigs = detect_signals(
                candles, analysis.consensus,
                int(eff["swing_left"]), int(eff["swing_right"]), int(eff["atr_period"]),
                disp, stop_buf, max_retrace, min_rr,
            )
            apply_mtf_quality(sigs, analysis, actual)
            attach_historical_probability(candles, sigs, int(eff["probability_min_sample"]), int(eff["backtest_horizon_bars"]))
        elif strategy == "OLD_MONEY":
            sigs = detect_old_money_signals(candles, analysis.consensus, eff)
            apply_mtf_quality(sigs, analysis, actual)
            attach_historical_probability(candles, sigs, int(eff["probability_min_sample"]), int(eff["backtest_horizon_bars"]))
        elif strategy == "HERMAN_RECOVERY":
            sigs = detect_herman_recovery_signals(candles, analysis, eff)
            sigs = [x for x in sigs if x.score >= int(eff.get("hare_min_quality", 75))]
            for sig in sigs:
                sig.symbol = actual
                sig.historical_hit_rate = None
                sig.historical_sample = 0
                sig.probability_scope = "recovery basket requires dedicated walk-forward/tick basket backtest"
                if genome:
                    suffix = f"Genome: {genome.reason}"
                    sig.context_text = (sig.context_text + " • " + suffix) if sig.context_text else suffix
                    sig.quality_factors = tuple(list(sig.quality_factors) + [f"Luiza routing: {genome.resolved_style}"])
        elif strategy == "LUIZA":
            sigs = detect_luiza_signals(candles, analysis, eff)
            sigs = [x for x in sigs if x.score >= int(eff.get("luiza_min_quality", 78))]
            for sig in sigs:
                sig.symbol = actual
                sig.historical_hit_rate = None
                sig.historical_sample = 0
                sig.probability_scope = "Luiza basket requires dedicated walk-forward/tick basket backtest"
        else:
            sigs = detect_grid_seed_signals(candles, analysis.consensus, eff)
            for sig in sigs:
                sig.timeframe = analysis.execution_tf
                sig.context_text = analysis.context_text
                sig.regime = analysis.regime
                sig.mtf_alignment = analysis.alignment
                sig.symbol = actual
                if analysis.regime == "RANGE":
                    sig.score = min(100, sig.score + 5)
                    sig.quality_factors = tuple(list(sig.quality_factors) + ["Range regime supports mean reversion grid"])
                elif analysis.regime == "HIGH_VOL":
                    sig.score = max(0, sig.score - 8)
                    sig.quality_factors = tuple(list(sig.quality_factors) + ["High volatility: grid risk increased"])
                sig.historical_hit_rate = None
                sig.historical_sample = 0
                sig.probability_scope = "grid basket requires dedicated basket backtest"
        if strategy in ("SMART_MONEY", "OLD_MONEY"):
            sigs = filter_directional_signals(sigs, analysis, eff)
        return sigs

    def _fetch_symbol(self, symbol, tf_snapshot=None, strategy_snapshot=None):
        actual, frames, analysis = self._fetch_market_data(symbol, tf_snapshot)
        candles = frames[analysis.execution_tf]
        strategy = str(strategy_snapshot or self.s.get("active_strategy", "SMART_MONEY")).upper()
        sigs = self._signals_for_strategy(actual, candles, analysis, strategy)
        levels = reference_levels(candles)
        eff, _ = self._effective_strategy_settings(actual, analysis, strategy)
        if strategy in RECOVERY_STRATEGIES and sigs:
            if strategy in ("HERMAN_RECOVERY", "LUIZA"):
                source = luiza_as_hare_settings(eff) if strategy == "LUIZA" else eff
                mapped = recovery_as_grid_settings(source)
                mode = str(mapped.get("grid_spacing_mode", "ATR")).upper()
                fib_lookback = int(mapped.get("grid_fib_lookback", 96))
                fib_ratios = mapped.get("grid_fib_ratios")
                max_levels = int(mapped.get("grid_max_levels", 4))
            else:
                mode = str(eff.get("grid_spacing_mode", "ATR")).upper()
                fib_lookback = int(eff.get("grid_fib_lookback", 96))
                fib_ratios = eff.get("grid_fib_ratios")
                max_levels = int(eff.get("grid_max_levels", 4))
            if mode == "FIBONACCI":
                rows = candles[-max(10, fib_lookback):]
                if rows:
                    ref = max(c.high for c in rows) - min(c.low for c in rows)
                    seed = sigs[-1]
                    for i, ratio in enumerate(parse_fib_ratios(fib_ratios)[:max(0, max_levels-1)], start=1):
                        levels[f"FIB L{i}"] = seed.entry - ratio * ref if seed.side == "LONG" else seed.entry + ratio * ref
        return actual, candles, analysis, sigs, levels

    def refresh_symbol(self):
        if not self.connected:
            return
        if self._connection_degraded:
            self._schedule_reconnect(immediate=True)
            return
        sym = self.symbol.get().strip()
        if sym:
            tf_snapshot = self._selected_tfs()
            strategy_snapshot = self._active_strategy()
            self._thread(lambda: ("symbol", self._fetch_symbol(sym, tf_snapshot, strategy_snapshot)))

    def _current_signals(self, candles, signals, strategy_snapshot=None):
        max_age = int(self.s["max_signal_age_bars"])
        strategy = str(strategy_snapshot or self.s.get("active_strategy", "SMART_MONEY")).upper()
        if strategy == "OLD_MONEY":
            min_score = int(self.s.get("old_min_quality", 70))
        elif strategy == "GRID_MARTINGALE":
            min_score = int(self.s.get("grid_min_quality", 70))
        elif strategy in ("HERMAN_RECOVERY", "LUIZA"):
            # Dynamic Genome/Luiza threshold is already applied inside _signals_for_strategy.
            # Re-applying the global manual threshold here would incorrectly suppress
            # valid Luiza Agressive/Slow routed signals.
            min_score = 0
        else:
            min_score = int(self.s["min_quality_score"])
        out = []
        for sig in signals:
            age = (len(candles) - 1) - sig.entry_idx
            if sig.score < min_score or age > max_age:
                continue
            if signal_outcome(candles, sig, int(self.s["backtest_horizon_bars"])) == "OPEN":
                out.append(sig)
        return out

    def _show_symbol(self, actual, candles, analysis, signals, levels):
        self.symbol.set(actual)
        self.last_candles = candles
        self.last_signals = signals
        self.last_analysis = analysis
        filtered = self._current_signals(candles, signals)
        strategy = self._active_strategy()
        self.chart.set_data(
            candles, filtered, f"{actual} • {strategy_label(strategy)}", analysis.consensus, levels, int(self.s["chart_bars"]),
            execution_tf=analysis.execution_tf, context_text=analysis.context_text, regime=analysis.regime,
        )
        genome_suffix = ""
        if strategy == "HERMAN_RECOVERY" and self.last_genome_decision:
            d = self.last_genome_decision
            pkg_name = d.package.name if d.package else "manual"
            status = "VALIDATED" if d.validated else "HEURISTIC"
            genome_suffix = f" • Genome: {pkg_name} [{status}]"
        self.mtf_summary_lbl.config(text=f"{strategy_label(strategy)} • MTF: {analysis.context_text} • Align {analysis.alignment}% • {analysis.regime} • Vol {analysis.volatility_ratio:.2f}×{genome_suffix}")
        self._fill_log(signals, candles)
        self._signal_card(filtered, analysis)

    def _signal_card(self, signals: List[Signal], analysis: MTFAnalysis | None = None):
        strategy = self._active_strategy()
        if hasattr(self, "strategy_card_lbl"):
            self.strategy_card_lbl.config(text=strategy_label(strategy))
        if not signals:
            self.setup_lbl.config(text="NO SETUP", fg=TEXT)
            self.grade_lbl.config(text="Ждем подтверждение")
            extra = ""
            if strategy == "HERMAN_RECOVERY" and self.last_genome_decision:
                extra = f" • Luiza {self.last_genome_decision.resolved_style}"
            self.regime_lbl.config(text=((f"{analysis.context_text} • {analysis.regime}{extra}") if analysis else "MTF: —"))
            self.quality_bar["value"] = 0
            self.prob_lbl.config(text="Историческая срабатываемость: н/д", fg=TEXT)
            self._text(self.detail, f"Нет актуального сигнала {strategy_label(strategy)} выше заданного порога качества.")
            self._text(self.why, "Сигнал появляется только после выполнения правил выбранной стратегии. Отсутствие сделки — нормальное состояние.")
            return
        sig = signals[-1]
        col = GREEN if sig.side == "LONG" else RED
        self.setup_lbl.config(text=sig.side, fg=col)
        basket = strategy in RECOVERY_STRATEGIES
        if strategy == "GRID_MARTINGALE":
            self.grade_lbl.config(text=f"{sig.grade} • SEED QUALITY {sig.quality_pct}% • {self.s.get('grid_profile','CUSTOM')} / {self.s.get('grid_spacing_mode','ATR')}")
        elif strategy == "HERMAN_RECOVERY":
            eff, decision = self._effective_strategy_settings(sig.symbol or self.symbol.get(), analysis, strategy) if analysis else (self.s, self.last_genome_decision)
            profile = eff.get('hare_profile','Luiza')
            model = eff.get('hare_entry_model','AUTO')
            self.grade_lbl.config(text=f"{sig.grade} • RECOVERY QUALITY {sig.quality_pct}% • {profile} / {model}")
        elif strategy == "LUIZA":
            self.grade_lbl.config(text=f"{sig.grade} • LUIZA QUALITY {sig.quality_pct}% • {self.s.get('luiza_profile','NEUTRAL')} / {self.s.get('luiza_entry_model','AUTO')}")
        else:
            self.grade_lbl.config(text=f"{sig.grade} • КАЧЕСТВО {sig.quality_pct}% • RR {sig.rr:.2f}")
        self.regime_lbl.config(text=f"TF {sig.timeframe} • {sig.regime} • MTF align {sig.mtf_alignment}%\n{sig.context_text}")
        self.quality_bar["value"] = sig.quality_pct
        if basket:
            self.prob_lbl.config(text="История корзины: n/a до dedicated walk-forward/tick basket backtest", fg=GOLD)
        elif sig.historical_hit_rate is not None:
            pcol = GREEN if sig.historical_hit_rate >= 60 else GOLD if sig.historical_hit_rate >= 50 else RED
            self.prob_lbl.config(text=f"История: {sig.historical_hit_rate:.0f}% • n={sig.historical_sample} • {sig.probability_scope}", fg=pcol)
        else:
            self.prob_lbl.config(text=f"История: н/д • n={sig.historical_sample}", fg=TEXT)
        decimals = 6 if abs(sig.entry) < 100 else 2
        if strategy == "GRID_MARTINGALE":
            self._text(self.detail, (
                f"SEED    {sig.entry:.{decimals}f}\nPREVIEW HARD SL {sig.stop:.{decimals}f}\nPREVIEW TARGET  {sig.target:.{decimals}f}\n\n"
                f"Base lot {self.s.get('grid_base_lot')} • Multiplier {self.s.get('grid_multiplier')}\n"
                f"Max levels {self.s.get('grid_max_levels')} • Spacing {self.s.get('grid_spacing_atr')} ATR"
            ))
        elif strategy == "HERMAN_RECOVERY":
            eff, decision = self._effective_strategy_settings(sig.symbol or self.symbol.get(), analysis, strategy) if analysis else (self.s, self.last_genome_decision)
            genome_line = decision.reason if decision else "Genome OFF / manual settings"
            self._text(self.detail, (
                f"SEED    {sig.entry:.{decimals}f}\nHARD SL {sig.stop:.{decimals}f}\nPREVIEW TARGET {sig.target:.{decimals}f}\n\n"
                f"{eff.get('hare_profile')} • Entry {eff.get('hare_entry_model')} • {eff.get('hare_spacing_mode')}\n"
                f"Volume {eff.get('hare_volume_mode')} • Mult {eff.get('hare_multiplier')} • Max L {eff.get('hare_max_levels')}\n"
                f"Rollback {eff.get('hare_rollback_atr')} ATR • Basket risk cap {eff.get('hare_max_basket_loss_pct')}%\n\n"
                f"Genome: {genome_line}"
            ))
        elif strategy == "LUIZA":
            self._text(self.detail, (
                f"SEED    {sig.entry:.{decimals}f}\nHARD SL {sig.stop:.{decimals}f}\nPREVIEW TARGET {sig.target:.{decimals}f}\n\n"
                f"{self.s.get('luiza_profile')} • Entry {self.s.get('luiza_entry_model')} • {self.s.get('luiza_spacing_mode')}\n"
                f"L0 {self.s.get('luiza_lot_per_unit')} lot / {self.s.get('luiza_deposit_unit')} capital • {self.s.get('luiza_capital_source')}\n"
                f"Volume {self.s.get('luiza_volume_mode')} • Mult {self.s.get('luiza_multiplier')} • Max L {self.s.get('luiza_max_levels')}\n"
                f"Rollback {self.s.get('luiza_rollback_atr')} ATR • Basket risk cap {self.s.get('luiza_max_basket_loss_pct')}%"
            ))
        elif strategy == "OLD_MONEY":
            self._text(self.detail, (
                f"ENTRY   {sig.entry:.{decimals}f}\nSTOP    {sig.stop:.{decimals}f}\nTARGET  {sig.target:.{decimals}f}\n"
                f"RR      1:{sig.rr:.2f}\n\nPullback EMA ref {sig.liquidity_level:.{decimals}f}\nMomentum candle {sig.displacement_ratio:.2f} ATR"
            ))
        else:
            self._text(self.detail, (
                f"ENTRY   {sig.entry:.{decimals}f}\nSTOP    {sig.stop:.{decimals}f}\nTARGET  {sig.target:.{decimals}f}\n"
                f"RR      1:{sig.rr:.2f}\n\nLiquidity {sig.liquidity_level:.{decimals}f}\nDisplacement {sig.displacement_ratio:.2f} ATR"
            ))
        factors = "\n".join(f"• {x}" for x in sig.quality_factors)
        self._text(self.why, f"Почему такой класс:\n{factors}\n\n{sig.reason}")

    def _text(self, widget, text):
        widget.config(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.config(state="disabled")

    def _fill_log(self, sigs, candles):
        for x in self.log_tree.get_children():
            self.log_tree.delete(x)
        for s in reversed(sigs[-60:]):
            if s.entry_idx >= len(candles):
                continue
            dt = datetime.fromtimestamp(candles[s.entry_idx].time_ms / 1000).strftime("%d.%m.%Y %H:%M")
            prob = f"{s.historical_hit_rate:.0f}% (n={s.historical_sample})" if s.historical_hit_rate is not None else "н/д"
            decimals = 6 if abs(s.entry) < 100 else 2
            self.log_tree.insert("", "end", values=(
                dt, s.timeframe, s.side, s.grade, f"{s.quality_pct}%", prob,
                f"{s.entry:.{decimals}f}", f"{s.stop:.{decimals}f}", f"{s.target:.{decimals}f}", f"{s.rr:.2f}",
            ))

    # ---------- calendar / news ----------
    def _fill_calendar(self):
        for x in self.cal_tree.get_children():
            self.cal_tree.delete(x)
        rows = []
        for e in self.last_calendar:
            try:
                if str(e.get("impact")) != "3":
                    continue
                dt = datetime.fromtimestamp(int(e.get("time", 0)) / 1000, timezone.utc).astimezone().strftime("%d.%m %H:%M")
                rows.append((dt, e.get("country", ""), e.get("title", ""), e.get("impact", ""), e.get("previous", ""), e.get("forecast", "")))
            except Exception:
                pass
        for r in rows[:160]:
            self.cal_tree.insert("", "end", values=r)

    def _news_block(self):
        now = int(time.time() * 1000)
        win = int(self.s["news_block_minutes"]) * 60 * 1000
        for e in self.last_calendar:
            try:
                if str(e.get("impact")) == "3" and abs(int(e.get("time", 0)) - now) <= win:
                    return True
            except Exception:
                pass
        return False

    # ---------- scanner / notifications / auto trade ----------
    def scan_watchlist(self):
        if not self.connected:
            messagebox.showinfo("Сканер", "Сначала подключитесь к xAPI.")
            return
        if self._connection_degraded:
            self._schedule_reconnect(immediate=True)
            return
        strategies = self._scan_enabled_strategies()
        tf_snapshot = {st: self._selected_algorithm_tfs(st) for st in strategies}
        union_tfs = [tf for tf in SUPPORTED_MTF if any(tf in values for values in tf_snapshot.values())]
        self.s["analysis_timeframes"] = list(union_tfs)
        if hasattr(self, "mtf_mode_var"):
            self.s["mtf_mode"] = self.mtf_mode_var.get()
        mode_snapshot = self.connected_mode or self.mode.get().lower()
        self._thread(lambda: self._scan_worker(process_actions=True, tf_snapshot=tf_snapshot, mode_snapshot=mode_snapshot, strategy_snapshot=strategies))

    def _scan_worker(self, process_actions=False, tf_snapshot=None, mode_snapshot="demo", strategy_snapshot=None):
        with self.scan_lock:
            strategies = strategy_snapshot if isinstance(strategy_snapshot, (list, tuple)) else [strategy_snapshot or self._active_strategy()]
            strategies = [str(x).upper() for x in strategies if str(x).upper() in VALID_STRATEGIES]
            if not strategies:
                strategies = [self._active_strategy()]
            if isinstance(tf_snapshot, dict):
                strategy_tfs = {
                    st: sanitize_timeframes(tf_snapshot.get(st, self._selected_algorithm_tfs(st)))
                    for st in strategies
                }
            else:
                strategy_tfs = {
                    st: sanitize_timeframes(tf_snapshot or self._selected_algorithm_tfs(st))
                    for st in strategies
                }
            selected_tfs = [tf for tf in SUPPORTED_MTF if any(tf in values for values in strategy_tfs.values())]
            blocked = self._news_block()
            pools = {(st, tf): [] for st in strategies if st not in RECOVERY_STRATEGIES for tf in strategy_tfs[st]}
            rows = []
            transient_fetch_error = None

            # Phase 1: fetch once per symbol and evaluate each selected TF independently.
            for requested in self._scan_symbols():
                try:
                    actual, frames = self._fetch_frames_for_tfs(requested, selected_tfs)
                except Exception as e:
                    if is_transient_xapi_error(e) and transient_fetch_error is None:
                        transient_fetch_error = e
                    for st in strategies:
                        for tf in strategy_tfs[st]:
                            rows.append({"symbol": requested, "requested": requested, "strategy": st, "error": str(e), "candles": [], "signals": [], "levels": {}, "analysis": None, "news": "ERR", "tf": tf})
                    continue

                # A later successful command proves that a temporary failure earlier
                # in this same scan recovered.  Only a trailing/unrecovered outage is
                # handed to the supervisor below.
                transient_fetch_error = None

                for exec_tf in selected_tfs:
                    candles = frames.get(exec_tf, [])
                    if not candles:
                        continue
                    analysis = build_execution_analysis(frames, exec_tf, self.s)
                    levels = reference_levels(candles)
                    for st in strategies:
                        if exec_tf not in strategy_tfs[st]:
                            continue
                        try:
                            sigs = self._signals_for_strategy(actual, candles, analysis, st)
                            if st not in RECOVERY_STRATEGIES:
                                pools[(st, exec_tf)].extend(outcome_records(candles, sigs, int(self.s["backtest_horizon_bars"])))
                            eligible = self._current_signals(candles, sigs, st)
                            latest = eligible[-1] if eligible else None
                            rows.append({
                                "symbol": actual, "requested": requested, "strategy": st, "candles": candles,
                                "analysis": analysis, "signals": sigs, "latest": latest, "levels": levels,
                                "news": "BLOCK" if blocked else "OK", "error": "", "tf": exec_tf,
                            })
                        except Exception as exc:
                            rows.append({"symbol": actual, "requested": requested, "strategy": st, "candles": candles,
                                         "analysis": analysis, "signals": [], "latest": None, "levels": levels,
                                         "news": "ERR", "error": str(exc), "tf": exec_tf})

            # If the latest command still failed because the command socket/API
            # endpoint is unavailable, hand control to the supervised reconnect loop.
            # A symbol-specific non-transport error remains a normal row error.
            if transient_fetch_error is not None:
                raise transient_fetch_error

            # Phase 2: timeframe-specific historical estimates. This happens before action
            # processing so history-required auto-trading sees the enriched signal.
            for row in rows:
                if row.get("error"):
                    continue
                st = row.get("strategy")
                if st in RECOVERY_STRATEGIES:
                    continue
                tf = row["analysis"].execution_tf
                for sig in row.get("signals", []):
                    rate, n, scope = estimate_hit_rate(pools.get((st, tf), []), sig.score, sig.grade, int(self.s["probability_min_sample"]))
                    sig.historical_hit_rate = rate
                    sig.historical_sample = n
                    sig.probability_scope = f"{tf} watchlist " + scope
                eligible = self._current_signals(row["candles"], row["signals"], st)
                row["latest"] = eligible[-1] if eligible else None

            # Phase 3: notifications / trading. Directional engines can act on multiple TFs.
            # Recovery engines remain one logical basket per symbol; only the strongest
            # current MTF seed can start/manage that basket in this cycle.
            if process_actions:
                symbols = []
                for r in rows:
                    sym = r.get("symbol")
                    if sym and sym not in symbols:
                        symbols.append(sym)
                for actual in symbols:
                    symbol_rows = [r for r in rows if r.get("symbol") == actual and not r.get("error")]
                    for st in strategies:
                        st_rows = [r for r in symbol_rows if r.get("strategy") == st]
                        if st in RECOVERY_STRATEGIES:
                            candidates = [r for r in st_rows if r.get("latest") is not None]
                            chosen = max(candidates, key=lambda r: (r["latest"].score, PERIODS.get(r["analysis"].execution_tf, 0))) if candidates else (st_rows[0] if st_rows else None)
                            if chosen:
                                self._process_strategy_actions(actual, chosen["candles"], chosen["analysis"], chosen.get("latest"), blocked, mode_snapshot, st)
                        else:
                            for r in st_rows:
                                self._process_strategy_actions(actual, r["candles"], r["analysis"], r.get("latest"), blocked, mode_snapshot, st)

                interval = max(30.0, float(self.s.get("audit_auto_reconcile_sec", 300) or 300))
                if self.client and time.monotonic() - self._last_forensic_reconcile_mono >= interval:
                    self._last_forensic_reconcile_mono = time.monotonic()
                    try:
                        self.forensic_audit.reconcile(
                            self.client,
                            history_days=max(1, int(self.s.get("audit_reconcile_history_days", 90) or 90)),
                            grace_sec=max(0.0, float(self.s.get("audit_order_grace_sec", 20.0) or 20.0)),
                        )
                    except Exception as exc:
                        self._emit_event({"type": "RECONCILIATION ERROR", "message": str(exc)})

            self.global_outcomes = [r for pool in pools.values() for r in pool]
            return "scan", rows

    def _process_strategy_actions(self, symbol, candles, analysis, sig: Signal | None, news_blocked: bool,
                                  mode_snapshot: str, strategy_snapshot: str):
        notify_symbols = set(parse_symbols(self.s.get("notification_symbols"), self.s.get("watchlist")))
        trade_symbols = set(parse_symbols(self.s.get("autotrade_symbols"), []))
        symbol_norm = self._norm_symbol(symbol)
        notify_match = any(self._norm_symbol(x) == symbol_norm or self._norm_symbol(self._resolve_symbol(x)) == symbol_norm for x in notify_symbols)
        trade_match = any(self._norm_symbol(x) == symbol_norm or self._norm_symbol(self._resolve_symbol(x)) == symbol_norm for x in trade_symbols)
        deployment = deployment_permission(
            self.s, strategy_snapshot, symbol, analysis.execution_tf, mode_snapshot,
        )
        # Secondary accounts share the already-computed market analysis, but own
        # independent broker quotes, PIE, GRK, journals and execution state.  This
        # happens before MAIN deployment can suppress the signal so A2..A4 do not
        # inherit MAIN's execution matrix.
        if bool(self.s.get("multi_account_enabled", True)) and self.__dict__.get("multi_accounts") is not None:
            try:
                secondary_settings, secondary_genome = self._effective_strategy_settings(symbol, analysis, strategy_snapshot)
                self.multi_accounts.process_strategy_event(
                    strategy=strategy_snapshot, symbol=symbol, candles=candles, analysis=analysis,
                    signal=sig, news_blocked=news_blocked, base_settings=secondary_settings,
                    genome_decision=secondary_genome,
                )
            except Exception as exc:
                self._emit_event({"type": "MULTI ACCOUNT ERROR", "strategy": strategy_snapshot,
                                  "symbol": symbol, "tf": analysis.execution_tf, "message": str(exc)})
        # A strategy included only for A2..A4 must never leak into MAIN execution.
        if strategy_snapshot not in self._enabled_strategies():
            return
        if bool(self.s.get("shadow_mode_enabled", True)) and self.client:
            try:
                self.forensic_audit.observe_market(
                    symbol,
                    candles,
                    client=self.client,
                    max_quote_points=max(10, int(self.s.get("shadow_quote_log_max_points", 2500) or 2500)),
                )
            except Exception:
                # Forensic telemetry is fail-open and cannot interrupt market processing.
                pass
        # OFF still permits quote observation for episodes and protective management
        # of an already-open recovery basket, but it must not create a new signal
        # episode, notification, shadow position or broker entry.
        if not deployment.analysis_allowed:
            sig = None
        key = None
        if sig is not None and sig.entry_idx < len(candles):
            key = signal_key(symbol, analysis.execution_tf, sig, candles[sig.entry_idx].time_ms, strategy_snapshot)
            if bool(self.s.get("analytics_enabled", True)):
                try:
                    self.analytics.record_event(
                        "SIGNAL",
                        {
                            "signal_key": key, "entry": sig.entry, "stop": sig.stop, "target": sig.target,
                            "rr": sig.rr, "grade": sig.grade, "historical_hit_rate": sig.historical_hit_rate,
                            "historical_sample": sig.historical_sample, "mtf_alignment": analysis.alignment,
                            "consensus": analysis.consensus, "volatility_ratio": analysis.volatility_ratio,
                            "context": analysis.context_text, "deployment_mode": deployment.deployment_mode,
                        },
                        mode=self.connected_mode or self.mode.get().lower(), strategy=strategy_snapshot, symbol=symbol,
                        timeframe=analysis.execution_tf, side=sig.side, quality=sig.score, regime=analysis.regime,
                        decision="DETECTED", reason=f"{sig.grade} • RR {sig.rr:.2f}",
                        dedupe_key=f"SIGNAL|{key}", min_interval_sec=3600.0,
                    )
                except Exception:
                    pass

        basket_strategy = strategy_snapshot in RECOVERY_STRATEGIES
        if (sig is not None and key and bool(self.s.get("notifications_enabled", True)) and
                bool(self.s.get("notify_watch_signals", True)) and notify_match and
                sig.score >= int(self.s.get("notification_min_quality", 75)) and self.notification_state.is_new(key)):
            title = f"{symbol} • {strategy_label(strategy_snapshot)} • {sig.side} {sig.grade} • {sig.quality_pct}%"
            if basket_strategy:
                prob = "basket history n/a"
            else:
                prob = f"history {sig.historical_hit_rate:.0f}% n={sig.historical_sample}" if sig.historical_hit_rate is not None else "history n/a"
            msg = f"{analysis.execution_tf} • {analysis.regime} • RR {sig.rr:.2f} • {prob}"
            if strategy_snapshot == "HERMAN_RECOVERY" and self.last_genome_decision:
                msg += f" • Luiza {self.last_genome_decision.resolved_style}"
            self.notifier.send(title, msg, sound=bool(self.s.get("notification_sound", True)))
            self.notification_state.mark(key)
            self._emit_event({"type": "SIGNAL", "symbol": symbol, "strategy": strategy_snapshot,
                              "tf": analysis.execution_tf, "regime": analysis.regime, "quality": sig.score,
                              "side": sig.side, "message": f"{strategy_label(strategy_snapshot)} • {msg}",
                              "_analytics_recorded": True})

        real_actions_requested = bool(
            self.autotrade_armed and bool(self.s.get("autotrade_enabled", False)) and trade_match
        )
        shadow_actions_enabled = bool(
            sig is not None and key and deployment.shadow_allowed and self.client
        )
        if strategy_snapshot == "GRID_MARTINGALE":
            runtime_available = self.grid_trader is not None
        elif strategy_snapshot == "HERMAN_RECOVERY":
            runtime_available = self.hare_trader is not None
        elif strategy_snapshot == "LUIZA":
            runtime_available = self.luiza_trader is not None
        else:
            runtime_available = self.trader is not None
        execution_readiness = evaluate_execution_readiness(
            self.s,
            strategy=strategy_snapshot,
            symbol=symbol,
            timeframe=analysis.execution_tf,
            connected=bool(self.connected and self.client and not self._connection_degraded),
            connected_mode=mode_snapshot,
            autotrade_armed=bool(self.autotrade_armed),
            deployment=deployment,
            signal=sig,
            news_blocked=news_blocked,
            runtime_available=runtime_available,
            runtime_reason="Контроллер исполнения не инициализирован",
        )
        if sig is not None and key:
            execution_readiness["signal_key"] = key
            self._store_execution_readiness(execution_readiness)
            if not execution_readiness["ready"]:
                block_key = f"EXECUTIONREADINESS|{key}|{execution_readiness['primary_code']}"
                if self.notification_state.is_new(block_key):
                    self.notification_state.mark(block_key)
                    self._emit_event({
                        "type": "EXECUTION BLOCK",
                        "strategy": strategy_snapshot,
                        "symbol": symbol,
                        "tf": analysis.execution_tf,
                        "regime": analysis.regime,
                        "quality": sig.score,
                        "decision": execution_readiness["primary_code"],
                        "message": readiness_summary(execution_readiness),
                    })
        if not (real_actions_requested or shadow_actions_enabled):
            return

        # Portfolio Intelligence is evaluated immediately before any strategy can add
        # account risk. Fresh broker state is used deliberately; existing engine-level
        # hard guards remain the final line of defence.
        effective, genome_decision = self._effective_strategy_settings(symbol, analysis, strategy_snapshot)
        effective["deployment_mode"] = deployment.deployment_mode
        effective["deployment_reason"] = deployment.reason
        effective["deployment_allow_new_risk"] = deployment.broker_new_risk_allowed
        effective["shadow_mode_enabled"] = deployment.shadow_allowed
        # A strategy has one risk budget shared across all active directional TFs.
        # Without this layer, simultaneous M5..D1 signals could each consume the full
        # strategy budget and silently multiply portfolio risk.
        if strategy_snapshot in ("SMART_MONEY", "OLD_MONEY") and bool(effective.get("mtf_share_directional_risk", True)):
            share = timeframe_risk_share(analysis.execution_tf, self._selected_algorithm_tfs(strategy_snapshot), effective)
            effective["portfolio_risk_pct"] = float(effective.get("portfolio_risk_pct", 1.0)) * share
            effective["risk_per_trade_pct"] = float(effective.get("risk_per_trade_pct", 0.5)) * share
            effective["mtf_risk_share"] = share
        portfolio_decision = None
        open_trades = []
        margin = {}
        try:
            open_trades = self.client.get_trades(True) if self.client else []
            margin = self.client.get_margin_level() if self.client else {}
            portfolio_decision = self.portfolio_engine.evaluate(
                effective, symbol, strategy_snapshot, analysis, sig, open_trades, margin, genome_decision,
            )
            effective = apply_portfolio_decision(effective, portfolio_decision)
            if sig is not None or portfolio_decision.existing_basket:
                self._record_portfolio_decision(portfolio_decision, analysis.execution_tf, sig.score if sig else None)
        except Exception as exc:
            # Fail closed for new risk, but basket controllers will still be called so
            # they can close/manage existing positions.
            effective = dict(effective)
            effective["portfolio_allow_new_risk"] = False
            effective["portfolio_intelligence_multiplier"] = 0.0
            effective["portfolio_intelligence_reason"] = f"Portfolio Intelligence error: {exc}"
            portfolio_decision = None

        global_risk_decision = None
        try:
            global_risk_decision = self.global_risk_kernel.evaluate(
                effective, self.client, self.forensic_audit,
                open_trades=open_trades, margin=margin, strategy=strategy_snapshot,
            )
            effective = apply_global_risk_decision(effective, global_risk_decision)
        except Exception as exc:
            global_risk_decision = GlobalRiskDecision(
                "BLOCK", False, 0.0, f"Global Risk Kernel error: {exc}",
                (f"Global Risk Kernel error: {exc}",), {}, datetime.now(timezone.utc).isoformat(),
            )
            effective = apply_global_risk_decision(effective, global_risk_decision)
        self._record_global_risk_decision(
            global_risk_decision, strategy_snapshot, symbol, analysis.execution_tf,
        )
        if sig is not None and key:
            execution_readiness = evaluate_execution_readiness(
                self.s,
                strategy=strategy_snapshot,
                symbol=symbol,
                timeframe=analysis.execution_tf,
                connected=bool(self.connected and self.client and not self._connection_degraded),
                connected_mode=mode_snapshot,
                autotrade_armed=bool(self.autotrade_armed),
                deployment=deployment,
                signal=sig,
                news_blocked=news_blocked,
                portfolio_decision=portfolio_decision,
                global_risk_decision=global_risk_decision,
                runtime_available=runtime_available,
                runtime_reason="Контроллер исполнения не инициализирован",
            )
            execution_readiness["signal_key"] = key
            self._store_execution_readiness(execution_readiness)
        if not deployment.broker_new_risk_allowed:
            effective["portfolio_allow_new_risk"] = False
            effective["deployment_allow_new_risk"] = False

        episode_id = ""
        if sig is not None and key:
            try:
                episode_id = self.forensic_audit.start_episode(
                    signal_key=key, signal=sig, analysis=analysis, strategy=strategy_snapshot,
                    symbol=symbol, mode=mode_snapshot, portfolio_decision=portfolio_decision,
                    settings=effective, algorithms=self._active_algorithm_snapshot(), client=self.client,
                    global_risk_decision=global_risk_decision, deployment=deployment,
                )
            except Exception:
                episode_id = ""

        # Shadow Mode continues even when AUTO is disarmed. It has no reference to a
        # broker command method and therefore cannot place or modify a real order.
        same_symbol_open = any(
            self._norm_symbol(str(row.get("symbol") or "")) == symbol_norm for row in open_trades
        )
        existing_basket = bool(getattr(portfolio_decision, "existing_basket", False)) or (
            basket_strategy and same_symbol_open
        )
        real_actions_enabled = bool(
            real_actions_requested and (deployment.broker_new_risk_allowed or existing_basket)
        )
        if not real_actions_enabled:
            if episode_id and real_actions_requested:
                self.forensic_audit.mark_real_skipped(
                    episode_id, "DEPLOYMENT_BLOCK", deployment.reason,
                )
            return
        effective["audit_episode_id"] = episode_id

        if basket_strategy:
            if strategy_snapshot == "GRID_MARTINGALE":
                controller = self.grid_trader
            elif strategy_snapshot == "LUIZA":
                controller = self.luiza_trader
            else:
                controller = self.hare_trader
            if not controller:
                self._store_execution_readiness(with_execution_result(
                    execution_readiness, "BLOCKED", "RUNTIME", "Контроллер recovery-стратегии не инициализирован",
                ))
                return
            prefix = {"GRID_MARTINGALE": "GRID", "HERMAN_RECOVERY": "HARE", "LUIZA": "LUIZA"}[strategy_snapshot]
            seed_key = f"{prefix}SEED|" + key if key else None
            seed_for_trade = sig
            if seed_key and not self.notification_state.is_new(seed_key):
                seed_for_trade = None
                if sig is not None:
                    self._store_execution_readiness(with_execution_result(
                        execution_readiness, "BLOCKED", "DUPLICATE_SIGNAL",
                        "Этот recovery-сигнал уже был обработан; повторная корзина не открывается",
                    ))
            try:
                actions = controller.process(
                    symbol, candles, seed_for_trade, effective, mode_snapshot,
                    real_armed=self.real_armed, news_blocked=news_blocked,
                )
            except TradingGuardError as e:
                self._store_execution_readiness(with_execution_result(
                    execution_readiness, "BLOCKED", f"{prefix}_GUARD_BLOCK", str(e),
                ))
                if episode_id:
                    self.forensic_audit.mark_real_skipped(episode_id, f"{prefix}_GUARD_BLOCK", str(e))
                block_key = f"{prefix}BLOCK|{symbol}|{str(e)[:100]}"
                if self.notification_state.is_new(block_key):
                    self.notification_state.mark(block_key)
                    self._emit_event({"type": f"{prefix} BLOCK", "strategy": strategy_snapshot, "symbol": symbol,
                                      "tf": analysis.execution_tf, "regime": analysis.regime,
                                      "quality": sig.score if sig else "", "message": str(e)})
                return
            except Exception as e:
                self._store_execution_readiness(with_execution_result(
                    execution_readiness, "ERROR", f"{prefix}_ERROR", str(e),
                ))
                if episode_id:
                    self.forensic_audit.mark_real_skipped(episode_id, f"{prefix}_ERROR", str(e))
                error_key = f"{prefix}ERROR|{symbol}|{str(e)[:100]}"
                if self.notification_state.is_new(error_key):
                    self.notification_state.mark(error_key)
                    self._emit_event({"type": f"{prefix} ERROR", "strategy": strategy_snapshot, "symbol": symbol,
                                      "tf": analysis.execution_tf, "regime": analysis.regime,
                                      "quality": sig.score if sig else "", "message": str(e)})
                return
            for action in actions:
                if action.kind == "START" and action.result and action.result.accepted and seed_key:
                    self.notification_state.mark(seed_key)
                message = action.message
                if strategy_snapshot == "HERMAN_RECOVERY" and genome_decision:
                    message += f" • {genome_decision.reason}"
                if portfolio_decision:
                    message += f" • PIE ×{portfolio_decision.risk_multiplier:.2f}"
                if global_risk_decision:
                    message += f" • GRK {global_risk_decision.decision} ×{global_risk_decision.risk_multiplier:.2f}"
                self._emit_event({"type": f"{prefix} {action.kind}", "strategy": strategy_snapshot,
                                  "symbol": symbol, "tf": analysis.execution_tf, "regime": analysis.regime,
                                  "quality": sig.score if sig else "", "message": message})
                if action.kind == "BLOCK" and action.result is None:
                    self._store_execution_readiness(with_execution_result(
                        execution_readiness, "BLOCKED", f"{prefix}_BLOCK", action.message,
                    ))
                if action.result is not None:
                    result_status = "ORDER_ACCEPTED" if action.result.accepted else "ORDER_REJECTED"
                    self._store_execution_readiness(with_execution_result(
                        execution_readiness, result_status, result_status, action.result.message or action.message,
                    ))
                    action_episode = episode_id or self.forensic_audit.latest_episode_id(strategy_snapshot, symbol)
                    if action_episode:
                        try:
                            self.forensic_audit.record_unplanned_result(
                                action_episode, action.result, strategy=strategy_snapshot,
                                timeframe=analysis.execution_tf, settings=effective,
                                algorithms=self._active_algorithm_snapshot(),
                            )
                        except Exception:
                            pass
                    self._emit_trade(action.result)
                if (bool(self.s.get("notifications_enabled", True)) and bool(self.s.get("notify_grid_actions", True)) and notify_match):
                    akey = f"{prefix}ACT|{symbol}|{action.kind}|{action.level}|{action.message[:80]}"
                    if self.notification_state.is_new(akey):
                        self.notification_state.mark(akey)
                        self.notifier.send(f"{symbol} • {prefix} {action.kind}", message, sound=bool(self.s.get("notification_sound", True)))
            return

        if sig is None or key is None or not self.trader:
            return
        if portfolio_decision is not None and not portfolio_decision.allowed:
            self._store_execution_readiness(with_execution_result(
                execution_readiness, "BLOCKED", "PIE_BLOCK", portfolio_decision.reason,
            ))
            if episode_id:
                self.forensic_audit.mark_real_skipped(episode_id, "PIE_BLOCK", portfolio_decision.reason)
            block_key = "PIEBLOCK|" + key + "|" + portfolio_decision.reason[:80]
            if self.notification_state.is_new(block_key):
                self.notification_state.mark(block_key)
                self._emit_event({"type": "PIE BLOCK", "strategy": strategy_snapshot, "symbol": symbol,
                                  "tf": analysis.execution_tf, "regime": analysis.regime, "quality": sig.score,
                                  "decision": "BLOCK", "message": portfolio_decision.reason})
            return
        if global_risk_decision is not None and not global_risk_decision.allowed:
            self._store_execution_readiness(with_execution_result(
                execution_readiness, "BLOCKED", "GLOBAL_RISK_BLOCK", global_risk_decision.reason,
            ))
            if episode_id:
                self.forensic_audit.mark_real_skipped(episode_id, "GLOBAL_RISK_BLOCK", global_risk_decision.reason)
            block_key = "GRKBLOCK|" + key + "|" + global_risk_decision.reason[:80]
            if self.notification_state.is_new(block_key):
                self.notification_state.mark(block_key)
                self._emit_event({"type": "GLOBAL RISK BLOCK", "strategy": strategy_snapshot, "symbol": symbol,
                                  "tf": analysis.execution_tf, "regime": analysis.regime, "quality": sig.score,
                                  "decision": "BLOCK", "message": global_risk_decision.reason})
            return
        intent_id = ""
        try:
            plan = self.trader.build_plan(
                symbol, analysis.execution_tf, sig, candles[sig.entry_idx].time_ms,
                mode_snapshot, effective, real_armed=self.real_armed, news_blocked=news_blocked,
                strategy=strategy_snapshot,
            )
            if episode_id:
                intent_id = self.forensic_audit.begin_order_intent(
                    episode_id, plan, strategy=strategy_snapshot, timeframe=analysis.execution_tf,
                    expected_comment=self.trader._strategy_comment_prefix(strategy_snapshot, analysis.execution_tf),
                    settings=effective, algorithms=self._active_algorithm_snapshot(),
                )
            result = self.trader.execute(plan, effective)
            if intent_id:
                self.forensic_audit.complete_order_intent(intent_id, result)
        except TradingGuardError as e:
            self._store_execution_readiness(with_execution_result(
                execution_readiness, "BLOCKED", "EXECUTION_GUARD_BLOCK", str(e),
            ))
            if episode_id:
                self.forensic_audit.mark_real_skipped(episode_id, "EXECUTION_GUARD_BLOCK", str(e))
            block_key = "AUTOBLOCK|" + key + "|" + str(e)[:80]
            if self.notification_state.is_new(block_key):
                self.notification_state.mark(block_key)
                self._emit_event({"type": "AUTO BLOCK", "strategy": strategy_snapshot, "symbol": symbol,
                                  "tf": analysis.execution_tf, "regime": analysis.regime, "quality": sig.score, "message": str(e)})
            return
        except Exception as e:
            self._store_execution_readiness(with_execution_result(
                execution_readiness, "ERROR", "EXECUTION_ERROR", str(e),
            ))
            if episode_id:
                self.forensic_audit.mark_real_skipped(episode_id, "EXECUTION_ERROR", str(e))
            error_key = "AUTOERROR|" + key + "|" + str(e)[:80]
            if self.notification_state.is_new(error_key):
                self.notification_state.mark(error_key)
                self._emit_event({"type": "AUTO ERROR", "strategy": strategy_snapshot, "symbol": symbol,
                                  "tf": analysis.execution_tf, "regime": analysis.regime, "quality": sig.score, "message": str(e)})
            return
        result_status = "ORDER_ACCEPTED" if result.accepted else "ORDER_REJECTED"
        self._store_execution_readiness(with_execution_result(
            execution_readiness, result_status, result_status, result.message or result_status,
        ))
        self._emit_trade(result)
        if bool(self.s.get("notifications_enabled", True)) and bool(self.s.get("notify_trade_execution", True)):
            title = f"AUTO {result.status} • {symbol} {sig.side}"
            pie_text = f" • PIE ×{portfolio_decision.risk_multiplier:.2f}" if portfolio_decision else ""
            risk_text = f" • GRK {global_risk_decision.decision} ×{global_risk_decision.risk_multiplier:.2f}" if global_risk_decision else ""
            msg = f"{strategy_label(strategy_snapshot)} • Lot {result.plan.volume if result.plan else 0} • Order {result.order or '—'}{pie_text}{risk_text} • {result.message or ''}"
            self.notifier.send(title, msg, sound=bool(self.s.get("notification_sound", True)))


    def _show_scan(self, rows):
        for x in self.scan_tree.get_children():
            self.scan_tree.delete(x)
        if hasattr(self, "mtf_tree"):
            for x in self.mtf_tree.get_children(): self.mtf_tree.delete(x)
        self.scan_cache = {}
        rows = sorted(rows, key=lambda r: ((r.get("latest").score if r.get("latest") else 0), (r.get("latest").rr if r.get("latest") else 0)), reverse=True)
        for row in rows:
            sym = row["symbol"]
            strat = row.get("strategy", self._active_strategy())
            if row.get("error"):
                iid = self.scan_tree.insert("", "end", values=(sym, strategy_label(strat), "—", "ERR", "ERR", "—", "—", "—", "—", "—", "—", "—", row["error"][:18]))
                self.scan_cache[iid] = row
                continue
            a = row["analysis"]
            latest = row["latest"]
            dt = ""
            if latest and row["candles"]:
                dt = datetime.fromtimestamp(row["candles"][latest.entry_idx].time_ms / 1000).strftime("%d.%m %H:%M")
            if strat in RECOVERY_STRATEGIES:
                prob = "basket n/a"
            else:
                prob = f"{latest.historical_hit_rate:.0f}%" if latest and latest.historical_hit_rate is not None else "н/д"
            iid = self.scan_tree.insert("", "end", values=(
                sym, strategy_label(strat), a.execution_tf, a.regime, a.consensus, f"{a.alignment}%",
                latest.side if latest else "—", latest.grade if latest else "—",
                f"{latest.score}%" if latest else "—", prob, ("basket" if strat in RECOVERY_STRATEGIES and latest else f"{latest.rr:.2f}" if latest else "—"), dt, row["news"],
            ))
            self.scan_cache[iid] = row
            if hasattr(self, "mtf_tree") and not row.get("error"):
                bias_tf = a.biases.get(a.execution_tf, "RANGE")
                self.mtf_tree.insert("", "end", values=(sym, a.execution_tf, bias_tf, a.consensus, f"{a.alignment}%", a.regime, strategy_label(strat), latest.side if latest else "—", f"{latest.score}%" if latest else "—"))
        if hasattr(self, "mtf_global_lbl"):
            side, pct = global_bias(rows)
            self.mtf_global_lbl.config(text=f"GLOBAL BIAS: {side} {pct}% • {', '.join(self._selected_algorithm_tfs())}")

    def _scanner_open(self, _):
        sel = self.scan_tree.selection()
        if sel and sel[0] in self.scan_cache:
            row = self.scan_cache[sel[0]]
            if row.get("analysis"):
                if row.get("strategy"):
                    self.strategy.set(row["strategy"])
                    self.s["active_strategy"] = row["strategy"]
                self.symbol.set(row["symbol"])
                self._show_symbol(row["symbol"], row["candles"], row["analysis"], row["signals"], row["levels"])

    def _show_event(self, ev):
        now = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        self.alert_tree.insert("", 0, values=(now, ev.get("type", ""), ev.get("symbol", ""), ev.get("tf", ""), f"{ev.get('quality','')}%" if ev.get("quality", "") != "" else "", ev.get("message", "")))

    def _show_trade(self, result: TradeResult):
        p = result.plan
        now = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        strategy = ""
        if p and p.signal_key:
            prefix = p.signal_key.split("|", 1)[0]
            if prefix.startswith("GRID"):
                strategy = "Grid"
            elif prefix.startswith("LUIZA"):
                strategy = "Luiza Strategy"
            elif prefix.startswith("HARE") or prefix.startswith("HERMAN_RECOVERY"):
                strategy = "Herman Recovery"
            else:
                strategy = strategy_label(prefix)
        self.trade_tree.insert("", 0, values=(
            now, p.mode.upper() if p else "", strategy, p.symbol if p else "", p.side if p else "",
            p.volume if p else "", result.status, result.order or "", p.price if p else "",
            p.stop if p else "", p.target if p else "", result.message,
        ))
        self._show_event({"type": "TRADE", "symbol": p.symbol if p else "", "tf": "", "quality": p.quality if p else "", "message": f"{result.status} order={result.order or '—'} {result.message}"})

    # ---------- automatic monitoring ----------
    def _monitor_changed(self):
        if self.monitor_var.get():
            if not self.connected:
                self.monitor_var.set(False)
                messagebox.showinfo("Мониторинг", "Сначала подключитесь к xAPI.")
                return
            self._schedule_monitor(immediate=True)
        elif self._monitor_job:
            try:
                self.after_cancel(self._monitor_job)
            except Exception:
                pass
            self._monitor_job = None

    def _schedule_monitor(self, immediate=False):
        if not self.monitor_var.get():
            return
        delay = 200 if immediate else max(20, int(self.s.get("monitor_interval_sec", 60))) * 1000
        if self._monitor_job:
            try:
                self.after_cancel(self._monitor_job)
            except Exception:
                pass
        self._monitor_job = self.after(delay, self._monitor_tick)

    def _monitor_tick(self):
        self._monitor_job = None
        if (self.monitor_var.get() and self.connected and not self._connection_degraded
                and not self.scan_lock.locked()):
            strategies = self._scan_enabled_strategies()
            tf_snapshot = {st: self._selected_algorithm_tfs(st) for st in strategies}
            if hasattr(self, "mtf_mode_var"):
                self.s["mtf_mode"] = self.mtf_mode_var.get()
            mode_snapshot = self.connected_mode or self.mode.get().lower()
            self._thread(lambda: self._scan_worker(process_actions=True, tf_snapshot=tf_snapshot, mode_snapshot=mode_snapshot, strategy_snapshot=strategies), busy=False)
        self._schedule_monitor(immediate=False)

    def _auto_chart_changed(self):
        if self.auto_chart_var.get():
            self._auto_chart_tick()
        elif self._chart_job:
            try:
                self.after_cancel(self._chart_job)
            except Exception:
                pass
            self._chart_job = None

    def _auto_chart_tick(self):
        if not self.auto_chart_var.get():
            return
        if self.connected and not self._connection_degraded:
            self.refresh_symbol()
        self._chart_job = self.after(max(10, int(self.s.get("auto_refresh_sec", 60))) * 1000, self._auto_chart_tick)

    # ---------- connection heartbeat / always-on supervisor ----------
    def _runtime_connection_count(self):
        secondary = 0
        state = self.__dict__
        manager = state.get("multi_accounts")
        if manager is not None:
            try:
                secondary = manager.connected_count()
            except Exception:
                secondary = 0
        return int(bool(state.get("connected") or state.get("_connection_degraded") or state.get("_pending_connection"))) + secondary

    def _schedule_heartbeat(self):
        if self._heartbeat_job:
            try:
                self.after_cancel(self._heartbeat_job)
            except Exception:
                pass
            self._heartbeat_job = None
        if self.__dict__.get("_closing", False) or self._runtime_connection_count() <= 0:
            return
        interval = max(30, int(self.__dict__.get("s", {}).get("xapi_heartbeat_sec", 120) or 120))
        self._heartbeat_job = self.after(interval * 1000, self._heartbeat_tick)

    def _heartbeat_tick(self):
        self._heartbeat_job = None
        if self._closing:
            return

        manager = self.__dict__.get("multi_accounts")
        has_secondary = bool(manager is not None and manager.connected_count() > 0)
        check_primary = bool(self.connected and self.client and not self._connection_degraded)

        if check_primary or has_secondary:
            def _heartbeat_all():
                # Secondary sessions are intentionally supervised even while MAIN is
                # degraded.  One broker/account outage must never freeze recovery of
                # the others.
                secondary = manager.health_check() if has_secondary else []
                primary = None
                if check_primary:
                    try:
                        primary = self.client.get_current_user_data()
                    except Exception as exc:
                        # Heartbeat failures must enter the same supervised recovery
                        # path as transport failures from ordinary workers.  Do not
                        # surface recurring modal dialogs during weekend/maintenance
                        # windows.  Only explicit credential/TLS failures are terminal.
                        if is_permanent_xapi_error(exc):
                            return "connection_reconnect_failed", str(exc)
                        return "connection_degraded", {
                            "message": transient_xapi_summary(exc) if is_transient_xapi_error(exc) else str(exc),
                            "status_code": transient_http_status(exc),
                        }
                return "noop", {"primary": primary, "secondary": secondary}
            self._thread(_heartbeat_all, busy=False)

        # Heartbeat is a permanent supervisor timer. MAIN reconnect has its own
        # backoff loop; this timer keeps A2..A4 alive independently.
        self._schedule_heartbeat()

    # ---------- supervised xAPI recovery ----------
    def _reset_connection_recovery(self, *, cancel_job: bool = False):
        if cancel_job and self._reconnect_job:
            try:
                self.after_cancel(self._reconnect_job)
            except Exception:
                pass
        self._reconnect_job = None
        self._reconnect_attempt = 0
        self._reconnect_inflight = False
        self._reconnect_next_at = 0.0
        self._connection_degraded = False
        self._connection_degraded_since = 0.0
        self._connection_last_error = ""
        self._connection_last_status = None

    def _handle_connection_degraded(self, payload):
        info = dict(payload or {})
        first_failure = not self._connection_degraded
        self._connection_degraded = True
        self._reconnect_inflight = False
        self._connection_last_error = str(info.get("message") or "Связь с xAPI временно недоступна")
        self._connection_last_status = info.get("status_code")
        if not self._connection_degraded_since:
            self._connection_degraded_since = time.time()
        self.status_lbl.config(text="  XAPI WAITING / RECONNECTING  ", bg=GOLD)
        if first_failure:
            self._emit_event({
                "type": "XAPI DEGRADED",
                "decision": "PAUSE_NEW_ORDERS",
                "message": self._connection_last_error + "; MARK остаётся запущен и будет восстанавливать сессию автоматически",
            })
        if bool(self.__dict__.get("s", {}).get("xapi_always_on", True)):
            self._schedule_reconnect()
        manager = self.__dict__.get("multi_accounts")
        if manager is not None:
            try:
                if manager.connected_count() > 0:
                    self._schedule_heartbeat()
            except Exception:
                pass

    def _schedule_reconnect(self, *, immediate: bool = False):
        if self._closing or self._reconnect_job or self._reconnect_inflight:
            return
        if not bool(self.__dict__.get("s", {}).get("xapi_always_on", True)):
            return
        if self.client is None and self._pending_connection is None:
            return
        if immediate:
            delay = 0.2
        else:
            index = min(self._reconnect_attempt, len(XAPI_RECONNECT_DELAYS_SEC) - 1)
            delay = float(XAPI_RECONNECT_DELAYS_SEC[index])
            max_delay = max(30.0, float(self.__dict__.get("s", {}).get("xapi_reconnect_max_sec", 300) or 300))
            delay = min(delay, max_delay)
            self._reconnect_attempt += 1
        self._reconnect_next_at = time.time() + delay
        self._reconnect_job = self.after(max(1, int(delay * 1000)), self._reconnect_tick)

    def _reconnect_tick(self):
        self._reconnect_job = None
        self._reconnect_next_at = 0.0
        if self._closing or self._reconnect_inflight:
            return
        if self.client is None and self._pending_connection is None:
            return
        self._reconnect_inflight = True
        self._thread(self._reconnect_attempt_worker, busy=False)

    def _reconnect_attempt_worker(self):
        try:
            if self.client is None:
                if self._pending_connection is None:
                    raise RuntimeError("Нет данных для восстановления xAPI-сессии")
                return self._connect_worker(*self._pending_connection)

            user_data = self.client.get_current_user_data()
            margin = self.client.get_margin_level()
            # Reconciliation is part of the recovery barrier.  A socket is not
            # considered recovered until forensic state can be synchronized.
            reconciliation = self.forensic_audit.reconcile(
                self.client,
                history_days=max(1, int(self.s.get("audit_reconcile_history_days", 90) or 90)),
                grace_sec=max(0.0, float(self.s.get("audit_order_grace_sec", 20.0) or 20.0)),
            )
            return "connection_recovered", (user_data, margin, reconciliation)
        except Exception as exc:
            if is_transient_xapi_error(exc):
                raise
            if is_permanent_xapi_error(exc):
                return "connection_reconnect_failed", str(exc)
            # Unknown post-auth broker errors are treated as operational by the
            # always-on supervisor. Fail closed, keep ARM in memory, and try later.
            return "connection_reconnect_wait", {"message": str(exc), "status_code": transient_http_status(exc)}

    def _handle_connection_reconnect_wait(self, payload):
        info = dict(payload or {})
        self._reconnect_inflight = False
        self._connection_degraded = True
        self._connection_last_error = str(info.get("message") or "xAPI recovery is still waiting")
        self._connection_last_status = info.get("status_code")
        self.status_lbl.config(text="  XAPI WAITING / RECONNECTING  ", bg=GOLD)
        # Do not spam modal dialogs or event journal for every weekend retry.
        self._schedule_reconnect()
        manager = self.__dict__.get("multi_accounts")
        if manager is not None:
            try:
                if manager.connected_count() > 0:
                    self._schedule_heartbeat()
            except Exception:
                pass

    def _handle_connection_recovered(self, payload):
        user_data, margin, reconciliation = payload
        started = self._connection_degraded_since
        attempts = self._reconnect_attempt
        self._reset_connection_recovery(cancel_job=True)
        self.connected = True
        col = GREEN if self.mode.get() == "demo" else RED
        self.status_lbl.config(text=f"  {self.mode.get().upper()} CONNECTED  ", bg=col)
        eq = float((margin or {}).get("equity", 0) or 0)
        try:
            risk_txt = risk_summary(self.s, eq)
        except Exception as exc:
            risk_txt = f"Risk: {exc}"
        self.account_lbl.config(text=(
            f"Аккаунт: {(user_data or {}).get('currency','')} • Equity {eq:,.2f} • "
            f"Free margin {float((margin or {}).get('margin_free',0) or 0):,.2f} • {risk_txt}"
        ))
        downtime = max(0.0, time.time() - started) if started else 0.0
        details = f"связь восстановлена за {downtime:.0f} сек.; попыток {attempts}"
        if isinstance(reconciliation, dict):
            details += (
                f"; сверка matched {reconciliation.get('matched',0)}, "
                f"issues {reconciliation.get('issues',0)}"
            )
        self._emit_event({"type": "XAPI RECOVERED", "decision": "RESUME_MONITORING", "message": details})
        try:
            self._refresh_forensic_tables()
        except Exception:
            pass
        self._schedule_heartbeat()
        if self.monitor_var.get():
            self._schedule_monitor(immediate=True)
        if self.auto_chart_var.get():
            self.refresh_symbol()

    def _handle_connection_reconnect_failed(self, message):
        # Reserved for errors that explicitly require operator intervention
        # (certificate/credentials). Temporary market closure never reaches here.
        reason = str(message or "Не удалось восстановить авторизацию xAPI")
        self._reconnect_inflight = False
        self._emit_event({"type": "XAPI RECOVERY FAILED", "decision": "AUTO_DISARM", "message": reason})
        self.disconnect_api()
        messagebox.showerror(
            f"Mark 2 {self.VERSION}",
            "Автоматическое восстановление остановлено из-за ошибки, требующей вмешательства.\n\n"
            f"{reason}\n\nПроверьте сертификаты/учётные данные и подключитесь заново.",
        )

    # ---------- auto trading arm/disarm ----------
    def arm_autotrade(self):
        if not self.connected:
            messagebox.showwarning("Автоторговля", "Сначала подключитесь к xAPI.")
            return
        if self._connection_degraded:
            messagebox.showwarning("Автоторговля", "xAPI восстанавливает соединение. Новые заявки временно заблокированы.")
            return
        if not bool(self.s.get("autotrade_enabled", False)):
            messagebox.showinfo("Автоторговля", "Сначала включите 'Разрешить модуль автоторговли' в Настройках и сохраните параметры.")
            return
        mode = self.connected_mode or self.mode.get().lower()
        strategies = self._enabled_strategies() if bool(self.s.get("multi_strategy_enabled", True)) else [self._active_strategy()]
        labels = ", ".join(strategy_label(x) for x in strategies)
        selected_trade_symbols = parse_symbols(self.s.get("autotrade_symbols"), [])
        deployment_scope = deployment_scope_summary(
            self.s, mode, strategies=strategies, symbols=selected_trade_symbols,
        )
        if bool(self.s.get("deployment_matrix_enabled", True)) and deployment_scope["executable"] <= 0:
            target = "REAL" if mode == "real" else "DEMO"
            modes = ", ".join(f"{name}={count}" for name, count in sorted(deployment_scope["modes"].items())) or "нет строк"
            messagebox.showwarning(
                "Deployment Matrix",
                f"START AUTO остановлен: ни одна выбранная строка не разрешает {target}-исполнение.\n\n"
                f"Выбранный AUTO scope: {deployment_scope['total']} строк; {modes}.\n\n"
                f"Откройте Настройки → Исполнение сигнала и нажмите «Подготовить выбранное к {target}», "
                "либо точечно переведите нужные строки в Матрице запуска. SHADOW продолжает аудит, но broker order не отправляет.",
            )
            return
        scope_note = (
            f"Deployment Matrix: {deployment_scope['executable']}/{deployment_scope['total']} "
            f"строк выбранного AUTO scope разрешают {mode.upper()}-исполнение."
        )
        includes_grid = "GRID_MARTINGALE" in strategies
        includes_recovery = any(st in strategies for st in ("HERMAN_RECOVERY", "LUIZA"))
        includes_averaging = includes_grid or includes_recovery

        if includes_averaging:
            warning = (
                "В выбранном портфеле есть стратегия усреднения (Grid, HARE и/или Luiza). При движении рынка против корзины экспозиция может увеличиваться. "
                "Luiza использует заданное соотношение lot/deposit unit; при стандартных 0.01/$100 это 0.10 lot на $1000 до применения защитных лимитов. "
                "Max levels, max lot, hard stop, basket-loss, rollback, margin/spread/news guards остаются обязательными. Фактический убыток при гэпах/проскальзывании может быть выше расчетного."
            )
            if not messagebox.askyesno("Recovery/Grid — повышенный риск", warning + f"\n\nСтратегии AUTO: {labels}\nПродолжить ARM?"):
                return

        if mode == "real":
            if len(strategies) > 1 and includes_averaging:
                required = "MULTI RECOVERY REAL"
            elif len(strategies) > 1:
                required = "MULTI REAL"
            elif includes_grid:
                required = "MARTINGALE REAL"
            elif strategies == ["LUIZA"]:
                required = "LUIZA REAL"
            elif includes_recovery:
                required = "HARE REAL"
            else:
                required = "REAL"
            phrase = simpledialog.askstring(
                "REAL автоторговля",
                f"Это реальный торговый счет. AUTO-стратегии: {labels}.\n{scope_note}\n\nДля подтверждения введите: {required}",
                parent=self,
            )
            if phrase != required:
                messagebox.showwarning("REAL", "Подтверждение не выполнено. Автоторговля остается выключенной.")
                return
            text = (
                f"Разрешить программе автоматически открывать реальные сделки одновременно по стратегиям: {labels}?\n\n"
                f"{scope_note}\n\n"
                "Глобальные лимиты позиций/маржи и strategy-specific guards применяются перед каждой операцией. Убытки, гэпы и проскальзывание возможны."
            )
            if not messagebox.askyesno("Подтверждение REAL", text):
                return
            self.real_armed = True
        else:
            if not messagebox.askyesno("DEMO автоторговля", f"Включить автоматическую DEMO-торговлю по стратегиям: {labels}?\n\n{scope_note}"):
                return
            self.real_armed = False

        self.autotrade_armed = True
        short = "MULTI" if len(strategies) > 1 else {"SMART_MONEY":"SMC", "OLD_MONEY":"OLD", "GRID_MARTINGALE":"GRID", "HERMAN_RECOVERY":"HARE", "LUIZA":"LUIZA"}.get(strategies[0], strategies[0][:5])
        scope_badge = f"{deployment_scope['executable']}/{deployment_scope['total']}"
        self.trade_state_lbl.config(text=f"  AUTO {mode.upper()} {short} ARMED · {scope_badge}  ", bg=RED if mode == "real" else GREEN)
        self._show_event({
            "type": "AUTO", "symbol": "", "tf": "", "quality": "",
            "message": f"Autotrading armed for {mode.upper()}: {labels}; deployment {scope_badge}",
        })
        if not self.monitor_var.get():
            self.monitor_var.set(True)
            self._schedule_monitor(immediate=True)

    def disarm_autotrade(self, silent=False):
        was = self.autotrade_armed or self.real_armed
        self.autotrade_armed = False
        self.real_armed = False
        if hasattr(self, "trade_state_lbl"):
            self.trade_state_lbl.config(text="  AUTO OFF  ", bg="#38485a")
        if was and not silent:
            messagebox.showinfo("Автоторговля", "Новые автоматические действия отключены. Уже открытые позиции НЕ закрываются этой кнопкой. Для Grid/HARE broker-side SL/TP остаются, но новые уровни и динамическое управление корзиной прекращаются до повторного ARM.")

    # ---------- settings ----------
    def save_settings(self):
        try:
            float_keys = {
                "min_rr", "displacement_atr", "stop_buffer_atr", "autotrade_min_rr",
                "autotrade_min_history_rate", "risk_per_trade_pct", "max_risk_per_trade_pct",
                "fixed_lot", "max_margin_use_pct", "max_spread_pct",
                "old_rsi_long_trigger", "old_rsi_short_trigger", "old_pullback_atr", "old_stop_atr", "old_min_rr",
                "grid_boll_std", "grid_rsi_long", "grid_rsi_short", "grid_base_lot", "grid_multiplier",
                "grid_multiplier_hard_cap", "grid_spacing_atr", "grid_target_atr", "grid_hard_stop_atr",
                "grid_max_lot", "grid_max_basket_loss_pct", "grid_max_margin_use_pct", "grid_max_spread_pct",
                "hare_boll_std", "hare_rsi_long", "hare_rsi_short", "hare_fractal_rsi_long", "hare_fractal_rsi_short",
                "hare_smc_displacement_atr", "hare_smc_min_rr", "hare_base_lot", "hare_multiplier", "hare_multiplier_hard_cap",
                "hare_spacing_atr", "hare_rollback_atr", "hare_target_atr", "hare_target_decay_per_level", "hare_min_target_atr",
                "hare_hard_stop_atr", "hare_max_lot", "hare_max_basket_loss_pct", "hare_max_margin_use_pct", "hare_max_spread_pct",
                "luiza_deposit_unit", "luiza_lot_per_unit", "luiza_fixed_capital", "luiza_boll_std",
                "luiza_rsi_long", "luiza_rsi_short", "luiza_fractal_rsi_long", "luiza_fractal_rsi_short",
                "luiza_smc_displacement_atr", "luiza_smc_min_rr", "luiza_multiplier", "luiza_multiplier_hard_cap",
                "luiza_spacing_atr", "luiza_step_points", "luiza_rollback_atr", "luiza_target_atr",
                "luiza_target_decay_per_level", "luiza_min_target_atr", "luiza_hard_stop_atr", "luiza_max_lot",
                "luiza_max_basket_loss_pct", "luiza_max_margin_use_pct", "luiza_max_spread_pct",
                "reference_deposit", "portfolio_risk_pct", "portfolio_risk_hard_cap_pct",
                "portfolio_drawdown_brake_pct", "portfolio_drawdown_stop_pct", "portfolio_margin_brake_pct",
                "portfolio_margin_stop_pct", "portfolio_high_vol_ratio", "portfolio_min_risk_multiplier",
                "global_risk_daily_loss_pct", "global_risk_weekly_loss_pct", "global_risk_session_loss_pct",
                "global_risk_drawdown_stop_pct", "global_risk_max_open_risk_pct",
                "global_risk_max_total_volume", "global_risk_max_currency_exposure_lots",
                "global_risk_margin_brake_pct", "global_risk_margin_stop_pct",
                "global_risk_loss_cooldown_min", "global_risk_account_loss_cooldown_min", "global_risk_min_multiplier", "global_risk_cache_sec",
                "simple_min_lot",
            }
            for k, v in self.setting_vars.items():
                self.s[k] = float(v.get()) if k in float_keys else int(float(v.get()))
            for k, v in self.text_vars.items():
                self.s[k] = v.get().strip()
            for k, v in self.bool_vars.items():
                self.s[k] = bool(v.get())
            for k, v in self.choice_vars.items():
                self.s[k] = v.get()

            enabled = [k for k, v in self.strategy_enabled_vars.items() if bool(v.get())]
            if not enabled:
                raise ValueError("Выберите хотя бы одну стратегию для портфельного режима")
            self.s["enabled_strategies"] = enabled
            weights = {}
            for k, v in self.strategy_weight_vars.items():
                w = float(v.get())
                if w < 0:
                    raise ValueError("Вес стратегии не может быть отрицательным")
                weights[k] = w
            if self.s.get("risk_allocation_mode") == "weights" and sum(weights.values()) <= 0:
                raise ValueError("Для weight-распределения сумма весов должна быть > 0")
            self.s["strategy_risk_weights"] = weights

            if not 0 <= int(self.s["min_quality_score"]) <= 100:
                raise ValueError("Минимальное качество должно быть 0–100")
            if not 0 <= int(self.s["autotrade_min_quality"]) <= 100:
                raise ValueError("AUTO качество должно быть 0–100")
            if int(self.s["probability_min_sample"]) < 3:
                raise ValueError("Минимальная выборка истории должна быть не меньше 3")
            if int(self.s["monitor_interval_sec"]) < 20:
                raise ValueError("Мониторинг нельзя запускать чаще чем раз в 20 секунд")
            if float(self.s["risk_per_trade_pct"]) <= 0:
                raise ValueError("Legacy risk_per_trade_pct должен быть > 0")
            if float(self.s.get("simple_min_lot", 0.01)) <= 0:
                raise ValueError("Минимальный объём сделки должен быть больше 0")
            if float(self.s["risk_per_trade_pct"]) > float(self.s["max_risk_per_trade_pct"]):
                raise ValueError("Риск на сделку не может быть выше жесткого max риска")
            if float(self.s["reference_deposit"]) <= 0:
                raise ValueError("Расчетный депозит должен быть > 0")
            if float(self.s["portfolio_risk_pct"]) <= 0:
                raise ValueError("Portfolio risk должен быть > 0")
            if float(self.s["portfolio_risk_pct"]) > float(self.s["portfolio_risk_hard_cap_pct"]):
                raise ValueError("Portfolio risk превышает установленный hard cap")
            if float(self.s["portfolio_risk_hard_cap_pct"]) > 10:
                raise ValueError("Portfolio risk hard cap в этой версии ограничен 10%")
            if int(self.s["portfolio_max_cluster_baskets"]) < 1 or int(self.s["portfolio_max_cluster_baskets"]) > 12:
                raise ValueError("Portfolio max cluster baskets должен быть 1–12")
            if int(self.s["portfolio_max_symbol_strategies"]) < 1 or int(self.s["portfolio_max_symbol_strategies"]) > 4:
                raise ValueError("Portfolio max symbol strategies должен быть 1–4")
            if float(self.s["portfolio_drawdown_brake_pct"]) < 0 or float(self.s["portfolio_drawdown_stop_pct"]) <= float(self.s["portfolio_drawdown_brake_pct"]):
                raise ValueError("Portfolio DD stop должен быть выше DD brake")
            if float(self.s["portfolio_margin_brake_pct"]) < 0 or float(self.s["portfolio_margin_stop_pct"]) <= float(self.s["portfolio_margin_brake_pct"]):
                raise ValueError("Portfolio margin stop должен быть выше margin brake")
            if not 0 <= float(self.s["portfolio_min_risk_multiplier"]) <= 1:
                raise ValueError("Portfolio minimum risk multiplier должен быть 0–1")
            global_nonnegative = (
                "global_risk_daily_loss_pct", "global_risk_weekly_loss_pct", "global_risk_session_loss_pct",
                "global_risk_drawdown_stop_pct", "global_risk_max_open_risk_pct",
                "global_risk_max_total_volume", "global_risk_max_currency_exposure_lots",
                "global_risk_margin_brake_pct", "global_risk_margin_stop_pct",
                "global_risk_loss_cooldown_min", "global_risk_account_loss_cooldown_min", "global_risk_cache_sec",
            )
            if any(float(self.s.get(key, 0)) < 0 for key in global_nonnegative):
                raise ValueError("Global Risk: лимиты не могут быть отрицательными")
            global_margin_brake = float(self.s.get("global_risk_margin_brake_pct", 0))
            global_margin_stop = float(self.s.get("global_risk_margin_stop_pct", 0))
            if global_margin_stop > 0 and global_margin_brake > global_margin_stop:
                raise ValueError("Global Risk: margin brake не может быть выше margin stop")
            if not 0 <= float(self.s.get("global_risk_min_multiplier", 0.25)) <= 1:
                raise ValueError("Global Risk: minimum multiplier должен быть 0–1")
            if int(self.s.get("global_risk_consecutive_loss_limit", 0)) < 0:
                raise ValueError("Global Risk: strategy consecutive loss limit не может быть отрицательным")
            if int(self.s.get("global_risk_account_consecutive_loss_limit", 0)) < 0:
                raise ValueError("Global Risk: account consecutive loss limit не может быть отрицательным")
            if int(self.s["analytics_broker_sync_days"]) < 1 or int(self.s["analytics_broker_sync_days"]) > 3650:
                raise ValueError("Analytics broker sync days должен быть 1–3650")
            for strategy_name in self._enabled_strategies():
                if not self._selected_algorithm_tfs(strategy_name):
                    raise ValueError(f"Выберите хотя бы один таймфрейм для {strategy_name}")
            if int(self.s.get("mtf_min_confirmations", 2)) < 1 or int(self.s.get("mtf_min_confirmations", 2)) > 6:
                raise ValueError("MTF confirmations должен быть 1–6")
            if int(self.s.get("mtf_confirmation_min_alignment", 60)) < 0 or int(self.s.get("mtf_confirmation_min_alignment", 60)) > 100:
                raise ValueError("MTF alignment должен быть 0–100")
            if self._active_strategy() not in VALID_STRATEGIES:
                raise ValueError("Неизвестная торговая стратегия")
            if int(self.s["old_fast_ema"]) >= int(self.s["old_slow_ema"]):
                raise ValueError("Old Money: Fast EMA должна быть меньше Slow EMA")
            if not 0 <= int(self.s["old_min_quality"]) <= 100:
                raise ValueError("Old Money quality должно быть 0–100")
            if not 0 <= int(self.s["grid_min_quality"]) <= 100:
                raise ValueError("Grid quality должно быть 0–100")
            hard_cap = float(self.s["grid_multiplier_hard_cap"])
            mult = float(self.s["grid_multiplier"])
            if hard_cap < 1.0 or hard_cap > 2.0:
                raise ValueError("Grid multiplier hard cap должен быть в диапазоне 1.0–2.0")
            if mult < 1.0 or mult > hard_cap:
                raise ValueError("Grid multiplier должен быть >=1.0 и не выше hard cap")
            if int(self.s["grid_max_levels"]) < 1 or int(self.s["grid_max_levels"]) > 8:
                raise ValueError("Grid max levels должен быть 1–8")
            if int(self.s["grid_max_total_positions"]) < int(self.s["grid_max_levels"]):
                raise ValueError("Grid max total positions не может быть меньше max levels одной корзины")
            if float(self.s["grid_base_lot"]) <= 0 or float(self.s["grid_max_lot"]) < float(self.s["grid_base_lot"]):
                raise ValueError("Grid max lot должен быть не меньше base lot")
            if float(self.s["grid_max_basket_loss_pct"]) <= 0 or float(self.s["grid_max_basket_loss_pct"]) > 10:
                raise ValueError("Grid max basket loss должен быть >0 и <=10% equity")
            if float(self.s["grid_hard_stop_atr"]) <= 0:
                raise ValueError("Grid hard stop ATR должен быть > 0")
            if str(self.s.get("grid_spacing_mode", "ATR")).upper() == "ATR" and float(self.s["grid_hard_stop_atr"]) <= float(self.s["grid_spacing_atr"]):
                raise ValueError("Grid hard stop ATR должен быть дальше первого ATR grid spacing")
            if str(self.s.get("grid_spacing_mode", "ATR")).upper() == "FIBONACCI":
                fibs = parse_fib_ratios(self.s.get("grid_fib_ratios"))
                if not fibs:
                    raise ValueError("Для Fibonacci Grid укажите хотя бы один корректный коэффициент")
                if int(self.s["grid_max_levels"]) > len(fibs) + 1:
                    raise ValueError("Grid max levels не может превышать 1 + количество Fibonacci уровней")
                if int(self.s["grid_fib_lookback"]) < 10:
                    raise ValueError("Fibonacci lookback должен быть не меньше 10 баров")

            if not 0 <= int(self.s["hare_min_quality"]) <= 100:
                raise ValueError("HARE quality должно быть 0–100")
            hcap = float(self.s["hare_multiplier_hard_cap"])
            hmult = float(self.s["hare_multiplier"])
            if hcap < 1.0 or hcap > 1.70:
                raise ValueError("HARE multiplier hard cap должен быть в диапазоне 1.0–1.70")
            if str(self.s.get("hare_volume_mode","PROGRESSIVE")).upper() == "PROGRESSIVE" and (hmult < 1.0 or hmult > hcap):
                raise ValueError("HARE multiplier должен быть >=1 и не выше hard cap")
            if int(self.s["hare_max_levels"]) < 1 or int(self.s["hare_max_levels"]) > 8:
                raise ValueError("HARE max levels должен быть 1–8")
            if int(self.s["hare_max_total_positions"]) < int(self.s["hare_max_levels"]):
                raise ValueError("HARE max total positions не может быть меньше max levels")
            if float(self.s["hare_max_basket_loss_pct"]) <= 0 or float(self.s["hare_max_basket_loss_pct"]) > 10:
                raise ValueError("HARE max basket loss должен быть >0 и <=10% equity")
            if float(self.s["hare_hard_stop_atr"]) <= 0:
                raise ValueError("HARE hard stop ATR должен быть >0")
            if str(self.s.get("hare_spacing_mode","FIBONACCI")).upper() == "ATR" and float(self.s["hare_hard_stop_atr"]) <= float(self.s["hare_spacing_atr"]):
                raise ValueError("HARE hard stop должен быть дальше первого ATR spacing")
            if str(self.s.get("hare_spacing_mode","FIBONACCI")).upper() == "FIBONACCI":
                hfibs = parse_fib_ratios(self.s.get("hare_fib_ratios"))
                if not hfibs:
                    raise ValueError("HARE Fibonacci ratios пусты/некорректны")
                if int(self.s["hare_max_levels"]) > len(hfibs) + 1:
                    raise ValueError("HARE max levels не может превышать 1 + число Fibonacci ratios")
                if int(self.s["hare_fib_lookback"]) < 10:
                    raise ValueError("HARE Fibonacci lookback должен быть >=10")
            if float(self.s["hare_rollback_atr"]) < 0:
                raise ValueError("HARE rollback ATR не может быть отрицательным")
            if int(self.s["hare_hybrid_min_models"]) < 1 or int(self.s["hare_hybrid_min_models"]) > 3:
                raise ValueError("HARE hybrid min models должен быть 1–3")

            if float(self.s["luiza_deposit_unit"]) <= 0 or float(self.s["luiza_lot_per_unit"]) <= 0:
                raise ValueError("Luiza: deposit unit и lot per unit должны быть > 0")
            if str(self.s.get("luiza_capital_source", "EQUITY")).upper() == "FIXED" and float(self.s["luiza_fixed_capital"]) <= 0:
                raise ValueError("Luiza: fixed capital должен быть > 0")
            if not 0 <= int(self.s["luiza_min_quality"]) <= 100:
                raise ValueError("Luiza quality должно быть 0–100")
            lcap = float(self.s["luiza_multiplier_hard_cap"])
            lmult = float(self.s["luiza_multiplier"])
            if lcap < 1.0 or lcap > 1.70:
                raise ValueError("Luiza multiplier hard cap должен быть в диапазоне 1.0–1.70")
            if str(self.s.get("luiza_volume_mode", "PROGRESSIVE")).upper() == "PROGRESSIVE" and not 1.0 <= lmult <= lcap:
                raise ValueError("Luiza multiplier должен быть >=1 и не выше hard cap")
            if int(self.s["luiza_max_levels"]) < 1 or int(self.s["luiza_max_levels"]) > 8:
                raise ValueError("Luiza max levels должен быть 1–8")
            if int(self.s["luiza_max_total_positions"]) < int(self.s["luiza_max_levels"]):
                raise ValueError("Luiza max total positions не может быть меньше max levels")
            if float(self.s["luiza_max_lot"]) <= 0:
                raise ValueError("Luiza max lot должен быть > 0")
            if not 0 < float(self.s["luiza_max_basket_loss_pct"]) <= 10:
                raise ValueError("Luiza max basket loss должен быть >0 и <=10% equity")
            if float(self.s["luiza_hard_stop_atr"]) <= 0 or float(self.s["luiza_rollback_atr"]) < 0:
                raise ValueError("Luiza hard stop должен быть >0, rollback — неотрицательным")
            lspacing = str(self.s.get("luiza_spacing_mode", "ATR")).upper()
            if lspacing == "ATR" and float(self.s["luiza_hard_stop_atr"]) <= float(self.s["luiza_spacing_atr"]):
                raise ValueError("Luiza hard stop должен быть дальше первого ATR spacing")
            if lspacing == "POINTS" and float(self.s["luiza_step_points"]) <= 0:
                raise ValueError("Luiza step points должен быть > 0")
            if lspacing == "FIBONACCI":
                lfibs = parse_fib_ratios(self.s.get("luiza_fib_ratios"))
                if not lfibs or int(self.s["luiza_max_levels"]) > len(lfibs) + 1:
                    raise ValueError("Luiza Fibonacci: проверьте ratios и max levels")
            if int(self.s["luiza_hybrid_min_models"]) < 1 or int(self.s["luiza_hybrid_min_models"]) > 3:
                raise ValueError("Luiza hybrid min models должен быть 1–3")

            self.s["watchlist"] = parse_symbols(self.watch.get(), self.s["watchlist"])
            self.s["notification_symbols"] = parse_symbols(self.notify_symbols.get(), self.s["watchlist"])
            self.s["autotrade_symbols"] = parse_symbols(self.trade_symbols.get(), [])
            self.s["mode"] = self.mode.get()
            self.s["active_strategy"] = self._active_strategy()
            self.s["demo_url"] = self.demo_url_var.get().strip()
            self.s["real_url"] = self.real_url_var.get().strip()
            self.s["macro_period"] = PERIODS[self.macro_tf.get()]
            self.s["context_period"] = PERIODS[self.context_tf.get()]
            self.s["execution_period"] = PERIODS[self.execution_tf.get()]
            self.s["analysis_timeframes"] = self._selected_algorithm_tfs()
            self.s["mtf_mode"] = self.mtf_mode_var.get() if hasattr(self, "mtf_mode_var") else self.s.get("mtf_mode", "TREND_FILTER")
            save_settings(self.s)
            # Active .tialgo profiles remain authoritative over their strategy parameters.
            self.s = self.algorithms.apply_active(self.s)
            self._sync_setting_widgets_from_state()
            self.symbol_box["values"] = self.s["watchlist"]
            self.disarm_autotrade(silent=True)
            self._mode_changed()
            labels = ", ".join(strategy_label(x) for x in self._enabled_strategies())
            messagebox.showinfo("Настройки", f"Сохранено. AUTO-стратегии: {labels}. Пароль/User ID не сохраняются. Автоторговля разоружена и требует нового подтверждения.")
        except Exception as e:
            messagebox.showerror("Настройки", str(e))

    # ---------- sample ----------
    def load_sample(self):
        strategy = self._active_strategy() if hasattr(self, "strategy") else str(self.s.get("active_strategy", "SMART_MONEY"))
        tf = self.execution_tf.get() if hasattr(self, "execution_tf") else "M15"
        if strategy == "OLD_MONEY":
            c = old_money_sample_candles()
            consensus = "BULLISH"; regime = "TREND"; align = 90
            analysis = MTFAnalysis(
                biases={"D1": consensus, "H4": consensus, tf: consensus},
                consensus=consensus, alignment=align, regime=regime, volatility_ratio=1.10,
                execution_tf=tf, context_text=f"D1:{consensus} • H4:{consensus} • {tf}:{consensus}",
            )
            sigs = detect_old_money_signals(c, consensus, self.s)
            s = sigs[-1] if sigs else sample_signal(c)
        elif strategy == "GRID_MARTINGALE":
            c = grid_sample_candles()
            consensus = "RANGE"; regime = "RANGE"; align = 0
            analysis = MTFAnalysis(
                biases={"D1": consensus, "H4": consensus, tf: consensus},
                consensus=consensus, alignment=align, regime=regime, volatility_ratio=0.92,
                execution_tf=tf, context_text=f"D1:{consensus} • H4:{consensus} • {tf}:{consensus}",
            )
            sigs = detect_grid_seed_signals(c, consensus, self.s)
            s = sigs[-1] if sigs else sample_signal(c)
        elif strategy == "HERMAN_RECOVERY":
            c = grid_sample_candles()
            consensus = "RANGE"; regime = "RANGE"; align = 0
            analysis = MTFAnalysis(
                biases={"D1": "RANGE", "H4": "RANGE", tf: "RANGE"},
                consensus=consensus, alignment=align, regime=regime, volatility_ratio=0.88,
                execution_tf=tf, context_text=f"D1:RANGE • H4:RANGE • {tf}:RANGE",
            )
            eff, decision = self._effective_strategy_settings("EURUSD", analysis, strategy)
            sigs = detect_herman_recovery_signals(c, analysis, eff)
            s = sigs[-1] if sigs else sample_signal(c)
            s.reason = (s.reason or "Учебный recovery seed") + (f" • {decision.reason}" if decision else "")
        elif strategy == "LUIZA":
            c = grid_sample_candles()
            consensus = "RANGE"; regime = "RANGE"; align = 0
            analysis = MTFAnalysis(
                biases={"D1": "RANGE", "H4": "RANGE", tf: "RANGE"},
                consensus=consensus, alignment=align, regime=regime, volatility_ratio=0.88,
                execution_tf=tf, context_text=f"D1:RANGE • H4:RANGE • {tf}:RANGE",
            )
            sigs = detect_luiza_signals(c, analysis, self.s)
            s = sigs[-1] if sigs else sample_signal(c)
            s.reason = (s.reason or "Учебный Luiza seed") + " • independent Luiza strategy"
        else:
            c = sample_candles()
            consensus = "BULLISH"; regime = "TREND"; align = 88
            analysis = MTFAnalysis(
                biases={"D1": consensus, "H4": consensus, tf: consensus},
                consensus=consensus, alignment=align, regime=regime, volatility_ratio=1.10,
                execution_tf=tf, context_text=f"D1:{consensus} • H4:{consensus} • {tf}:{consensus}",
            )
            s = sample_signal(c)

        basket = strategy in RECOVERY_STRATEGIES
        if not basket:
            s.historical_hit_rate = 68.0
            s.historical_sample = 25
            s.probability_scope = "учебная демонстрация"
        else:
            s.historical_hit_rate = None; s.historical_sample = 0; s.probability_scope = "dedicated basket backtest required"
        s.timeframe = tf
        s.regime = regime
        s.mtf_alignment = align
        s.context_text = analysis.context_text
        signals = [s]
        self.status_lbl.config(text="  УЧЕБНЫЙ ПРИМЕР  ", bg=GOLD)
        self.chart.set_data(c, signals, f"SAMPLE • {strategy_label(strategy)}", consensus, reference_levels(c), int(self.s["chart_bars"]),
                            execution_tf=tf, context_text=s.context_text, regime=regime)
        self._fill_log(signals, c)
        self._signal_card(signals, analysis)
        suffix = ""
        if strategy == "HERMAN_RECOVERY" and self.last_genome_decision:
            suffix = f" • Genome {self.last_genome_decision.resolved_style}"
        self.mtf_summary_lbl.config(text=f"{strategy_label(strategy)} sample • {s.context_text} • Align {align}%{suffix}")

    # ---------- close ----------
    def _on_close(self):
        self._closing = True
        self.disarm_autotrade(silent=True)
        for job in (self._poll_job, self._resize_job, self._monitor_job, self._chart_job, self._heartbeat_job, self._reconnect_job):
            if job:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
        self._poll_job = self._resize_job = self._monitor_job = self._chart_job = self._heartbeat_job = self._reconnect_job = None
        if self.client:
            try:
                self.client.close()
            except Exception:
                pass
        if self.__dict__.get("multi_accounts") is not None:
            try:
                self.multi_accounts.disconnect_all()
            except Exception:
                pass
        self.destroy()


if __name__ == "__main__":
    # The supported client launcher is main.py / Mark2PRO.exe. Keep the legacy
    # Tk entry point licensed as well so it cannot be used as an ungated shortcut.
    from licensing import LicenseError, machine_hwid, validate_installed_license

    try:
        validate_installed_license()
    except LicenseError as exc:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "MARK 2 PRO — Активация",
            f"{exc}\n\nHWID: {machine_hwid()}\n\nДля активации запустите main.py / Mark2PRO.exe.",
        )
        root.destroy()
        raise SystemExit(3)
    App().mainloop()
