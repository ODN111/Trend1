"""Shared UTC period handling for Shadow & Audit views and reports."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Mapping


DATE_FORMAT = "%Y-%m-%d"


def _parse_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, DATE_FORMAT).date()
    except (TypeError, ValueError):
        return None


def normalize_date_value(value: Any) -> str:
    """Return a valid ISO date or an empty string for settings migration."""
    parsed = _parse_date(value)
    return parsed.isoformat() if parsed else ""


def history_period(settings: Mapping[str, Any], *, today: date | None = None) -> dict[str, Any]:
    """Resolve the operator period.

    The end date is inclusive in the UI. Database and broker queries use the
    following midnight as an exclusive boundary, avoiding lost trades late on
    the selected end date.
    """
    current = today or datetime.now(timezone.utc).date()
    try:
        fallback_days = max(1, int(float(settings.get("audit_reconcile_history_days", 90) or 90)))
    except (TypeError, ValueError):
        fallback_days = 90
    start_date = _parse_date(settings.get("audit_history_date_from")) or (current - timedelta(days=fallback_days))
    end_date = _parse_date(settings.get("audit_history_date_to")) or current
    if start_date > end_date:
        start_date, end_date = end_date, start_date

    start_dt = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    end_exclusive_dt = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=timezone.utc)
    return {
        "date_from": start_date,
        "date_to": end_date,
        "date_from_iso": start_date.isoformat(),
        "date_to_iso": end_date.isoformat(),
        "start_utc": start_dt.isoformat(),
        "end_utc": end_exclusive_dt.isoformat(),
        "start_ms": int(start_dt.timestamp() * 1000),
        "end_ms": int(end_exclusive_dt.timestamp() * 1000),
        "terminal_only": bool(settings.get("audit_terminal_trades_only", True)),
    }
