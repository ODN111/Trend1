from __future__ import annotations

"""Per-strategy deployment permissions.

The matrix is an execution ceiling, not an account selector. REAL still needs
an authenticated REAL socket and the existing runtime ARM confirmation. A
lower matrix mode can only remove permissions; it can never bypass a broker or
risk guard.
"""

from dataclasses import dataclass
from typing import Any, Dict, Iterable, Mapping, Sequence


DEPLOYMENT_MODES = ("OFF", "SHADOW", "DEMO", "REAL")


def _strategy(value: Any) -> str:
    return str(value or "").strip().upper()


def _symbol(value: Any) -> str:
    return str(value or "").strip().upper()


def _timeframe(value: Any) -> str:
    return str(value or "").strip().upper()


def deployment_key(strategy: Any, symbol: Any, timeframe: Any) -> str:
    return f"{_strategy(strategy)}|{_symbol(symbol)}|{_timeframe(timeframe)}"


def sanitize_mode(value: Any, default: str = "SHADOW") -> str:
    fallback = str(default or "SHADOW").strip().upper()
    fallback = fallback if fallback in DEPLOYMENT_MODES else "SHADOW"
    mode = str(value or fallback).strip().upper()
    return mode if mode in DEPLOYMENT_MODES else fallback


def sanitize_matrix(value: Any) -> Dict[str, str]:
    if not isinstance(value, Mapping):
        return {}
    result: Dict[str, str] = {}
    for raw_key, raw_mode in value.items():
        parts = str(raw_key or "").split("|")
        if len(parts) != 3 or not all(str(part).strip() for part in parts):
            continue
        result[deployment_key(*parts)] = sanitize_mode(raw_mode)
    return result


def _symbol_candidates(symbol: str, watchlist: Iterable[Any]) -> Sequence[str]:
    actual = _symbol(symbol)
    candidates = [_symbol(item) for item in watchlist if str(item or "").strip()]
    exact = [item for item in candidates if item == actual]
    if exact:
        return exact
    # xAPI brokers often append suffixes such as .demo, _US or a numeric marker.
    prefix = [item for item in candidates if actual.startswith(item) or item.startswith(actual)]
    return sorted(prefix, key=len, reverse=True) or [actual]


def deployment_mode(settings: Mapping[str, Any], strategy: Any, symbol: Any, timeframe: Any) -> str:
    if not bool(settings.get("deployment_matrix_enabled", True)):
        return "REAL"
    matrix = sanitize_matrix(settings.get("deployment_matrix"))
    default = sanitize_mode(settings.get("deployment_default_mode", "SHADOW"))
    for candidate in _symbol_candidates(_symbol(symbol), settings.get("watchlist", ()) or ()):
        key = deployment_key(strategy, candidate, timeframe)
        if key in matrix:
            return matrix[key]
    return default


@dataclass(frozen=True)
class DeploymentPermission:
    strategy: str
    symbol: str
    timeframe: str
    deployment_mode: str
    connected_mode: str
    analysis_allowed: bool
    shadow_allowed: bool
    broker_new_risk_allowed: bool
    reason: str

    def as_dict(self) -> Dict[str, Any]:
        return {
            "strategy": self.strategy,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "deployment_mode": self.deployment_mode,
            "connected_mode": self.connected_mode,
            "analysis_allowed": self.analysis_allowed,
            "shadow_allowed": self.shadow_allowed,
            "broker_new_risk_allowed": self.broker_new_risk_allowed,
            "reason": self.reason,
        }


def deployment_permission(
    settings: Mapping[str, Any], strategy: Any, symbol: Any, timeframe: Any,
    connected_mode: Any,
) -> DeploymentPermission:
    strategy_name = _strategy(strategy)
    symbol_name = _symbol(symbol)
    tf_name = _timeframe(timeframe)
    mode = deployment_mode(settings, strategy_name, symbol_name, tf_name)
    account = str(connected_mode or "").strip().lower()
    analysis_allowed = mode != "OFF"
    shadow_allowed = analysis_allowed and bool(settings.get("shadow_mode_enabled", True))
    if account == "demo":
        broker_allowed = mode in ("DEMO", "REAL")
    elif account == "real":
        broker_allowed = mode == "REAL"
    else:
        broker_allowed = False
    if mode == "OFF":
        reason = "Deployment OFF"
    elif mode == "SHADOW":
        reason = "Shadow-only deployment"
    elif account == "real" and mode != "REAL":
        reason = f"{mode} deployment cannot execute on REAL account"
    elif account not in ("demo", "real"):
        reason = "No authenticated DEMO/REAL account"
    else:
        reason = f"{mode} deployment permits {account.upper()} execution"
    return DeploymentPermission(
        strategy_name, symbol_name, tf_name, mode, account,
        analysis_allowed, shadow_allowed, broker_allowed, reason,
    )



def deployment_scope_keys(
    settings: Mapping[str, Any], strategies: Iterable[Any] | None = None,
    symbols: Iterable[Any] | None = None,
) -> list[str]:
    """Return canonical deployment keys for the operator-selected AUTO scope.

    The scope is intentionally limited to enabled strategies, AUTO symbols and
    each strategy's configured timeframes.  It never broadens permissions to the
    whole watchlist.
    """
    selected_strategies = [
        _strategy(value) for value in (strategies if strategies is not None else settings.get("enabled_strategies", ()) or ())
        if str(value or "").strip()
    ]
    selected_symbols = [
        _symbol(value) for value in (symbols if symbols is not None else settings.get("autotrade_symbols", ()) or ())
        if str(value or "").strip()
    ]
    strategy_tfs = settings.get("strategy_timeframes", {})
    if not isinstance(strategy_tfs, Mapping):
        strategy_tfs = {}
    fallback_tfs = settings.get("analysis_timeframes", ()) or ()
    keys: list[str] = []
    seen: set[str] = set()
    for strategy in selected_strategies:
        timeframes = strategy_tfs.get(strategy, fallback_tfs) or ()
        for symbol in selected_symbols:
            for timeframe in timeframes:
                key = deployment_key(strategy, symbol, timeframe)
                if key not in seen:
                    seen.add(key)
                    keys.append(key)
    return keys


def set_deployment_scope_mode(
    settings: Mapping[str, Any], target_mode: Any,
    strategies: Iterable[Any] | None = None, symbols: Iterable[Any] | None = None,
) -> tuple[Dict[str, str], int, int]:
    """Return a sanitized matrix with only the selected AUTO scope promoted/demoted."""
    mode = sanitize_mode(target_mode)
    matrix = sanitize_matrix(settings.get("deployment_matrix"))
    keys = deployment_scope_keys(settings, strategies, symbols)
    changed = 0
    for key in keys:
        if matrix.get(key) != mode:
            changed += 1
        matrix[key] = mode
    return matrix, changed, len(keys)


def deployment_scope_summary(
    settings: Mapping[str, Any], connected_mode: Any,
    strategies: Iterable[Any] | None = None, symbols: Iterable[Any] | None = None,
) -> Dict[str, Any]:
    """Summarize how many selected AUTO rows can reach the connected broker account."""
    account = str(connected_mode or "").strip().lower()
    keys = deployment_scope_keys(settings, strategies, symbols)
    if not keys:
        return {"total": 0, "executable": 0, "blocked": 0, "modes": {}, "account": account}
    if not bool(settings.get("deployment_matrix_enabled", True)):
        return {
            "total": len(keys), "executable": len(keys), "blocked": 0,
            "modes": {"LEGACY": len(keys)}, "account": account,
        }
    matrix = sanitize_matrix(settings.get("deployment_matrix"))
    default = sanitize_mode(settings.get("deployment_default_mode", "SHADOW"))
    counts: Dict[str, int] = {}
    executable = 0
    for key in keys:
        mode = matrix.get(key, default)
        counts[mode] = counts.get(mode, 0) + 1
        if (account == "real" and mode == "REAL") or (account == "demo" and mode in ("DEMO", "REAL")):
            executable += 1
    return {
        "total": len(keys), "executable": executable, "blocked": len(keys) - executable,
        "modes": counts, "account": account,
    }

def deployment_rows(settings: Mapping[str, Any]) -> list[Dict[str, str]]:
    rows: list[Dict[str, str]] = []
    strategies = [str(x).upper() for x in settings.get("enabled_strategies", ()) or ()]
    watchlist = [str(x).upper() for x in settings.get("watchlist", ()) or ()]
    strategy_tfs = settings.get("strategy_timeframes", {}) if isinstance(settings.get("strategy_timeframes"), Mapping) else {}
    for strategy in strategies:
        timeframes = strategy_tfs.get(strategy, settings.get("analysis_timeframes", ())) or ()
        for symbol in watchlist:
            for timeframe in timeframes:
                rows.append({
                    "key": deployment_key(strategy, symbol, timeframe),
                    "strategy": strategy,
                    "symbol": symbol,
                    "timeframe": str(timeframe).upper(),
                    "mode": deployment_mode(settings, strategy, symbol, timeframe),
                })
    return rows
