# MARK 2 PRO v10.4.2 — Fast-Close Reconciliation Hotfix

## Причина блокировки 15.09.2026

В реальном отчёте был один CRITICAL `LOST_ORDER` по `US500 / OLD_MONEY`:

- local acknowledgement order: `461392845`;
- фактическая broker position: `461392846`;
- closed-history order: `152914355`;
- close order2: `461392847`;
- объём: `0.05`;
- направление: `SHORT`;
- customComment: `TI-V9 OLD M5 SHORT Q90`.

Сделка открылась и закрылась примерно за 61 секунду. До первого reconciliation MARK не успел увидеть её в `getTrades(openedOnly=True)` и поэтому не сохранил `broker_position`. После закрытия xAPI history уже не содержала первоначальный acknowledgement-order `461392845`. ID-only reconciliation ошибочно объявляла реально существовавшую сделку `LOST_ORDER`, а Global Risk Kernel корректно блокировал новый риск из-за CRITICAL anomaly.

## Исправление

Если точного совпадения по `broker_order / broker_position` нет, reconciliation выполняет дополнительное **только уникальное и строгое** сопоставление по:

- symbol;
- side;
- volume;
- strategy, восстановленной из `customComment`;
- prefix `expected_comment`;
- времени открытия в окне ±120 секунд от local intent.

Fallback применяется только если найден ровно один кандидат. При 0 или >1 кандидатах MARK не угадывает и сохраняет fail-closed поведение.

После успешного fallback-match MARK сохраняет найденный `broker_position` и переводит intent в `OPEN/CLOSED` как обычно. Использованная broker-запись больше не помечается `UNTRACKED_BROKER_TRADE` в том же reconciliation run.

## Что не изменено

Торговая математика, сигналы, MTF, SMC, Old Money, Grid, HARE, LUIZA, PIE, GRK, sizing, Deployment Matrix, history-filter controls и Multi-Account routing не изменялись.

## Ожидаемый результат для присланного отчёта

После запуска v10.4.2 и `Shadow & Audit → Полная сверка с брокером` запись US500 должна сопоставиться с position `461392846`, а новый reconciliation run должен иметь `critical = 0`, если других новых критических аномалий нет. Старые `UNTRACKED_BROKER_TRADE` могут оставаться как HIGH-диагностика и сами по себе GRK не блокируют.
