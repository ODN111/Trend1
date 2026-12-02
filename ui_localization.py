"""Russian UI labels and concise operator help for MARK 2 PRO.

Internal configuration keys stay stable for backwards compatibility.  This
module changes presentation only: operators see Russian names and explanations
while saved settings keep their existing machine-readable identifiers.
"""

from __future__ import annotations

from typing import Any


NAV_ITEMS_RU = (
    ("Dashboard", "Главная"),
    ("Charts", "Графики"),
    ("Signals", "Сигналы"),
    ("Positions", "Позиции"),
    ("Portfolio", "Портфель"),
    ("Strategy Control", "Управление стратегиями"),
    ("Shadow & Audit", "Shadow и аудит"),
    ("Strategies", "Стратегии"),
    ("Market Scan", "Сканер рынка"),
    ("Research Lab", "Лаборатория исследований"),
    ("Backtest Lab", "Лаборатория бэктестов"),
    ("Logs", "Журналы"),
    ("Settings", "Настройки"),
)

PAGE_TITLES_RU = dict(NAV_ITEMS_RU)

STRATEGY_NAMES_RU = {
    "SMART_MONEY": "Умные деньги",
    "OLD_MONEY": "Классическая трендовая",
    "GRID_MARTINGALE": "Сеточная стратегия",
    "HERMAN_RECOVERY": "HARE Recovery",
    "LUIZA": "Luiza",
}

THEME_NAMES_RU = {
    "WHITE": "Белая",
    "GREEN": "Зелёная",
    "YELLOW": "Жёлтая",
    "BLACK": "Чёрная",
}
THEME_KEYS_BY_RU = {value: key for key, value in THEME_NAMES_RU.items()}

SIZING_NAMES_RU = {
    "deposit_auto": "Динамический от депозитного риск-бюджета",
    "fixed_lot": "Фиксированный лот",
}
SIZING_KEYS_BY_RU = {value: key for key, value in SIZING_NAMES_RU.items()}


GROUPS = (
    ("global_risk_", "Глобальный риск"),
    ("portfolio_", "Портфель"),
    ("deployment_", "Матрица запуска"),
    ("autotrade_", "Автоторговля"),
    ("analytics_", "Аналитика"),
    ("audit_", "Аудит исполнения"),
    ("notification_", "Уведомления"),
    ("notifications_", "Уведомления"),
    ("notify_", "Уведомления"),
    ("strategy_", "Стратегии"),
    ("simple_", "Простой режим"),
    ("shadow_", "Shadow Mode"),
    ("genome_", "Геном стратегии"),
    ("grid_", "Сеточная стратегия"),
    ("hare_", "HARE Recovery"),
    ("luiza_", "Luiza"),
    ("old_", "Классическая трендовая"),
    ("mtf_", "Мультитаймфрейм"),
)


TOKEN_RU = {
    "actions": "действия", "active": "активная", "adaptive": "адаптивный",
    "age": "возраст", "algorithms": "алгоритмы", "alignment": "согласованность",
    "allocation": "распределение", "allow": "разрешить", "analysis": "анализ",
    "anomaly": "аномалия", "atr": "ATR", "auto": "автоматический",
    "backtest": "бэктест", "bars": "бары", "base": "базовый", "basket": "корзина",
    "baskets": "корзины", "block": "блокировать", "blocked": "заблокированные",
    "boll": "Bollinger", "brake": "порог снижения", "broker": "брокер",
    "buffer": "буфер", "cache": "кэш", "candle": "свеча", "cap": "жёсткий лимит",
    "capital": "капитал", "chart": "график", "cluster": "кластер",
    "confirmation": "подтверждение", "confirmations": "подтверждения",
    "consecutive": "подряд", "context": "контекст", "cooldown": "пауза",
    "countertrend": "контртренд", "critical": "критическая", "currency": "валютная",
    "daily": "дневной", "days": "дни", "decay": "снижение", "decisions": "решения",
    "default": "по умолчанию", "demo": "демо", "deposit": "депозит",
    "directional": "направленный", "displacement": "импульс", "drawdown": "просадка",
    "ema": "EMA", "enabled": "включён", "entry": "вход", "execution": "исполнение",
    "expanded": "расширено", "exposure": "экспозиция", "fast": "быстрая",
    "fib": "Fibonacci", "fixed": "фиксированный", "fractal": "фрактал",
    "freeze": "заморозка", "from": "от", "full": "полные", "grace": "ожидание",
    "hard": "жёсткий", "high": "высокий", "history": "история", "horizon": "горизонт",
    "hybrid": "гибрид", "include": "включать", "intelligence": "интеллект",
    "interval": "интервал", "kernel": "ядро", "left": "слева", "level": "уровень",
    "levels": "уровни", "limit": "лимит", "log": "журнал", "long": "покупки",
    "lookback": "глубина истории", "loss": "убыток", "lot": "лот", "lots": "лоты",
    "macro": "макро", "manual": "ручная", "margin": "маржа", "matrix": "матрица",
    "max": "максимальный", "min": "минимальный", "minutes": "минуты",
    "missing": "отсутствующий", "mode": "режим", "model": "модель", "models": "модели",
    "monitor": "мониторинг", "multi": "несколько", "multiplier": "множитель",
    "news": "новости", "on": "при", "only": "только", "open": "открытый",
    "order": "заявка", "pause": "пауза", "pct": "%", "per": "на",
    "period": "период", "points": "пункты", "policy": "правило", "position": "позиция",
    "positions": "позиции", "preserve": "сохранять", "probability": "вероятность",
    "profile": "профиль", "pullback": "откат", "quality": "качество", "quote": "котировки",
    "rate": "доля", "ratio": "отношение", "ratios": "коэффициенты", "real": "реальный",
    "reconcile": "сверка", "recovery": "восстановление", "reference": "расчётный",
    "refresh": "обновление", "regime": "режим рынка", "require": "требовать",
    "retrace": "возврат", "right": "справа", "risk": "риск", "robot": "робот",
    "rollback": "откат-подтверждение", "round": "округлять", "rr": "RR",
    "rsi": "RSI", "sample": "выборка", "scale": "масштаб", "schema": "схема",
    "score": "оценка", "sec": "секунды", "session": "сессионный", "settings": "настройки",
    "share": "разделять", "short": "продажи", "sidebar": "левое меню",
    "signal": "сигнал", "signals": "сигналы", "sizing": "расчёт объёма",
    "slope": "наклон", "slow": "медленная", "smc": "Smart Money", "snapshot": "снимок",
    "sound": "звук", "source": "источник", "spacing": "шаг", "spread": "спред",
    "start": "запуск", "status": "статус", "std": "отклонение", "step": "шаг",
    "stop": "стоп", "strategies": "стратегии", "style": "стиль", "swing": "экстремум",
    "symbol": "инструмент", "symbols": "инструменты", "sync": "синхронизация",
    "target": "цель", "tf": "таймфрейм", "theme": "тема", "timeframes": "таймфреймы",
    "timeout": "тайм-аут", "total": "общий", "trade": "сделка", "trades": "сделки",
    "trigger": "порог", "ui": "интерфейс", "unit": "единица", "units": "единицы",
    "url": "адрес", "use": "использование", "user": "пользователь", "validated": "проверенный",
    "version": "версия", "vol": "волатильность", "volume": "объём", "watch": "наблюдать",
    "watchlist": "список инструментов", "weekly": "недельный", "weights": "веса",
    "window": "окно",
}


EXACT_TITLES = {
    "ui_theme": "Тема интерфейса",
    "sidebar_expanded": "Расширенное левое меню",
    "simple_min_lot": "Минимальный объём сделки, лот",
    "position_sizing": "Способ расчёта объёма",
    "fixed_lot": "Фиксированный объём, лот",
    "enabled_strategies": "Включённые стратегии",
    "active_strategy": "Стратегия на графике",
    "watchlist": "Список инструментов",
    "analysis_timeframes": "Таймфреймы анализа",
    "strategy_timeframes": "Таймфреймы по стратегиям",
    "strategy_risk_weights": "Веса риска стратегий",
    "demo_url": "Адрес xAPI DEMO",
    "real_url": "Адрес xAPI REAL",
    "mode": "Режим счёта",
    "autotrade_enabled": "Разрешить модуль автоторговли",
    "autotrade_require_history": "Блокировать сделки по историческому hit-rate",
    "xapi_always_on": "Автовосстановление xAPI 24/7",
    "xapi_heartbeat_sec": "Heartbeat xAPI, сек",
    "xapi_reconnect_max_sec": "Макс. пауза reconnect, сек",
    "notifications_enabled": "Системные уведомления",
    "notify_watch_signals": "Уведомления по торговым сигналам",
    "global_risk_manual_freeze": "Ручная блокировка нового риска",
    "settings_schema_version": "Версия схемы настроек",
    "audit_history_date_from": "История аудита: дата начала",
    "audit_history_date_to": "История аудита: дата окончания",
    "audit_terminal_trades_only": "Только сделки терминала MARK 2",
}


EXACT_HELP = {
    "ui_theme": "Меняет только оформление терминала. Торговая логика и риск-параметры не изменяются.",
    "sidebar_expanded": "Определяет стартовую ширину левого меню. Меню также можно развернуть кнопкой в любой момент.",
    "simple_min_lot": "В динамическом режиме меньший расчётный объём блокируется, а не увеличивается. В фиксированном режиме это точный лот сделки.",
    "position_sizing": "Динамический режим рассчитывает объём из риск-бюджета; фиксированный использует заданный лот с сохранением всех глобальных ограничений.",
    "fixed_lot": "Используется только при фиксированном способе расчёта объёма.",
    "enabled_strategies": "Только отмеченные стратегии участвуют в сканировании и могут получать разрешение на новую сделку.",
    "active_strategy": "Выбирает отображаемую на графике стратегию и не включает AUTO самостоятельно.",
    "watchlist": "Инструменты, котировки которых терминал может загружать и анализировать.",
    "analysis_timeframes": "Общий набор таймфреймов; индивидуальная матрица стратегий имеет приоритет.",
    "strategy_timeframes": "Для каждой стратегии должен быть выбран хотя бы один таймфрейм.",
    "strategy_risk_weights": "Распределяет портфельный риск между стратегиями и не отменяет жёсткие лимиты.",
    "autotrade_enabled": "Разрешает модуль, но после запуска всё равно требуется ручное подтверждение ARM.",
    "autotrade_require_history": "Если включено, Smart Money и Old Money требуют минимальный historical hit-rate и размер выборки. Если выключено, статистика продолжает рассчитываться и отображаться, но не блокирует исполнение.",
    "xapi_always_on": "MARK остаётся в безопасном режиме и переподключается после 503, timeout, закрытого рынка или сетевого обрыва без ручного вмешательства.",
    "xapi_heartbeat_sec": "Интервал фоновой проверки MAIN и дополнительных xAPI-сессий.",
    "xapi_reconnect_max_sec": "Верхняя граница паузы между бесконечными попытками восстановления.",
    "notifications_enabled": "Главный переключатель системных уведомлений MARK. Не влияет на расчёт сигналов или торговлю.",
    "notify_watch_signals": "Включает или выключает только уведомления о новых торговых сигналах. Не отключает сами сигналы и AUTO execution.",
    "global_risk_manual_freeze": "Блокирует только новый риск. Уже открытые позиции продолжают защитное сопровождение.",
    "demo_url": "Сетевой адрес DEMO-сервера xAPI. Изменяйте только при указании брокера.",
    "real_url": "Сетевой адрес REAL-сервера xAPI. REAL дополнительно требует ручного подтверждения сессии.",
    "settings_schema_version": "Служебная версия формата. Не изменяйте вручную.",
    "audit_history_date_from": "Начало периода Shadow и аудита в UTC. Конечная дата включается целиком.",
    "audit_history_date_to": "Последний день периода Shadow и аудита в UTC; учитываются сделки до 23:59:59 включительно.",
    "audit_terminal_trades_only": "Если включено, REAL-история и отчёт содержат только сделки с метками MARK 2. Если выключено — все сделки из истории брокера.",
}


def _group_and_tail(key: str) -> tuple[str, str]:
    for prefix, title in GROUPS:
        if key.startswith(prefix):
            return title, key[len(prefix):]
    return "Общие настройки", key


def setting_title(key: str) -> str:
    if key in EXACT_TITLES:
        return EXACT_TITLES[key]
    group, tail = _group_and_tail(key)
    words = [TOKEN_RU.get(token, token.upper()) for token in tail.split("_") if token]
    detail = " ".join(words).strip()
    return f"{group} — {detail}" if detail else group


def setting_help(key: str, value: Any = None) -> str:
    if key in EXACT_HELP:
        return EXACT_HELP[key]
    group, _tail = _group_and_tail(key)
    if key.endswith("_enabled") or key.startswith(("allow_", "block_")):
        return f"Включает или отключает этот параметр раздела «{group}». AUTO при этом не включается самостоятельно."
    if key.endswith("_pct"):
        return f"Значение в процентах для раздела «{group}». Нулевое значение может отключать порог только там, где это предусмотрено алгоритмом."
    if "lot" in key or key.endswith("_volume"):
        return f"Объём в лотах для раздела «{group}». Итоговое значение дополнительно ограничивается брокером и Global Risk Kernel."
    if key.endswith(("_period", "_bars", "_lookback")):
        return f"Глубина расчёта в свечах для раздела «{group}». Большее значение обычно делает реакцию медленнее."
    if key.endswith(("_sec", "_minutes", "_min", "_days")):
        return f"Временной интервал для раздела «{group}». Значение сохраняется между запусками."
    if "quality" in key or "score" in key:
        return f"Порог качества 0–100 для раздела «{group}»: большее значение означает более строгий отбор."
    if "timeframe" in key or key.startswith("mtf_"):
        return f"Параметр мультитаймфреймового анализа раздела «{group}». Для каждой включённой стратегии нужен хотя бы один TF."
    if key.endswith("_mode") or key.endswith("_profile") or key.endswith("_style"):
        return f"Выбирает алгоритм работы раздела «{group}». После изменения AUTO разоружается до нового подтверждения."
    if "max_" in key or "_max_" in key or key.endswith("_cap"):
        return f"Верхний защитный предел раздела «{group}». Он не отменяет более строгие глобальные ограничения."
    if "min_" in key or "_min_" in key:
        return f"Минимально допустимое значение раздела «{group}»."
    if isinstance(value, bool):
        return f"Переключатель раздела «{group}». Изменение сохраняется после нажатия кнопки сохранения."
    return f"Параметр раздела «{group}». Изменяйте его только после проверки в Research/OOS и DEMO."
