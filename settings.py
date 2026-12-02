from __future__ import annotations

import json
import os
from pathlib import Path

from forensic_filters import normalize_date_value

APP_DIR = Path(os.getenv("APPDATA", Path.home())) / "TechnoInvestSMC"
SETTINGS_FILE = APP_DIR / "settings_v9.json"
OLD_SETTINGS_FILES = [APP_DIR / "settings_v8.json", APP_DIR / "settings_v7.json", APP_DIR / "settings_v6.json", APP_DIR / "settings_v5.json", APP_DIR / "settings_v4.json", APP_DIR / "settings_v3.json", APP_DIR / "settings_v2.json"]

GRID_PROFILES = {
    "CONSERVATIVE": {
        "grid_min_quality": 80,
        "grid_base_lot": 0.01,
        "grid_multiplier": 1.20,
        "grid_max_levels": 3,
        "grid_spacing_atr": 1.20,
        "grid_target_atr": 0.45,
        "grid_hard_stop_atr": 5.0,
        "grid_max_lot": 0.08,
        "grid_max_basket_loss_pct": 1.50,
        "grid_max_margin_use_pct": 10.0,
        "grid_max_spread_pct": 0.12,
        "grid_fib_ratios": "0.382,0.618,0.786",
        "grid_allow_countertrend": False,
    },
    "MODERATE": {
        "grid_min_quality": 72,
        "grid_base_lot": 0.01,
        "grid_multiplier": 1.40,
        "grid_max_levels": 4,
        "grid_spacing_atr": 0.90,
        "grid_target_atr": 0.55,
        "grid_hard_stop_atr": 6.0,
        "grid_max_lot": 0.16,
        "grid_max_basket_loss_pct": 2.50,
        "grid_max_margin_use_pct": 16.0,
        "grid_max_spread_pct": 0.18,
        "grid_fib_ratios": "0.236,0.382,0.618,0.786",
        "grid_allow_countertrend": False,
    },
    "AGGRESSIVE": {
        "grid_min_quality": 65,
        "grid_base_lot": 0.01,
        "grid_multiplier": 1.70,
        "grid_max_levels": 5,
        "grid_spacing_atr": 0.65,
        "grid_target_atr": 0.70,
        "grid_hard_stop_atr": 7.0,
        "grid_max_lot": 0.32,
        "grid_max_basket_loss_pct": 4.00,
        "grid_max_margin_use_pct": 25.0,
        "grid_max_spread_pct": 0.25,
        "grid_fib_ratios": "0.146,0.236,0.382,0.500,0.618",
        "grid_allow_countertrend": True,
    },
}

DEFAULT = {
    "settings_schema_version": 15,
    # Presentation-only preferences.  They never arm AUTO or change broker state.
    "ui_theme": "BLACK",  # WHITE | GREEN | YELLOW | BLACK
    "sidebar_expanded": True,
    # Connection
    "demo_url": "wss://ws.xapi.pro/demo",
    "real_url": "wss://ws.xapi.pro/real",
    "mode": "demo",
    # Always-on xAPI supervisor. Temporary market/gateway/network outages pause
    # new broker risk but never require operator reconnect while the app remains open.
    "xapi_always_on": True,
    "xapi_heartbeat_sec": 120,
    "xapi_reconnect_max_sec": 300,

    # Multi-account alpha. MAIN remains the legacy primary account; A2..A4 are
    # secondary independent xAPI sessions. Credentials are never persisted.
    "multi_account_enabled": True,
    "multi_account_profiles": [
        {"slot": 1, "label": "ACCOUNT 2", "mode": "demo", "url": "wss://ws.xapi.pro/demo",
         "enabled_strategies": ["SMART_MONEY", "OLD_MONEY"], "symbols": ["EURUSD", "GOLD", "US500"],
         "risk_multiplier": 1.0, "execution_ceiling": "DEMO", "enabled": False},
        {"slot": 2, "label": "ACCOUNT 3", "mode": "demo", "url": "wss://ws.xapi.pro/demo",
         "enabled_strategies": ["SMART_MONEY", "OLD_MONEY"], "symbols": ["EURUSD", "GOLD", "US500"],
         "risk_multiplier": 1.0, "execution_ceiling": "DEMO", "enabled": False},
        {"slot": 3, "label": "ACCOUNT 4", "mode": "demo", "url": "wss://ws.xapi.pro/demo",
         "enabled_strategies": ["SMART_MONEY", "OLD_MONEY"], "symbols": ["EURUSD", "GOLD", "US500"],
         "risk_multiplier": 1.0, "execution_ceiling": "DEMO", "enabled": False},
    ],

    # Strategy / portfolio selection.
    # active_strategy is the strategy currently shown on the chart.
    # enabled_strategies are the engines allowed to monitor / auto-trade on one account.
    "active_strategy": "SMART_MONEY",
    "multi_strategy_enabled": True,
    "enabled_strategies": ["SMART_MONEY", "OLD_MONEY", "GRID_MARTINGALE", "HERMAN_RECOVERY", "LUIZA"],
    "strategy_risk_weights": {"SMART_MONEY": 1.0, "OLD_MONEY": 1.0, "GRID_MARTINGALE": 1.0, "HERMAN_RECOVERY": 1.0, "LUIZA": 1.0},

    # Instruments and multi-timeframe analysis
    "watchlist": ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "NZDUSD", "USDCHF", "USDCAD", "GOLD", "US500", "US100", "DE40", "OIL"],
    "notification_symbols": ["EURUSD", "GOLD", "US500"],
    "autotrade_symbols": ["EURUSD", "GOLD", "US500"],
    "macro_period": 1440,
    "context_period": 240,
    "execution_period": 15,
    "history_days_macro": 420,
    "history_days_context": 180,
    "history_days_execution": 30,
    "mtf_enabled": True,
    # Mark 2 v9 multi-timeframe engine. The algorithm scans every selected TF
    # without requiring the user to switch the chart manually.
    "analysis_timeframes": ["M5", "M15", "M30", "H1", "H4", "D1"],
    # Every strategy owns its own timeframe set.  analysis_timeframes remains the
    # backwards-compatible union used by older profiles and UI widgets.
    "strategy_timeframes": {
        "SMART_MONEY": ["M5", "M15", "M30", "H1", "H4", "D1"],
        "OLD_MONEY": ["M5", "M15", "M30", "H1", "H4", "D1"],
        "GRID_MARTINGALE": ["M5", "M15", "M30", "H1", "H4", "D1"],
        "HERMAN_RECOVERY": ["M5", "M15", "M30", "H1", "H4", "D1"],
        "LUIZA": ["M5", "M15", "M30", "H1", "H4", "D1"],
    },
    # Strategy Deployment Matrix. The mode is a permission ceiling:
    # OFF < SHADOW < DEMO < REAL. REAL execution still requires a REAL socket,
    # AUTO ARM and all existing broker/risk guards.
    "deployment_matrix_enabled": True,
    "deployment_default_mode": "SHADOW",
    "deployment_matrix": {},
    "mtf_mode": "TREND_FILTER",  # INDEPENDENT | CONFIRMATION | TREND_FILTER
    "mtf_min_confirmations": 2,
    "mtf_confirmation_min_alignment": 60,
    "mtf_tf_weights": {"M5": 5.0, "M15": 10.0, "M30": 15.0, "H1": 20.0, "H4": 25.0, "D1": 25.0},
    "recovery_multi_tf_policy": "BEST_SIGNAL",
    "mtf_share_directional_risk": True,
    "simple_profile": "Умеренный",
    "simple_horizon": "Все таймфреймы",
    "simple_risk_level": "Средний",
    # Operator volume floor.  Dynamic sizing is never rounded up to this value:
    # a smaller calculated volume is blocked so the risk budget cannot be exceeded.
    "simple_min_lot": 0.01,
    "adaptive_regime": True,

    # Strategy Genome / Market Regime Engine
    "strategy_genome_enabled": True,
    "genome_base_strategy": "HERMAN_RECOVERY",
    "genome_luiza_style": "AUTO",  # AUTO | AGGRESSIVE | NEUTRAL | SLOW
    "genome_require_validated": False,
    "genome_preserve_user_timeframes": True,

    # Smart Money engine
    "swing_left": 3,
    "swing_right": 3,
    "atr_period": 14,
    "displacement_atr": 1.15,
    "stop_buffer_atr": 0.15,
    "max_retrace_bars": 20,
    "min_rr": 1.6,
    "min_quality_score": 60,
    "probability_min_sample": 6,
    "backtest_horizon_bars": 80,
    "max_signal_age_bars": 32,

    # Old Money = project-defined trend/pullback strategy.
    "old_fast_ema": 50,
    "old_slow_ema": 200,
    "old_pullback_ema": 20,
    "old_rsi_period": 14,
    "old_rsi_long_trigger": 45.0,
    "old_rsi_short_trigger": 55.0,
    "old_pullback_atr": 0.60,
    "old_stop_atr": 1.20,
    "old_min_rr": 2.0,
    "old_min_quality": 70,
    "old_slope_bars": 8,
    "old_swing_lookback": 10,
    "old_allow_short": True,

    # Bounded Grid Martingale.
    "grid_profile": "MODERATE",  # CONSERVATIVE | MODERATE | AGGRESSIVE | CUSTOM
    "grid_spacing_mode": "ATR",  # ATR | FIBONACCI
    "grid_fib_lookback": 96,
    "grid_fib_ratios": "0.236,0.382,0.618,0.786",
    "grid_boll_period": 20,
    "grid_boll_std": 2.0,
    "grid_rsi_period": 14,
    "grid_rsi_long": 30.0,
    "grid_rsi_short": 70.0,
    "grid_allow_countertrend": False,
    "grid_min_quality": 72,
    "grid_base_lot": 0.01,
    "grid_multiplier": 1.40,
    "grid_multiplier_hard_cap": 2.00,
    "grid_max_levels": 4,
    "grid_max_total_positions": 10,
    "grid_spacing_atr": 0.90,
    "grid_target_atr": 0.55,
    "grid_hard_stop_atr": 6.0,
    "grid_max_lot": 0.16,
    "grid_max_basket_loss_pct": 2.50,
    "grid_max_margin_use_pct": 16.0,
    "grid_max_spread_pct": 0.18,
    "grid_pause_news": True,

    # Herman Adaptive Recovery Engine (HARE). Legacy Luiza .tialgo profiles use this engine.
    "hare_profile": "Luiza Neutral",
    "hare_entry_model": "AUTO",  # AUTO | BOLLINGER | FRACTAL | SMART_MONEY | HYBRID
    "hare_spacing_mode": "FIBONACCI",  # ATR | FIBONACCI
    "hare_volume_mode": "PROGRESSIVE",  # LINEAR | PROGRESSIVE
    "hare_allow_long": True,
    "hare_allow_short": True,
    "hare_allow_countertrend": False,
    "hare_min_quality": 78,
    "hare_boll_period": 24,
    "hare_boll_std": 2.15,
    "hare_rsi_period": 14,
    "hare_rsi_long": 31.0,
    "hare_rsi_short": 69.0,
    "hare_fractal_left": 3,
    "hare_fractal_right": 3,
    "hare_fractal_rsi_long": 43.0,
    "hare_fractal_rsi_short": 57.0,
    "hare_smc_displacement_atr": 1.20,
    "hare_smc_min_rr": 1.40,
    "hare_smc_max_retrace_bars": 18,
    "hare_hybrid_window_bars": 4,
    "hare_hybrid_min_models": 2,
    "hare_base_lot": 0.01,
    "hare_multiplier": 1.30,
    "hare_multiplier_hard_cap": 1.70,
    "hare_max_levels": 4,
    "hare_max_total_positions": 12,
    "hare_spacing_atr": 1.00,
    "hare_fib_lookback": 96,
    "hare_fib_ratios": "0.236,0.382,0.618,0.786",
    "hare_rollback_enabled": True,
    "hare_rollback_atr": 0.15,
    "hare_rollback_candle": True,
    "hare_target_atr": 0.55,
    "hare_target_decay_per_level": 0.08,
    "hare_min_target_atr": 0.20,
    "hare_hard_stop_atr": 5.50,
    "hare_max_lot": 0.20,
    "hare_max_basket_loss_pct": 2.00,
    "hare_max_margin_use_pct": 15.0,
    "hare_max_spread_pct": 0.18,
    "hare_pause_news": True,
    "hare_risk_from_deposit": True,

    # Luiza is an independent strategy.  It reuses the battle-tested bounded
    # recovery mechanics, but has its own signals, broker ownership prefix,
    # settings and deposit-volume rule.  Default requested by Herman Batts:
    # every complete 100 account-currency units -> 0.01 lot at L0.
    "luiza_profile": "NEUTRAL",  # SLOW | NEUTRAL | AGGRESSIVE | CUSTOM
    "luiza_entry_model": "AUTO",  # AUTO | BOLLINGER | FRACTAL | SMART_MONEY | HYBRID
    "luiza_spacing_mode": "ATR",  # ATR | FIBONACCI | POINTS
    "luiza_volume_mode": "PROGRESSIVE",  # LINEAR | PROGRESSIVE
    "luiza_capital_source": "EQUITY",  # EQUITY | BALANCE | FIXED
    "luiza_deposit_unit": 100.0,
    "luiza_lot_per_unit": 0.01,
    "luiza_fixed_capital": 1000.0,
    "luiza_round_full_units": True,
    "luiza_allow_long": True,
    "luiza_allow_short": True,
    "luiza_allow_countertrend": False,
    "luiza_min_quality": 78,
    "luiza_boll_period": 30,
    "luiza_boll_std": 2.10,
    "luiza_rsi_period": 14,
    "luiza_rsi_long": 32.0,
    "luiza_rsi_short": 68.0,
    "luiza_fractal_left": 3,
    "luiza_fractal_right": 3,
    "luiza_fractal_rsi_long": 43.0,
    "luiza_fractal_rsi_short": 57.0,
    "luiza_smc_displacement_atr": 1.20,
    "luiza_smc_min_rr": 1.40,
    "luiza_smc_max_retrace_bars": 18,
    "luiza_hybrid_window_bars": 4,
    "luiza_hybrid_min_models": 2,
    "luiza_multiplier": 1.30,
    "luiza_multiplier_hard_cap": 1.70,
    "luiza_max_levels": 4,
    "luiza_max_total_positions": 12,
    "luiza_spacing_atr": 1.00,
    "luiza_step_points": 100.0,
    "luiza_fib_lookback": 96,
    "luiza_fib_ratios": "0.236,0.382,0.618,0.786",
    "luiza_rollback_enabled": True,
    "luiza_rollback_atr": 0.15,
    "luiza_rollback_candle": True,
    "luiza_target_atr": 0.55,
    "luiza_target_decay_per_level": 0.08,
    "luiza_min_target_atr": 0.20,
    "luiza_hard_stop_atr": 5.50,
    "luiza_max_lot": 0.50,
    "luiza_max_basket_loss_pct": 2.25,
    "luiza_max_margin_use_pct": 15.0,
    "luiza_max_spread_pct": 0.18,
    "luiza_pause_news": True,

    # Portfolio Intelligence Engine (PIE).  PIE can only reduce or block new risk;
    # it never increases the user's portfolio/strategy hard limits.
    "portfolio_intelligence_enabled": True,
    "portfolio_max_cluster_baskets": 3,
    "portfolio_max_symbol_strategies": 2,
    "portfolio_drawdown_brake_pct": 5.0,
    "portfolio_drawdown_stop_pct": 10.0,
    "portfolio_margin_brake_pct": 35.0,
    "portfolio_margin_stop_pct": 55.0,
    "portfolio_high_vol_ratio": 1.45,
    "portfolio_block_recovery_start_high_vol": True,
    "portfolio_min_risk_multiplier": 0.25,

    # Account-wide Global Risk Kernel. It never sends broker commands and can
    # only preserve, reduce or block new risk.
    "global_risk_kernel_enabled": True,
    "global_risk_manual_freeze": False,
    "global_risk_daily_loss_pct": 3.0,
    "global_risk_weekly_loss_pct": 6.0,
    "global_risk_session_loss_pct": 2.0,
    "global_risk_drawdown_stop_pct": 10.0,
    "global_risk_max_open_risk_pct": 5.0,
    "global_risk_max_total_volume": 3.0,
    "global_risk_max_currency_exposure_lots": 1.5,
    "global_risk_margin_brake_pct": 35.0,
    "global_risk_margin_stop_pct": 55.0,
    "global_risk_block_missing_stop": True,
    "global_risk_freeze_on_critical_anomaly": True,
    # Per-strategy cooldown: one logical directional episode or one complete
    # recovery basket counts as a single outcome. Account-wide streak is OFF by default.
    "global_risk_consecutive_loss_limit": 3,
    "global_risk_loss_cooldown_min": 60.0,
    "global_risk_account_consecutive_loss_limit": 0,
    "global_risk_account_loss_cooldown_min": 120.0,
    "global_risk_min_multiplier": 0.25,
    "global_risk_history_days": 14,
    "global_risk_cache_sec": 10.0,

    # Detailed analytics / reporting.
    "analytics_enabled": True,
    "analytics_broker_sync_days": 90,
    "analytics_robot_trades_only": True,
    "analytics_log_portfolio_decisions": True,

    # Shadow Mode and forensic execution audit. Shadow Mode never sends broker
    # commands; it observes the same live Bid/Ask stream and stores counterfactual
    # outcomes for both PIE ALLOW and PIE BLOCK decisions.
    "shadow_mode_enabled": True,
    "shadow_include_blocked": True,
    "shadow_quote_log_max_points": 2500,
    "audit_reconcile_history_days": 90,
    # Empty dates are resolved to the rolling history window on first launch.
    # Stored values use ISO YYYY-MM-DD and are displayed as DD.MM.YYYY.
    "audit_history_date_from": "",
    "audit_history_date_to": "",
    "audit_terminal_trades_only": True,
    "audit_order_grace_sec": 20.0,
    "audit_auto_reconcile_sec": 300,
    "audit_snapshot_algorithms": True,

    # Deposit-based risk model.
    # reference_deposit can be actual account equity or a user-defined strategy capital base.
    "auto_risk_from_deposit": True,
    "reference_deposit": 10000.0,
    "portfolio_risk_pct": 1.00,
    "portfolio_risk_hard_cap_pct": 5.00,
    "risk_allocation_mode": "equal",  # equal | weights
    "grid_risk_from_deposit": True,

    # News / refresh / UI
    "news_block_minutes": 20,
    "auto_refresh_sec": 60,
    "monitor_interval_sec": 60,
    "chart_bars": 150,
    "ui_scale": "auto",

    # Notifications
    "notifications_enabled": True,
    "notification_min_quality": 75,
    "notification_sound": True,
    "notify_watch_signals": True,
    "notify_trade_execution": True,
    "notify_grid_actions": True,

    # Automatic trading. Always starts unarmed at runtime.
    "autotrade_enabled": False,
    "autotrade_min_quality": 85,
    "autotrade_min_rr": 2.0,
    "autotrade_require_history": True,
    "autotrade_min_history_rate": 55.0,
    "autotrade_min_history_sample": 10,
    "position_sizing": "risk_pct",   # risk_pct | fixed_lot | deposit_auto
    "risk_per_trade_pct": 0.50,
    "max_risk_per_trade_pct": 2.0,
    "fixed_lot": 0.01,
    "max_open_trades": 6,
    "max_open_per_symbol": 2,
    "max_open_per_symbol_per_strategy": 3,
    "max_open_per_symbol_per_strategy_tf": 1,
    "max_daily_trades": 10,
    "max_margin_use_pct": 25.0,
    "max_spread_pct": 0.20,
    "autotrade_block_news": True,
    "trade_status_timeout_sec": 8,
}

VALID_STRATEGIES = ("SMART_MONEY", "OLD_MONEY", "GRID_MARTINGALE", "HERMAN_RECOVERY", "LUIZA")


def apply_grid_profile(settings: dict, profile: str) -> dict:
    profile = str(profile or "MODERATE").upper()
    if profile == "CUSTOM":
        settings["grid_profile"] = "CUSTOM"
        return settings
    values = GRID_PROFILES.get(profile, GRID_PROFILES["MODERATE"])
    settings.update(values)
    settings["grid_profile"] = profile if profile in GRID_PROFILES else "MODERATE"
    return settings


def _coerce(d):
    out = DEFAULT.copy()
    source_schema = 0
    if isinstance(d, dict):
        try:
            source_schema = int(d.get("settings_schema_version", 0) or 0)
        except Exception:
            source_schema = 0
        out.update(d)
    for k in ("watchlist", "notification_symbols", "autotrade_symbols"):
        v = out.get(k)
        if isinstance(v, str):
            out[k] = [x.strip().upper() for x in v.split(",") if x.strip()]
        elif not isinstance(v, list):
            out[k] = list(DEFAULT[k])
    if source_schema < 10:
        # One-time v10.1 migration requested for existing v9/v10.0 installations.
        for symbol in ("AUDUSD", "NZDUSD", "USDCHF", "USDCAD"):
            if symbol not in out["watchlist"]:
                out["watchlist"].append(symbol)
    out["settings_schema_version"] = 15
    out["audit_history_date_from"] = normalize_date_value(out.get("audit_history_date_from"))
    out["audit_history_date_to"] = normalize_date_value(out.get("audit_history_date_to"))
    if out["audit_history_date_from"] and out["audit_history_date_to"]:
        if out["audit_history_date_from"] > out["audit_history_date_to"]:
            out["audit_history_date_from"], out["audit_history_date_to"] = (
                out["audit_history_date_to"], out["audit_history_date_from"]
            )
    out["audit_terminal_trades_only"] = bool(out.get("audit_terminal_trades_only", True))

    theme = str(out.get("ui_theme", "BLACK")).upper()
    out["ui_theme"] = theme if theme in ("WHITE", "GREEN", "YELLOW", "BLACK") else "BLACK"
    out["sidebar_expanded"] = bool(out.get("sidebar_expanded", True))
    out["xapi_always_on"] = bool(out.get("xapi_always_on", True))
    try:
        out["xapi_heartbeat_sec"] = max(30, min(600, int(out.get("xapi_heartbeat_sec", 120) or 120)))
    except Exception:
        out["xapi_heartbeat_sec"] = 120
    try:
        out["xapi_reconnect_max_sec"] = max(30, min(900, int(out.get("xapi_reconnect_max_sec", 300) or 300)))
    except Exception:
        out["xapi_reconnect_max_sec"] = 300
    try:
        out["simple_min_lot"] = max(0.001, float(out.get("simple_min_lot", 0.01)))
    except Exception:
        out["simple_min_lot"] = 0.01

    strategy = str(out.get("active_strategy", "SMART_MONEY")).upper()
    if strategy not in VALID_STRATEGIES:
        strategy = "SMART_MONEY"
    out["active_strategy"] = strategy

    enabled = out.get("enabled_strategies", [strategy])
    if isinstance(enabled, str):
        enabled = [x.strip().upper() for x in enabled.split(",") if x.strip()]
    enabled = [str(x).upper() for x in enabled if str(x).upper() in VALID_STRATEGIES]
    out["enabled_strategies"] = enabled or [strategy]

    weights = out.get("strategy_risk_weights")
    if not isinstance(weights, dict):
        weights = DEFAULT["strategy_risk_weights"].copy()
    clean_weights = {}
    for s in VALID_STRATEGIES:
        try:
            clean_weights[s] = max(0.0, float(weights.get(s, 1.0)))
        except Exception:
            clean_weights[s] = 1.0
    out["strategy_risk_weights"] = clean_weights

    profile = str(out.get("grid_profile", "MODERATE")).upper()
    if profile not in (*GRID_PROFILES.keys(), "CUSTOM"):
        profile = "MODERATE"
    out["grid_profile"] = profile
    mode = str(out.get("grid_spacing_mode", "ATR")).upper()
    out["grid_spacing_mode"] = mode if mode in ("ATR", "FIBONACCI") else "ATR"
    hmode = str(out.get("hare_spacing_mode", "FIBONACCI")).upper()
    out["hare_spacing_mode"] = hmode if hmode in ("ATR", "FIBONACCI") else "FIBONACCI"
    emodel = str(out.get("hare_entry_model", "AUTO")).upper()
    out["hare_entry_model"] = emodel if emodel in ("AUTO", "BOLLINGER", "FRACTAL", "SMART_MONEY", "HYBRID") else "AUTO"
    vmode = str(out.get("hare_volume_mode", "PROGRESSIVE")).upper()
    out["hare_volume_mode"] = vmode if vmode in ("LINEAR", "PROGRESSIVE") else "PROGRESSIVE"
    lspacing = str(out.get("luiza_spacing_mode", "ATR")).upper()
    out["luiza_spacing_mode"] = lspacing if lspacing in ("ATR", "FIBONACCI", "POINTS") else "ATR"
    lentry = str(out.get("luiza_entry_model", "AUTO")).upper()
    out["luiza_entry_model"] = lentry if lentry in ("AUTO", "BOLLINGER", "FRACTAL", "SMART_MONEY", "HYBRID") else "AUTO"
    lvolume = str(out.get("luiza_volume_mode", "PROGRESSIVE")).upper()
    out["luiza_volume_mode"] = lvolume if lvolume in ("LINEAR", "PROGRESSIVE") else "PROGRESSIVE"
    lcapital = str(out.get("luiza_capital_source", "EQUITY")).upper()
    out["luiza_capital_source"] = lcapital if lcapital in ("EQUITY", "BALANCE", "FIXED") else "EQUITY"
    lprofile = str(out.get("luiza_profile", "NEUTRAL")).upper().replace("AGRESSIVE", "AGGRESSIVE")
    out["luiza_profile"] = lprofile if lprofile in ("SLOW", "NEUTRAL", "AGGRESSIVE", "CUSTOM") else "NEUTRAL"
    style = str(out.get("genome_luiza_style", "AUTO")).upper().replace("AGRESSIVE", "AGGRESSIVE")
    out["genome_luiza_style"] = style if style in ("AUTO", "AGGRESSIVE", "NEUTRAL", "SLOW") else "AUTO"
    try:
        from mtf_engine import DEFAULT_MTF_WEIGHTS, VALID_MTF_MODES, sanitize_timeframes
        out["analysis_timeframes"] = sanitize_timeframes(out.get("analysis_timeframes"))
        raw_strategy_tfs = out.get("strategy_timeframes")
        if not isinstance(raw_strategy_tfs, dict):
            raw_strategy_tfs = {}
        out["strategy_timeframes"] = {
            strategy_name: sanitize_timeframes(raw_strategy_tfs.get(strategy_name, out["analysis_timeframes"]))
            for strategy_name in VALID_STRATEGIES
        }
        mm = str(out.get("mtf_mode", "TREND_FILTER")).upper()
        out["mtf_mode"] = mm if mm in VALID_MTF_MODES else "TREND_FILTER"
        raw_w = out.get("mtf_tf_weights") if isinstance(out.get("mtf_tf_weights"), dict) else {}
        out["mtf_tf_weights"] = {tf: max(0.0, float(raw_w.get(tf, DEFAULT_MTF_WEIGHTS[tf]))) for tf in DEFAULT_MTF_WEIGHTS}
    except Exception:
        pass
    try:
        from deployment_policy import sanitize_matrix, sanitize_mode
        out["deployment_matrix"] = sanitize_matrix(out.get("deployment_matrix"))
        out["deployment_default_mode"] = sanitize_mode(out.get("deployment_default_mode", "SHADOW"))
    except Exception:
        out["deployment_matrix"] = {}
        out["deployment_default_mode"] = "SHADOW"
    try:
        from multi_account import MAX_SECONDARY_ACCOUNTS, sanitize_profile
        raw_profiles = out.get("multi_account_profiles")
        if not isinstance(raw_profiles, list):
            raw_profiles = []
        by_slot = {}
        for row in raw_profiles:
            if isinstance(row, dict):
                try:
                    slot = int(row.get("slot", 0))
                except Exception:
                    slot = 0
                if 1 <= slot <= MAX_SECONDARY_ACCOUNTS:
                    by_slot[slot] = row
        defaults = DEFAULT.get("multi_account_profiles", [])
        out["multi_account_profiles"] = [
            sanitize_profile(by_slot.get(slot) or (defaults[slot - 1] if slot - 1 < len(defaults) else {}), slot)
            for slot in range(1, MAX_SECONDARY_ACCOUNTS + 1)
        ]
        out["multi_account_enabled"] = bool(out.get("multi_account_enabled", True))
    except Exception:
        out["multi_account_profiles"] = list(DEFAULT.get("multi_account_profiles", []))
        out["multi_account_enabled"] = True
    return out


def load_settings():
    for path in [SETTINGS_FILE, *OLD_SETTINGS_FILES]:
        try:
            if path.exists():
                return _coerce(json.loads(path.read_text(encoding="utf-8")))
        except Exception:
            pass
    return DEFAULT.copy()


def save_settings(d):
    APP_DIR.mkdir(parents=True, exist_ok=True)
    clean = _coerce(d)
    SETTINGS_FILE.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
