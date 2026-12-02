from __future__ import annotations

from typing import Dict, Mapping

HORIZONS = {
    "Краткосрочный": ["M5", "M15", "M30"],
    "Универсальный": ["M15", "M30", "H1", "H4"],
    "Среднесрочный": ["H1", "H4", "D1"],
    "Все таймфреймы": ["M5", "M15", "M30", "H1", "H4", "D1"],
}

PROFILES: Dict[str, Dict[str, object]] = {
    "Консервативный": {
        "portfolio_risk_pct": 0.50,
        "portfolio_risk_hard_cap_pct": 2.50,
        "risk_per_trade_pct": 0.25,
        "max_risk_per_trade_pct": 0.75,
        "autotrade_min_quality": 88,
        "autotrade_min_rr": 2.20,
        "max_open_trades": 4,
        "max_open_per_symbol": 2,
        "max_open_per_symbol_per_strategy": 2,
        "grid_profile": "CONSERVATIVE",
        "hare_profile": "Luiza Slow",
        "genome_luiza_style": "SLOW",
        "mtf_mode": "TREND_FILTER",
        "mtf_confirmation_min_alignment": 68,
        "mtf_min_confirmations": 3,
        "portfolio_drawdown_brake_pct": 3.0,
        "portfolio_drawdown_stop_pct": 7.0,
    },
    "Умеренный": {
        "portfolio_risk_pct": 1.00,
        "portfolio_risk_hard_cap_pct": 5.00,
        "risk_per_trade_pct": 0.50,
        "max_risk_per_trade_pct": 2.00,
        "autotrade_min_quality": 82,
        "autotrade_min_rr": 1.80,
        "max_open_trades": 8,
        "max_open_per_symbol": 3,
        "max_open_per_symbol_per_strategy": 3,
        "grid_profile": "MODERATE",
        "hare_profile": "Luiza Neutral",
        "genome_luiza_style": "AUTO",
        "mtf_mode": "TREND_FILTER",
        "mtf_confirmation_min_alignment": 60,
        "mtf_min_confirmations": 2,
        "portfolio_drawdown_brake_pct": 5.0,
        "portfolio_drawdown_stop_pct": 10.0,
    },
    "Агрессивный": {
        "portfolio_risk_pct": 2.00,
        "portfolio_risk_hard_cap_pct": 7.50,
        "risk_per_trade_pct": 1.00,
        "max_risk_per_trade_pct": 3.00,
        "autotrade_min_quality": 75,
        "autotrade_min_rr": 1.50,
        "max_open_trades": 12,
        "max_open_per_symbol": 4,
        "max_open_per_symbol_per_strategy": 4,
        "grid_profile": "AGGRESSIVE",
        "hare_profile": "Luiza Agressive",
        "genome_luiza_style": "AGGRESSIVE",
        "mtf_mode": "CONFIRMATION",
        "mtf_confirmation_min_alignment": 55,
        "mtf_min_confirmations": 2,
        "portfolio_drawdown_brake_pct": 7.0,
        "portfolio_drawdown_stop_pct": 12.0,
    },
}

RISK_MULTIPLIERS = {"Низкий": 0.70, "Средний": 1.00, "Высокий": 1.30}


def apply_simple_profile(settings: Mapping[str, object], profile: str, horizon: str, risk_level: str) -> dict:
    out = dict(settings)
    profile = profile if profile in PROFILES else "Умеренный"
    horizon = horizon if horizon in HORIZONS else "Универсальный"
    risk_level = risk_level if risk_level in RISK_MULTIPLIERS else "Средний"
    out.update(PROFILES[profile])
    out["simple_profile"] = profile
    out["simple_horizon"] = horizon
    out["simple_risk_level"] = risk_level
    out["analysis_timeframes"] = list(HORIZONS[horizon])
    out["position_sizing"] = "deposit_auto"
    out["auto_risk_from_deposit"] = True
    out["grid_risk_from_deposit"] = True
    out["hare_risk_from_deposit"] = True
    m = RISK_MULTIPLIERS[risk_level]
    out["portfolio_risk_pct"] = min(float(out["portfolio_risk_hard_cap_pct"]), float(out["portfolio_risk_pct"]) * m)
    out["risk_per_trade_pct"] = min(float(out["max_risk_per_trade_pct"]), float(out["risk_per_trade_pct"]) * m)
    # Risk level never weakens signal-quality safeguards; it only changes sizing.
    return out
