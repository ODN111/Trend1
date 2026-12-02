from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, Mapping, Optional

VALID_STRATEGIES = ("SMART_MONEY", "OLD_MONEY", "GRID_MARTINGALE", "HERMAN_RECOVERY", "LUIZA")


@dataclass(frozen=True)
class RiskBudget:
    capital_base: float
    portfolio_risk_pct: float
    portfolio_risk_amount: float
    strategy: str
    strategy_weight: float
    strategy_risk_amount: float
    strategy_risk_pct_of_deposit: float


def _clean_enabled(enabled: Iterable[str]) -> list[str]:
    out = []
    for x in enabled or []:
        s = str(x).upper()
        if s in VALID_STRATEGIES and s not in out:
            out.append(s)
    return out


def capital_base(settings: Mapping, account_equity: Optional[float] = None) -> float:
    """Return the capital base used for automatic risk sizing.

    If the user explicitly enables deposit-based sizing and provides a positive
    reference_deposit, that value is used. Otherwise current account equity is used.
    """
    use_deposit = bool(settings.get("auto_risk_from_deposit", True))
    try:
        dep = float(settings.get("reference_deposit", 0) or 0)
    except Exception:
        dep = 0.0
    try:
        eq = float(account_equity or 0)
    except Exception:
        eq = 0.0
    if use_deposit and dep > 0:
        return dep
    if eq > 0:
        return eq
    if dep > 0:
        return dep
    raise ValueError("Не задан расчетный депозит и не удалось получить equity")


def strategy_risk_budget(settings: Mapping, strategy: str, account_equity: Optional[float] = None) -> RiskBudget:
    strategy = str(strategy).upper()
    if strategy not in VALID_STRATEGIES:
        raise ValueError(f"Неизвестная стратегия: {strategy}")

    base = capital_base(settings, account_equity)
    pct = float(settings.get("portfolio_risk_pct", 1.0) or 0)
    hard = float(settings.get("portfolio_risk_hard_cap_pct", 5.0) or 0)
    if pct <= 0:
        raise ValueError("Portfolio risk должен быть > 0")
    if hard <= 0 or pct > hard:
        raise ValueError("Portfolio risk превышает жесткий лимит")

    enabled = _clean_enabled(settings.get("enabled_strategies", [strategy]))
    if not bool(settings.get("multi_strategy_enabled", True)):
        enabled = [strategy]
    if strategy not in enabled:
        enabled.append(strategy)

    mode = str(settings.get("risk_allocation_mode", "equal")).lower()
    weights_cfg = settings.get("strategy_risk_weights", {})
    if not isinstance(weights_cfg, Mapping):
        weights_cfg = {}

    if mode == "weights":
        weights: Dict[str, float] = {}
        for s in enabled:
            try:
                weights[s] = max(0.0, float(weights_cfg.get(s, 1.0)))
            except Exception:
                weights[s] = 1.0
        total = sum(weights.values())
        if total <= 0:
            weights = {s: 1.0 for s in enabled}
            total = float(len(enabled))
        share = weights[strategy] / total
    else:
        share = 1.0 / max(1, len(enabled))

    portfolio_amount = base * pct / 100.0
    strategy_amount = portfolio_amount * share
    strategy_pct = strategy_amount / base * 100.0 if base else 0.0

    # Portfolio Intelligence may only reduce (never increase) the strategy allocation.
    # The multiplier is injected into an ephemeral per-symbol settings copy by PIE.
    try:
        intelligence_mult = float(settings.get("portfolio_intelligence_multiplier", 1.0) or 0.0)
    except Exception:
        intelligence_mult = 1.0
    intelligence_mult = max(0.0, min(1.0, intelligence_mult))
    strategy_amount *= intelligence_mult
    strategy_pct = strategy_amount / base * 100.0 if base else 0.0

    # Final single-trade safety cap. For Grid/HARE this is the maximum projected basket loss;
    # for directional strategies it is the maximum planned loss at SL.
    per_trade_cap_pct = float(settings.get("max_risk_per_trade_pct", 2.0) or 0)
    if per_trade_cap_pct > 0:
        strategy_amount = min(strategy_amount, base * per_trade_cap_pct / 100.0)
        strategy_pct = strategy_amount / base * 100.0

    return RiskBudget(
        capital_base=base,
        portfolio_risk_pct=pct,
        portfolio_risk_amount=portfolio_amount,
        strategy=strategy,
        strategy_weight=share,
        strategy_risk_amount=strategy_amount,
        strategy_risk_pct_of_deposit=strategy_pct,
    )


def risk_summary(settings: Mapping, account_equity: Optional[float] = None) -> str:
    enabled = _clean_enabled(settings.get("enabled_strategies", []))
    if not enabled:
        enabled = [str(settings.get("active_strategy", "SMART_MONEY")).upper()]
    base = capital_base(settings, account_equity)
    parts = []
    for s in enabled:
        b = strategy_risk_budget(settings, s, account_equity)
        parts.append(f"{s}:{b.strategy_risk_amount:.2f} ({b.strategy_risk_pct_of_deposit:.2f}%)")
    return f"Risk base {base:,.2f} • " + " • ".join(parts)
