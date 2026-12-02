from __future__ import annotations

"""Strategy Genome / Market Regime router for TechnoInvest Trading Lab v8.

The router never claims that a heuristic preset is statistically optimal.  Packages
with validated out-of-sample research metadata are ranked above unvalidated ones.
If no validated package is available, the router chooses a conservative Luiza
profile from transparent regime rules and marks the decision HEURISTIC.
"""

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

from algorithm_packages import AlgorithmLibrary, AlgorithmPackage
from models import MTFAnalysis


@dataclass(frozen=True)
class GenomeDecision:
    package: Optional[AlgorithmPackage]
    requested_style: str
    resolved_style: str
    regime: str
    volatility_ratio: float
    validated: bool
    stability_score: Optional[float]
    reason: str


def normalize_symbol(value: str) -> str:
    """Canonicalize common white-label symbol suffixes for Luiza routing."""
    raw = "".join(ch for ch in str(value).upper() if ch.isalnum())
    aliases = ("EURUSD", "GBPUSD", "USDJPY", "US500", "US100", "DE40")
    for base in aliases:
        if raw.startswith(base):
            return base
    if raw.startswith("GOLD") or raw.startswith("XAUUSD"):
        return "GOLD"
    return raw


def _profile_from_package(pkg: AlgorithmPackage) -> str:
    routing = pkg.routing if isinstance(getattr(pkg, "routing", None), dict) else {}
    p = str(routing.get("profile") or routing.get("style") or "").upper()
    if p in ("AGGRESSIVE", "AGRESSIVE"):
        return "AGGRESSIVE"
    if p in ("NEUTRAL", "MODERATE"):
        return "NEUTRAL"
    if p in ("SLOW", "CONSERVATIVE"):
        return "SLOW"
    name = pkg.name.upper()
    if "AGRESSIVE" in name or "AGGRESSIVE" in name:
        return "AGGRESSIVE"
    if "SLOW" in name:
        return "SLOW"
    if "NEUTRAL" in name:
        return "NEUTRAL"
    return ""


def automatic_style(analysis: MTFAnalysis) -> str:
    """Risk-style choice when the user selects Luiza AUTO.

    Mean-reversion/recovery systems are most vulnerable in strong trend/high-vol
    regimes.  AUTO therefore becomes deliberately slower in those states.
    """
    regime = str(getattr(analysis, "regime", "RANGE") or "RANGE").upper()
    vol = float(getattr(analysis, "volatility_ratio", 1.0) or 1.0)
    align = int(getattr(analysis, "alignment", 0) or 0)
    if regime == "HIGH_VOL" or vol >= 1.45:
        return "SLOW"
    if regime == "TREND":
        return "SLOW" if align >= 70 else "NEUTRAL"
    # Range: permit more active recovery only when volatility is not elevated.
    if vol <= 0.90:
        return "AGGRESSIVE"
    return "NEUTRAL"


def _research_quality(pkg: AlgorithmPackage) -> Tuple[bool, Optional[float]]:
    r = pkg.research if isinstance(pkg.research, dict) else {}
    status = str(r.get("status", "")).lower()
    validated = any(x in status for x in ("validated", "out_of_sample", "walk_forward", "oos")) and "unvalidated" not in status
    try:
        score = float(r.get("stability_score")) if r.get("stability_score") is not None else None
    except Exception:
        score = None
    return validated, score


def select_package(library: AlgorithmLibrary, symbol: str, timeframe: str, analysis: MTFAnalysis,
                   requested_style: str = "AUTO", base_strategy: str = "HERMAN_RECOVERY") -> GenomeDecision:
    requested = str(requested_style or "AUTO").upper()
    if requested == "AGRESSIVE":
        requested = "AGGRESSIVE"
    resolved = automatic_style(analysis) if requested == "AUTO" else requested
    if resolved not in ("AGGRESSIVE", "NEUTRAL", "SLOW"):
        resolved = "NEUTRAL"

    ns = normalize_symbol(symbol)
    tf = str(timeframe).upper()
    regime = str(getattr(analysis, "regime", "RANGE") or "RANGE").upper()
    vol = float(getattr(analysis, "volatility_ratio", 1.0) or 1.0)

    candidates: List[Tuple[float, AlgorithmPackage, bool, Optional[float]]] = []
    for pkg in library.list():
        if pkg.base_strategy != base_strategy:
            continue
        routing = pkg.routing if isinstance(pkg.routing, dict) else {}
        symbols = [normalize_symbol(x) for x in routing.get("symbols", [])]
        if symbols and ns not in symbols:
            continue
        tfs = [str(x).upper() for x in routing.get("timeframes", [])]
        if tfs and tf not in tfs:
            continue
        regimes = [str(x).upper() for x in routing.get("regimes", [])]
        if regimes and regime not in regimes:
            continue
        profile = _profile_from_package(pkg)
        if profile and profile != resolved:
            continue
        try:
            vmin = float(routing.get("volatility_min", 0.0))
            vmax = float(routing.get("volatility_max", 99.0))
        except Exception:
            vmin, vmax = 0.0, 99.0
        if not (vmin <= vol <= vmax):
            continue

        validated, stability = _research_quality(pkg)
        score = 0.0
        if validated:
            score += 1000.0
            score += float(stability or 0.0)
        elif stability is not None:
            score += min(50.0, max(0.0, stability) * 0.25)
        if symbols:
            score += 60.0
        if tfs:
            score += 25.0
        if regimes:
            score += 20.0
        if profile == resolved:
            score += 100.0
        # Optional research metrics can break ties without dominating validation.
        r = pkg.research if isinstance(pkg.research, dict) else {}
        try:
            score += min(20.0, max(-20.0, float(r.get("expectancy_r", 0.0)) * 10.0))
        except Exception:
            pass
        candidates.append((score, pkg, validated, stability))

    if not candidates:
        return GenomeDecision(None, requested, resolved, regime, vol, False, None,
                              f"Нет совместимого {base_strategy} .tialgo для {symbol}/{tf}/{regime}; используются ручные настройки")
    candidates.sort(key=lambda x: (x[0], x[1].version), reverse=True)
    _, pkg, validated, stability = candidates[0]
    if validated:
        reason = f"OOS/validated профиль выбран по symbol+TF+regime; stability={stability if stability is not None else 'n/a'}"
    else:
        reason = f"HEURISTIC Luiza {resolved}: режим {regime}, vol={vol:.2f}x. Требуется Research/OOS validation"
    return GenomeDecision(pkg, requested, resolved, regime, vol, validated, stability, reason)


def apply_decision(settings: Dict[str, Any], decision: GenomeDecision, *, preserve_timeframes: bool = True) -> Dict[str, Any]:
    out = dict(settings)
    if not decision.package:
        return out
    for key, value in decision.package.parameters.items():
        if preserve_timeframes and key in ("macro_period", "context_period", "execution_period"):
            continue
        out[key] = value
    out["genome_last_package_id"] = decision.package.package_id
    out["genome_last_package_name"] = decision.package.name
    out["genome_last_reason"] = decision.reason
    return out
