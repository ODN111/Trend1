# MARK 2 PRO v10.3.10 — Reconciliation Hotfix

## Что показал реальный отчёт 14.09.2026

Терминал не был без сигналов. В журнале есть свежие `SIGNAL DETECTED` вплоть до
09:10 UTC, включая OLD_MONEY по DE40/OIL/USDCHF и GRID_MARTINGALE по USDCAD.
Новый риск блокировал Global Risk Kernel по причине CRITICAL reconciliation anomalies.

В локальной базе были два GRID intent по USDJPY:

- acknowledgement order `460560276`, position `460560277`;
- acknowledgement order `460564351`, position `460564352`.

В закрытой истории xAPI те же позиции присутствовали как:

- broker history order `152577760`, position `460560277`, order2 `460560279`;
- broker history order `152580169`, position `460564352`, order2 `460570786`.

Старая reconciliation-логика искала историю только по `broker_order`. Поэтому
закрытые сделки не находились, intent оставались `OPEN`, формировались ложные
`LOST_ORDER` и затем `DUPLICATE_LOCAL_INTENT`. Global Risk Kernel по настройке
`global_risk_freeze_on_critical_anomaly=true` корректно блокировал новый риск,
но сам CRITICAL был ложным.

## Исправление

Reconciliation теперь связывает intent с брокером по объединению известных ID:

`broker_order + broker_position` ↔ `order + order2 + position`.

Это соответствует фактическому поведению xAPI, где acknowledgement order и
order number в закрытой истории могут отличаться, тогда как position сохраняет
связь сделки.

Дополнительно:

- `broker_position` учитывается при поиске linked open positions;
- `broker_position` учитывается при определении tracked broker trades;
- `CLOSED` intents больше не считаются активными дублями;
- duplicate check выполняется после broker matching, поэтому старая база с
  ложными OPEN intents исправляется в одном reconciliation run;
- настоящий одновременный duplicate PLANNED/ACCEPTED/OPEN по-прежнему CRITICAL.

## Проверка на данных пользовательского отчёта

Экспортированные `order_intents.csv` и `broker_trades.csv` были воспроизведены
через исправленный reconciliation engine:

- local intents: 2;
- matched: 2;
- оба intent переведены в CLOSED;
- CRITICAL: 0;
- LOST_ORDER: 0;
- DUPLICATE_LOCAL_INTENT: 0.

Старые broker trades без локальных intent остаются `HIGH UNTRACKED_BROKER_TRADE`.
Это ожидаемо для истории, созданной до текущего forensic journal, и само по себе
не блокирует Global Risk Kernel: freeze применяется только к CRITICAL anomalies.

## Что не менялось

v10.3.10 построена от стабильной v10.3.7. В неё не включён market-data cache из
v10.3.8/v10.3.9. Не изменены:

- Smart Money;
- Old Money;
- Grid Martingale;
- HARE;
- Luiza;
- MTF engine;
- Portfolio Intelligence;
- Global Risk limits/decision logic;
- sizing;
- Deployment Policy;
- Execution Readiness;
- broker order execution.

После установки необходимо выполнить `Shadow & Audit -> Полная сверка с брокером`.
Ожидаемый результат для двух старых USDJPY intent: они должны стать CLOSED, а
ложные CRITICAL `LOST_ORDER`/`DUPLICATE_LOCAL_INTENT` исчезнуть. После этого GRK
может разрешить новый риск, если остальные реальные risk guards также проходят.
