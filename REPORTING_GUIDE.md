# Detailed Trading Journal & Reports

**MARK 2 PRO v10.3.6 — by from Herman Batts**

## Где хранятся логи
Основная аналитическая база:

`%APPDATA%\TechnoInvestSMC\analytics_v8.sqlite3`

SQLite работает в WAL-режиме. Существующий JSONL execution journal также сохраняется для обратной совместимости и простого аварийного аудита.

## Что записывается
Программа может сохранять:
- signal detection;
- Strategy Genome routing;
- Portfolio Intelligence decisions;
- risk multiplier / base and adjusted budget;
- execution plan/result;
- HARE/Grid/Luiza basket lifecycle;
- broker synchronization events;
- broker-confirmed trade records;
- Shadow/real trade episodes, MAE/MFE and Replay quotes;
- order intents, lost/duplicate detectors and reconciliation issues;
- settings and active-algorithm snapshot/hash for every episode and order intent.

Логирование аналитики является вспомогательной функцией: ошибка telemetry не должна сама по себе ломать торговое исполнение.

## Broker reconciliation
Во вкладке `Journal / Reports` нажмите **Sync broker history** для отчёта. Для полной сверки открытых и закрытых позиций используйте **Shadow & Audit → Полная сверка с брокером**. Программа связывает сделки робота по `customComment` с одной из стратегий:

Во вкладке **Shadow & Audit** можно выбрать даты в UTC, включить фильтр
**Только сделки MARK 2** и нажать **Выгрузить Excel**. Excel использует тот же
период, что диаграммы и таблицы, и содержит отдельные листы REAL/SHADOW,
сигналы/риск, блокировки, заявки, сверку, настройки и алгоритмы.
- SMART_MONEY
- OLD_MONEY
- GRID_MARTINGALE
- HERMAN_RECOVERY
- LUIZA

По умолчанию внешние/manual сделки можно исключить переключателем `robot trades only`.

## Экспорт
Нажмите **Export detailed report** и выберите ZIP.

Содержимое:
- `report.html` — обзор KPI;
- `broker_trades.csv` — trade-level broker data;
- `events.csv` — все локальные события;
- `portfolio_decisions.csv` — flattened решения PIE;
- `signals.csv` — detected signals/market context;
- `executions.csv` — execution audit;
- `recovery_events.csv` — HARE/Grid lifecycle;
- `trade_episodes.csv` — signal → PIE → Shadow/real → result;
- `blocked_signals.csv` — причины PIE BLOCK и контрфактический Shadow;
- `episode_quotes.csv` — сохранённые Bid/Ask для Replay;
- `order_intents.csv` — локальные заявки, состояния и снимки;
- `reconciliation_runs.csv` — сводка каждой полной сверки;
- `reconciliation_issues.csv` — потери, дубликаты и расхождения;
- `event_type_summary.csv` — event frequencies;
- `decision_reason_summary.csv` — recurring decision/block/error reasons;
- `summary_by_strategy.csv` — агрегирование по стратегии;
- `summary_by_symbol.csv` — агрегирование по инструменту;
- `report_manifest.json` — summary для машинного анализа;
- `settings_snapshot.json` — snapshot настроек; поля password/secret/token редактируются;
- `active_algorithms.json` — активные пакеты;
- `README.txt`.

## Метрики
- total closed trades;
- net P/L;
- gross profit / gross loss;
- win rate;
- Profit Factor;
- average trade;
- average win / average loss;
- max closed-P/L drawdown;
- max consecutive losses;
- average duration;
- commission;
- storage/swap;
- breakdown by strategy/symbol;
- Portfolio Intelligence ALLOW/BLOCK counts;
- execution accepted/not-accepted counts.
- Shadow/real MAE, MFE, duration, exit reason and R-multiple;
- expected/fill price and directional slippage;
- reconciliation matched/issues and anomaly types.

### Важные ограничения
`max_closed_pnl_drawdown` строится по кривой **закрытого P/L** и не равен максимальной внутридневной просадке equity во время открытой Grid/HARE-корзины. Для полноценного risk research в следующем этапе имеет смысл сохранять periodic equity snapshots и MAE/MFE каждой корзины.

MAE/MFE реальной сделки накапливаются только пока терминал получает live-котировки. После отключения часть внутрисделочной траектории может отсутствовать. Shadow-результат является контрфактическим измерением, а не гарантией исполнимой цены или прибыли.

## Как использовать отчет для улучшения робота
Хороший цикл исследования:

`Trade -> Log -> Broker reconciliation -> Report -> Analyze failure clusters -> Change one hypothesis -> DEMO forward-test -> Compare`.

Особенно полезно сравнивать:
- Luiza Slow / Neutral / Agressive;
- heuristic vs validated `.tialgo`;
- режимы RANGE/TREND/HIGH_VOL;
- PIE multiplier buckets;
- какие причины BLOCK коррелируют с предотвращенным drawdown;
- MAE/MFE и длительность recovery-baskets;
- разрешённые PIE сигналы против группы PIE_BLOCKED_COUNTERFACTUAL;
- повторяющиеся LOST_ORDER_ACK, LOST_ORDER и POSITION_FIELD_MISMATCH.

Исторические показатели не гарантируют будущий результат.


## v10.4.4 — Account ID

Forensic CSV/Excel экспорт маркирует строки полем `account_id` (`MAIN`, `A2`, `A3`, `A4`). Это позволяет анализировать broker history, signals, executions, episodes, order intents и reconciliation отдельно по торговому счёту.
