from __future__ import annotations

"""Explain why a valid market signal can or cannot reach broker execution.

This module is diagnostic only.  It does not relax, bypass or replace any
execution, portfolio or global-risk guard.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence


@dataclass(frozen=True)
class GateCheck:
    code: str
    label: str
    allowed: bool
    detail: str
    stage: str = "CONFIG"

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "label": self.label,
            "allowed": self.allowed,
            "detail": self.detail,
            "stage": self.stage,
        }


def _norm(value: Any) -> str:
    return str(value or "").strip().upper()


def readiness_key(strategy: Any, symbol: Any, timeframe: Any) -> str:
    return f"{_norm(strategy)}|{_norm(symbol)}|{_norm(timeframe)}"


def _symbol_selected(symbol: str, configured: set[str]) -> bool:
    """Accept common broker suffixes/prefixes without weakening the symbol list."""
    current = _norm(symbol)
    return any(
        current == candidate
        or current.startswith(candidate + ".")
        or current.startswith(candidate + "_")
        or candidate.startswith(current + ".")
        or candidate.startswith(current + "_")
        for candidate in configured
    )


def _selected_timeframes(settings: Mapping[str, Any], strategy: str) -> set[str]:
    matrix = settings.get("strategy_timeframes")
    if isinstance(matrix, Mapping):
        values = matrix.get(strategy, settings.get("analysis_timeframes", ()))
    else:
        values = settings.get("analysis_timeframes", ())
    return {_norm(value) for value in (values or ()) if str(value or "").strip()}


def _signal_value(signal: Any, name: str, default: Any = None) -> Any:
    return getattr(signal, name, default) if signal is not None else default


def evaluate_execution_readiness(
    settings: Mapping[str, Any],
    *,
    strategy: str,
    symbol: str,
    timeframe: str,
    connected: bool,
    connected_mode: str,
    autotrade_armed: bool,
    deployment: Any,
    signal: Any = None,
    news_blocked: bool = False,
    portfolio_decision: Any = None,
    global_risk_decision: Any = None,
    runtime_available: bool = True,
    runtime_reason: str = "",
) -> dict[str, Any]:
    strategy_name = _norm(strategy)
    symbol_name = _norm(symbol)
    tf_name = _norm(timeframe)
    enabled_strategies = {_norm(value) for value in settings.get("enabled_strategies", ()) or ()}
    trade_symbols = {_norm(value) for value in settings.get("autotrade_symbols", ()) or ()}
    selected_tfs = _selected_timeframes(settings, strategy_name)
    deployment_allowed = bool(getattr(deployment, "broker_new_risk_allowed", False))
    deployment_mode = _norm(getattr(deployment, "deployment_mode", "OFF"))
    deployment_reason = str(getattr(deployment, "reason", "Нет решения матрицы"))
    checks: list[GateCheck] = [
        GateCheck("XAPI", "Подключение xAPI", bool(connected),
                  f"Сессия {str(connected_mode or '').upper()}" if connected else "Нет активной broker session"),
        GateCheck("AUTO_MODULE", "Модуль AUTO", bool(settings.get("autotrade_enabled", False)),
                  "Разрешён в настройках" if settings.get("autotrade_enabled", False) else "В настройках выключен 'Разрешить модуль автоторговли'"),
        GateCheck("AUTO_ARM", "Ручной START AUTO", bool(autotrade_armed),
                  "AUTO ARMED" if autotrade_armed else "После каждого запуска требуется START AUTO"),
        GateCheck("STRATEGY", "Стратегия разрешена", strategy_name in enabled_strategies,
                  strategy_name if strategy_name in enabled_strategies else f"{strategy_name} не отмечена для AUTO"),
        GateCheck("SYMBOL", "Инструмент разрешён", _symbol_selected(symbol_name, trade_symbols),
                  symbol_name if _symbol_selected(symbol_name, trade_symbols) else f"{symbol_name} отсутствует в списке инструментов AUTO"),
        GateCheck("TIMEFRAME", "Таймфрейм разрешён", tf_name in selected_tfs,
                  tf_name if tf_name in selected_tfs else f"{tf_name} не выбран для {strategy_name}"),
        GateCheck("DEPLOYMENT", "Матрица запуска", deployment_allowed,
                  f"{deployment_mode}: {deployment_reason}"),
        GateCheck("MANUAL_FREEZE", "Ручной FREEZE", not bool(settings.get("global_risk_manual_freeze", False)),
                  "FREEZE выключен" if not settings.get("global_risk_manual_freeze", False) else "FREEZE блокирует новый риск"),
        GateCheck("RUNTIME", "Исполнитель стратегии", bool(runtime_available),
                  "Контроллер готов" if runtime_available else (runtime_reason or "Контроллер исполнения недоступен"), "RUNTIME"),
    ]

    if signal is not None:
        score = float(_signal_value(signal, "score", 0) or 0)
        rr = float(_signal_value(signal, "rr", 0) or 0)
        if strategy_name in {"SMART_MONEY", "OLD_MONEY"}:
            min_quality = float(settings.get("autotrade_min_quality", 85) or 85)
            checks.append(GateCheck(
                "QUALITY", "Качество AUTO", score >= min_quality,
                f"{score:.0f}% при минимуме {min_quality:.0f}%", "SIGNAL",
            ))
            min_rr = float(settings.get("autotrade_min_rr", 2.0) or 2.0)
            checks.append(GateCheck(
                "RR", "Минимальный RR", rr >= min_rr,
                f"RR {rr:.2f} при минимуме {min_rr:.2f}", "SIGNAL",
            ))
            if bool(settings.get("autotrade_require_history", True)):
                sample = int(_signal_value(signal, "historical_sample", 0) or 0)
                hit_rate = _signal_value(signal, "historical_hit_rate", None)
                min_sample = int(settings.get("autotrade_min_history_sample", 10) or 10)
                min_rate = float(settings.get("autotrade_min_history_rate", 55.0) or 55.0)
                sample_ok = hit_rate is not None and sample >= min_sample
                rate_ok = hit_rate is not None and float(hit_rate) >= min_rate
                detail = (
                    f"n={sample}/{min_sample}, hit-rate {float(hit_rate):.1f}%/{min_rate:.1f}%"
                    if hit_rate is not None else f"Нет hit-rate, n={sample}/{min_sample}"
                )
                checks.append(GateCheck("HISTORY", "Исторический фильтр", sample_ok and rate_ok, detail, "SIGNAL"))
        else:
            threshold_key = {
                "GRID_MARTINGALE": "grid_min_quality",
                "HERMAN_RECOVERY": "hare_min_quality",
                "LUIZA": "luiza_min_quality",
            }.get(strategy_name, "autotrade_min_quality")
            min_quality = float(settings.get(threshold_key, 0) or 0)
            checks.append(GateCheck(
                "QUALITY", "Качество seed", score >= min_quality,
                f"{score:.0f}% при минимуме {min_quality:.0f}% ({threshold_key})", "SIGNAL",
            ))

    if bool(settings.get("autotrade_block_news", True)):
        checks.append(GateCheck(
            "NEWS", "Фильтр новостей", not bool(news_blocked),
            "Нет активной блокировки" if not news_blocked else "Сигнал попал в news block window", "MARKET",
        ))

    if portfolio_decision is not None:
        checks.append(GateCheck(
            "PIE", "Portfolio Intelligence", bool(getattr(portfolio_decision, "allowed", False)),
            str(getattr(portfolio_decision, "reason", "Нет причины PIE")), "RISK",
        ))
    if global_risk_decision is not None:
        checks.append(GateCheck(
            "GRK", "Global Risk Kernel", bool(getattr(global_risk_decision, "allowed", False)),
            str(getattr(global_risk_decision, "reason", "Нет причины GRK")), "RISK",
        ))

    blockers = [check for check in checks if not check.allowed]
    return {
        "key": readiness_key(strategy_name, symbol_name, tf_name),
        "strategy": strategy_name,
        "symbol": symbol_name,
        "timeframe": tf_name,
        "signal_quality": float(_signal_value(signal, "score", 0) or 0) if signal is not None else None,
        "ready": not blockers,
        "status": "READY" if not blockers else "BLOCKED",
        "primary_code": "READY" if not blockers else blockers[0].code,
        "summary": "Все известные фильтры разрешают исполнение" if not blockers else blockers[0].detail,
        "blockers": [check.as_dict() for check in blockers],
        "checks": [check.as_dict() for check in checks],
        "updated_utc": datetime.now(timezone.utc).isoformat(),
    }


def with_execution_result(payload: Mapping[str, Any], status: str, code: str, detail: str) -> dict[str, Any]:
    result = dict(payload or {})
    result["status"] = str(status or "BLOCKED").upper()
    result["ready"] = result["status"] in {"READY", "ORDER_ACCEPTED"}
    result["primary_code"] = str(code or result.get("primary_code") or "RUNTIME")
    result["summary"] = str(detail or result.get("summary") or "")
    result["execution_result"] = {"status": result["status"], "code": result["primary_code"], "detail": result["summary"]}
    result["updated_utc"] = datetime.now(timezone.utc).isoformat()
    return result


def readiness_summary(payload: Mapping[str, Any], limit: int = 4) -> str:
    blockers: Sequence[Mapping[str, Any]] = payload.get("blockers", ()) or ()
    if not blockers:
        return str(payload.get("summary") or "Все известные фильтры разрешают исполнение")
    lines = [str(item.get("detail") or item.get("label") or item.get("code")) for item in blockers[:max(1, int(limit))]]
    hidden = len(blockers) - len(lines)
    if hidden > 0:
        lines.append(f"Ещё блокировок: {hidden}")
    return "\n".join(lines)
