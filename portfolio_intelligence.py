from __future__ import annotations

"""Portfolio Intelligence Engine (PIE) for TechnoInvest Trading Lab v8.

PIE sits *above* individual strategy engines.  It does not create signals and it
never raises the user's hard risk limits.  Its only permissions are:

1. allow a new unit of risk;
2. reduce the strategy risk budget with a multiplier in [0, 1];
3. block new risk while still allowing an existing position/basket to be managed,
   protected or closed by its strategy engine.

This asymmetric design is deliberate: Portfolio Intelligence may become more
conservative than the user's configured budget, but it cannot silently leverage it.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from models import MTFAnalysis, Signal
from risk_manager import strategy_risk_budget

RECOVERY_STRATEGIES = {"GRID_MARTINGALE", "HERMAN_RECOVERY", "LUIZA"}


def normalize_symbol(value: str) -> str:
    raw = "".join(ch for ch in str(value).upper() if ch.isalnum())
    aliases = ("EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "NZDUSD", "USDCHF", "USDCAD", "US500", "US100", "DE40", "OIL")
    for base in aliases:
        if raw.startswith(base):
            return base
    if raw.startswith("GOLD") or raw.startswith("XAUUSD"):
        return "GOLD"
    return raw


def symbol_cluster(symbol: str) -> str:
    s = normalize_symbol(symbol)
    if s in {"US500", "US100"}:
        return "US_EQUITY"
    if s in {"EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "NZDUSD", "USDCHF", "USDCAD"}:
        return "USD_FX"
    if s == "DE40":
        return "EU_EQUITY"
    if s == "GOLD":
        return "PRECIOUS_METALS"
    if s == "OIL":
        return "ENERGY"
    return s or "OTHER"


def strategy_from_comment(comment: str) -> str:
    c = str(comment or "").upper()
    if c.startswith("TI-HARE"):
        return "HERMAN_RECOVERY"
    if c.startswith("TI-LUIZA"):
        return "LUIZA"
    if c.startswith("TI-GRID"):
        return "GRID_MARTINGALE"
    if c.startswith("TI-V5 SMC") or c.startswith("TI-V6 SMC") or c.startswith("TI-V7 SMC") or c.startswith("TI-V8 SMC") or c.startswith("TI-V9 SMC"):
        return "SMART_MONEY"
    if c.startswith("TI-V5 OLD") or c.startswith("TI-V6 OLD") or c.startswith("TI-V7 OLD") or c.startswith("TI-V8 OLD") or c.startswith("TI-V9 OLD"):
        return "OLD_MONEY"
    if " HARE " in c:
        return "HERMAN_RECOVERY"
    if " LUIZA " in c:
        return "LUIZA"
    if " GRID " in c:
        return "GRID_MARTINGALE"
    return "EXTERNAL"


def side_from_trade(t: Mapping[str, Any]) -> str:
    try:
        return "LONG" if int(t.get("cmd", -1)) == 0 else "SHORT" if int(t.get("cmd", -1)) == 1 else ""
    except Exception:
        return ""


def _open_robot_baskets(open_trades: Iterable[Mapping[str, Any]]) -> set[Tuple[str, str]]:
    out: set[Tuple[str, str]] = set()
    for t in open_trades or []:
        if bool(t.get("closed", False)):
            continue
        try:
            if int(t.get("cmd", -1)) not in (0, 1):
                continue
        except Exception:
            continue
        sym = normalize_symbol(str(t.get("symbol") or ""))
        st = strategy_from_comment(str(t.get("customComment") or ""))
        # External/manual positions still matter for concentration.  Aggregate them
        # by symbol to avoid one manually-scaled position looking like many systems.
        out.add((sym, st))
    return out


@dataclass(frozen=True)
class PortfolioDecision:
    allowed: bool
    risk_multiplier: float
    score: int
    symbol: str
    strategy: str
    cluster: str
    regime: str
    volatility_ratio: float
    alignment: int
    existing_basket: bool
    open_symbol_baskets: int
    open_cluster_baskets: int
    drawdown_pct: float
    margin_use_pct: float
    base_strategy_budget: float
    adjusted_strategy_budget: float
    factors: Tuple[str, ...] = field(default_factory=tuple)
    reason: str = ""
    genome_profile: str = ""
    genome_style: str = ""
    genome_validated: Optional[bool] = None
    genome_stability_score: Optional[float] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "allowed": self.allowed,
            "risk_multiplier": self.risk_multiplier,
            "score": self.score,
            "symbol": self.symbol,
            "strategy": self.strategy,
            "cluster": self.cluster,
            "regime": self.regime,
            "volatility_ratio": self.volatility_ratio,
            "alignment": self.alignment,
            "existing_basket": self.existing_basket,
            "open_symbol_baskets": self.open_symbol_baskets,
            "open_cluster_baskets": self.open_cluster_baskets,
            "drawdown_pct": self.drawdown_pct,
            "margin_use_pct": self.margin_use_pct,
            "base_strategy_budget": self.base_strategy_budget,
            "adjusted_strategy_budget": self.adjusted_strategy_budget,
            "factors": list(self.factors),
            "reason": self.reason,
            "genome_profile": self.genome_profile,
            "genome_style": self.genome_style,
            "genome_validated": self.genome_validated,
            "genome_stability_score": self.genome_stability_score,
        }


def _account_risk_state(margin: Mapping[str, Any]) -> Tuple[float, float, float]:
    try:
        equity = float(margin.get("equity", 0) or 0)
    except Exception:
        equity = 0.0
    try:
        balance = float(margin.get("balance", 0) or 0)
    except Exception:
        balance = 0.0
    try:
        used_margin = float(margin.get("margin", 0) or 0)
    except Exception:
        used_margin = 0.0
    try:
        free_margin = float(margin.get("margin_free", 0) or 0)
    except Exception:
        free_margin = 0.0
    drawdown = max(0.0, (balance - equity) / balance * 100.0) if balance > 0 and equity > 0 else 0.0
    if equity > 0 and used_margin > 0:
        margin_use = max(0.0, used_margin / equity * 100.0)
    elif equity > 0 and free_margin >= 0:
        margin_use = max(0.0, (equity - free_margin) / equity * 100.0)
    else:
        margin_use = 0.0
    return equity, drawdown, margin_use


class PortfolioIntelligenceEngine:
    def evaluate(
        self,
        settings: Mapping[str, Any],
        symbol: str,
        strategy: str,
        analysis: MTFAnalysis,
        signal: Optional[Signal],
        open_trades: Sequence[Mapping[str, Any]],
        margin: Mapping[str, Any],
        genome_decision: Any = None,
    ) -> PortfolioDecision:
        strategy = str(strategy).upper()
        ns = normalize_symbol(symbol)
        cluster = symbol_cluster(ns)
        regime = str(getattr(analysis, "regime", "RANGE") or "RANGE").upper()
        vol = float(getattr(analysis, "volatility_ratio", 1.0) or 1.0)
        align = int(getattr(analysis, "alignment", 0) or 0)
        factors = []
        genome_profile = ""
        genome_style = ""
        genome_validated = None
        genome_stability = None
        if genome_decision is not None:
            pkg = getattr(genome_decision, "package", None)
            genome_profile = str(getattr(pkg, "name", "") or "")
            genome_style = str(getattr(genome_decision, "resolved_style", "") or "")
            genome_validated = bool(getattr(genome_decision, "validated", False))
            stability = getattr(genome_decision, "stability_score", None)
            genome_stability = None if stability is None else float(stability)

        equity, drawdown, margin_use = _account_risk_state(margin or {})
        baskets = _open_robot_baskets(open_trades)
        existing = (ns, strategy) in baskets
        symbol_baskets = {(s, st) for (s, st) in baskets if s == ns}
        cluster_baskets = {(s, st) for (s, st) in baskets if symbol_cluster(s) == cluster}

        try:
            base_budget = strategy_risk_budget(settings, strategy, equity).strategy_risk_amount
        except Exception:
            base_budget = 0.0

        if not bool(settings.get("portfolio_intelligence_enabled", True)):
            return PortfolioDecision(
                True, 1.0, 100, ns, strategy, cluster, regime, vol, align, existing,
                len(symbol_baskets), len(cluster_baskets), drawdown, margin_use,
                base_budget, base_budget, ("Portfolio Intelligence disabled",), "PIE OFF",
                genome_profile=genome_profile, genome_style=genome_style, genome_validated=genome_validated,
                genome_stability_score=genome_stability,
            )

        allowed = True
        mult = 1.0

        # Account-level hard brakes.  Existing positions remain manageable because
        # the caller passes allowed=False as "no new risk", not "stop the engine".
        dd_stop = float(settings.get("portfolio_drawdown_stop_pct", 10.0) or 10.0)
        dd_brake = float(settings.get("portfolio_drawdown_brake_pct", 5.0) or 5.0)
        margin_stop = float(settings.get("portfolio_margin_stop_pct", 55.0) or 55.0)
        margin_brake = float(settings.get("portfolio_margin_brake_pct", 35.0) or 35.0)
        if drawdown >= dd_stop > 0:
            allowed = False
            factors.append(f"Account DD {drawdown:.2f}% >= stop {dd_stop:.2f}%")
        elif drawdown >= dd_brake > 0:
            mult *= 0.50
            factors.append(f"Drawdown brake ×0.50 ({drawdown:.2f}%)")
        if margin_use >= margin_stop > 0:
            allowed = False
            factors.append(f"Margin use {margin_use:.1f}% >= stop {margin_stop:.1f}%")
        elif margin_use >= margin_brake > 0:
            mult *= 0.60
            factors.append(f"Margin brake ×0.60 ({margin_use:.1f}%)")

        # Concentration: count logical baskets/strategies, not every recovery level.
        max_cluster = max(1, int(settings.get("portfolio_max_cluster_baskets", 3) or 3))
        max_symbol = max(1, int(settings.get("portfolio_max_symbol_strategies", 2) or 2))
        if not existing and len(cluster_baskets) >= max_cluster:
            allowed = False
            factors.append(f"Cluster {cluster} at basket cap {len(cluster_baskets)}/{max_cluster}")
        elif len(cluster_baskets) > 0:
            concentration = max(0.40, 0.75 ** len(cluster_baskets))
            mult *= concentration
            factors.append(f"Cluster concentration ×{concentration:.2f} ({len(cluster_baskets)} baskets)")
        if not existing and len(symbol_baskets) >= max_symbol:
            allowed = False
            factors.append(f"Symbol {ns} at strategy cap {len(symbol_baskets)}/{max_symbol}")
        elif len(symbol_baskets) > 0 and not existing:
            mult *= 0.70
            factors.append("Another strategy already uses this symbol ×0.70")

        # Market regime layer.
        if strategy in RECOVERY_STRATEGIES:
            if regime == "HIGH_VOL" or vol >= float(settings.get("portfolio_high_vol_ratio", 1.45) or 1.45):
                if not existing and bool(settings.get("portfolio_block_recovery_start_high_vol", True)):
                    allowed = False
                    factors.append("Recovery basket start blocked in HIGH_VOL")
                else:
                    mult *= 0.45
                    factors.append("Recovery exposure in HIGH_VOL ×0.45")
            elif regime == "TREND":
                consensus = str(getattr(analysis, "consensus", "RANGE") or "RANGE").upper()
                counter = bool(signal) and ((signal.side == "LONG" and consensus == "BEARISH") or (signal.side == "SHORT" and consensus == "BULLISH"))
                factor = 0.55 if counter else 0.75
                mult *= factor
                factors.append(f"Recovery in TREND ×{factor:.2f}" + (" countertrend" if counter else ""))
            elif regime == "RANGE" and vol <= 1.0:
                factors.append("RANGE supports recovery; no risk increase above user budget")
        else:
            if regime == "HIGH_VOL" or vol >= 1.60:
                mult *= 0.65
                factors.append("Directional signal in HIGH_VOL ×0.65")
            if align < 35:
                mult *= 0.60
                factors.append(f"Weak MTF alignment {align}% ×0.60")
            elif align < 55:
                mult *= 0.80
                factors.append(f"Moderate MTF alignment {align}% ×0.80")

        # Candidate quality changes allocation downward only.
        if signal is not None:
            q = int(getattr(signal, "score", 0) or 0)
            if q < 60:
                mult *= 0.50
                factors.append(f"Signal quality {q} ×0.50")
            elif q < 75:
                mult *= 0.75
                factors.append(f"Signal quality {q} ×0.75")
            elif q < 85:
                mult *= 0.90
                factors.append(f"Signal quality {q} ×0.90")

        # Genome research confidence only affects HARE capital, never signal logic.
        if strategy == "HERMAN_RECOVERY" and genome_decision is not None:
            if not bool(getattr(genome_decision, "validated", False)):
                mult *= 0.80
                factors.append("Luiza heuristic/unvalidated ×0.80")
            else:
                stability = getattr(genome_decision, "stability_score", None)
                if stability is not None and float(stability) < 60:
                    mult *= 0.80
                    factors.append(f"Validated but stability {float(stability):.0f} < 60 ×0.80")
                elif stability is not None and float(stability) < 75:
                    mult *= 0.90
                    factors.append(f"Stability {float(stability):.0f} ×0.90")

        mult = max(0.0, min(1.0, mult))
        min_mult = max(0.0, min(1.0, float(settings.get("portfolio_min_risk_multiplier", 0.25) or 0.25)))
        if mult < min_mult:
            allowed = False
            factors.append(f"Risk multiplier {mult:.2f} below minimum {min_mult:.2f}")

        adjusted = base_budget * mult if allowed else 0.0
        score = max(0, min(100, int(round(mult * 100))))
        if allowed:
            reason = f"ALLOW • {cluster} • risk ×{mult:.2f} • budget {adjusted:.2f}/{base_budget:.2f}"
        else:
            reason = f"BLOCK NEW RISK • {cluster} • " + ("; ".join(factors[-3:]) if factors else "portfolio guard")
        return PortfolioDecision(
            allowed, mult, score, ns, strategy, cluster, regime, vol, align, existing,
            len(symbol_baskets), len(cluster_baskets), drawdown, margin_use,
            base_budget, adjusted, tuple(factors), reason,
            genome_profile=genome_profile, genome_style=genome_style, genome_validated=genome_validated,
            genome_stability_score=genome_stability,
        )


def apply_portfolio_decision(settings: Mapping[str, Any], decision: PortfolioDecision) -> Dict[str, Any]:
    out = dict(settings)
    out["portfolio_intelligence_multiplier"] = float(decision.risk_multiplier if decision.allowed else 0.0)
    out["portfolio_allow_new_risk"] = bool(decision.allowed)
    out["portfolio_intelligence_reason"] = decision.reason
    return out
