from __future__ import annotations

"""Independent Luiza strategy for MARK 2 PRO.

Luiza intentionally shares the already-tested bounded recovery mechanics with
HARE, while keeping a separate signal identity, settings namespace, broker
comment prefix and journal strategy.  The open Speedrun ``.set`` concepts used
here are configuration ideas only: selectable entry filters, linear/bounded
progressive volume, configurable spacing and rollback confirmation.
"""

import math
from typing import Any, Dict, List

from herman_recovery import HermanAdaptiveRecoveryController, detect_herman_recovery_signals
from models import Candle, MTFAnalysis, Signal
from trading import TradingGuardError, enforce_operator_min_volume, normalize_volume


PREFIX = "TI-LUIZA10"


def luiza_as_hare_settings(settings: Dict[str, Any]) -> Dict[str, Any]:
    """Map the independent ``luiza_*`` namespace to the bounded HARE engine."""
    out = dict(settings)
    names = (
        "profile", "entry_model", "spacing_mode", "volume_mode", "allow_long",
        "allow_short", "allow_countertrend", "min_quality", "boll_period",
        "boll_std", "rsi_period", "rsi_long", "rsi_short", "fractal_left",
        "fractal_right", "fractal_rsi_long", "fractal_rsi_short",
        "smc_displacement_atr", "smc_min_rr", "smc_max_retrace_bars",
        "hybrid_window_bars", "hybrid_min_models", "multiplier",
        "multiplier_hard_cap", "max_levels", "max_total_positions",
        "spacing_atr", "step_points", "fib_lookback", "fib_ratios",
        "rollback_enabled", "rollback_atr", "rollback_candle", "target_atr",
        "target_decay_per_level", "min_target_atr", "hard_stop_atr", "max_lot",
        "max_basket_loss_pct", "max_margin_use_pct", "max_spread_pct", "pause_news",
    )
    for name in names:
        source = f"luiza_{name}"
        if source in settings:
            out[f"hare_{name}"] = settings[source]
    out["hare_base_lot"] = float(settings.get("luiza_lot_per_unit", 0.01) or 0.01)
    # Force the controller through the L0 sizing hook.  Luiza's hook implements
    # lot-per-deposit-unit instead of HARE's projected-loss sizing.
    out["hare_risk_from_deposit"] = True
    out["auto_risk_from_deposit"] = True
    return out


def detect_luiza_signals(candles: List[Candle], analysis: MTFAnalysis,
                         settings: Dict[str, Any]) -> List[Signal]:
    """Generate Luiza seeds with its independent settings and audit wording."""
    mapped = luiza_as_hare_settings(settings)
    signals = detect_herman_recovery_signals(candles, analysis, mapped)
    for signal in signals:
        signal.reason = signal.reason.replace("HARE", "Luiza")
        signal.quality_factors = tuple(
            factor.replace("HARE", "Luiza") for factor in signal.quality_factors
        ) + ("Luiza independent strategy",)
    return signals


def luiza_raw_base_lot(capital: float, settings: Dict[str, Any]) -> float:
    """Return L0 before broker normalization and portfolio reductions.

    Default: floor(equity / 100) * 0.01.  Partial units can be enabled explicitly.
    """
    unit = float(settings.get("luiza_deposit_unit", 100.0) or 0)
    lot_per_unit = float(settings.get("luiza_lot_per_unit", 0.01) or 0)
    if unit <= 0 or lot_per_unit <= 0:
        raise TradingGuardError("Luiza deposit unit and lot per unit must be > 0")
    units = max(0.0, float(capital)) / unit
    if bool(settings.get("luiza_round_full_units", True)):
        units = math.floor(units + 1e-12)
    return units * lot_per_unit


class LuizaStrategyController(HermanAdaptiveRecoveryController):
    """Separate execution owner for Luiza baskets."""

    def __init__(self, client, journal=None):
        super().__init__(
            client,
            journal,
            strategy_key="LUIZA",
            comment_prefix=PREFIX,
            display_prefix="Luiza",
        )

    def _risk_sized_base_lot(self, symbol, info, side, seed_price, hard_stop,
                             candles, settings):
        margin = self.client.get_margin_level()
        source = str(settings.get("luiza_capital_source", "EQUITY")).upper()
        if source == "FIXED":
            capital = float(settings.get("luiza_fixed_capital", 0) or 0)
        elif source == "BALANCE":
            capital = float(margin.get("balance", margin.get("equity", 0)) or 0)
        else:
            capital = float(margin.get("equity", 0) or 0)
        raw = luiza_raw_base_lot(capital, settings)
        if raw <= 0:
            raise TradingGuardError("Luiza capital is below one configured deposit unit")
        try:
            pie = max(0.0, min(1.0, float(settings.get("portfolio_intelligence_multiplier", 1.0) or 0.0)))
        except Exception:
            pie = 1.0
        raw *= pie
        raw = min(raw, float(settings.get("luiza_max_lot", settings.get("hare_max_lot", raw)) or raw))
        lot_min = float(info.get("lotMin", 0.01) or 0.01)
        if raw + 1e-12 < lot_min:
            raise TradingGuardError(
                f"Luiza calculated lot {raw:.4f} is below broker minimum {lot_min:.4f}"
            )
        volume = normalize_volume(
            raw,
            lot_min,
            float(info.get("lotMax", raw) or raw),
            float(info.get("lotStep", lot_min) or lot_min),
        )
        return enforce_operator_min_volume(volume, settings)

    def process(self, symbol, candles, seed, settings, mode, *, real_armed, news_blocked):
        mapped = luiza_as_hare_settings(settings)
        # Keep the independent namespace available to sizing/audit methods.
        mapped.update({k: v for k, v in settings.items() if str(k).startswith("luiza_")})
        return super().process(
            symbol,
            candles,
            seed,
            mapped,
            mode,
            real_armed=real_armed,
            news_blocked=news_blocked,
        )
