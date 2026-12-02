# MARK 2 PRO v10.3.6 — Strategy Control и Global Risk Kernel

**by from Herman Batts**

`Strategy Control` разделяет исследование, виртуальное наблюдение, DEMO и REAL
для каждой комбинации `стратегия × инструмент × TF`.

## Режимы

- `OFF` — нет нового Shadow/Real эпизода и нового риска;
- `SHADOW` — виртуальный эпизод на live-котировках;
- `DEMO` — Shadow плюс broker execution только на DEMO;
- `REAL` — Shadow плюс execution на DEMO или REAL.

Режим не обходит подключение, ARM, PIE, GRK, strategy guards или broker rules.
Отсутствующая строка после миграции получает безопасный default `SHADOW`.

## Работа с матрицей

1. Отфильтруйте стратегию, инструмент и TF.
2. Выберите режим и нажмите `Назначить выбранным`.
3. Проверьте строки.
4. Нажмите `Сохранить матрицу`.
5. AUTO будет разоружён — это штатная защита.

Понижение режима запрещает новый риск, но не лишает recovery-контроллер
возможности сопровождать уже существующую корзину.

## Global Risk Kernel

GRK принимает account-wide решение `ALLOW`, `REDUCE` или `BLOCK`. Он не содержит
broker execution calls и не может открыть, изменить или закрыть позицию.

Итоговый риск определяется более строгим результатом PIE и GRK. `REDUCE`
масштабирует directional fixed/risk sizing и recovery/deposit sizing. `BLOCK`
устанавливает запрет нового риска.

Проверки: daily/weekly/session loss, drawdown, open risk до SL, missing SL,
total volume, currency exposure, margin, серия убытков/cooldown и CRITICAL
reconciliation anomalies.

## FREEZE

`FREEZE NEW RISK`:

- немедленно блокирует новые входы/уровни;
- разоружает AUTO;
- не закрывает существующие позиции;
- не отправляет broker commands;
- сохраняется в настройках до ручного снятия.

После снятия FREEZE AUTO остаётся OFF и требует нового ARM.

## Журнал

Для каждого эпизода сохраняются deployment mode, решение/причина GRK, метрики,
множитель GRK и combined multiplier. В подробном ZIP-отчёте:

- `global_risk_decisions.csv`;
- `global_risk_blocks.csv`;
- `trade_episodes.csv`;
- `report_manifest.json`.

Проверяйте блокировки и сверку перед повышением строки `SHADOW → DEMO → REAL`.


## v10.4.4 — серии убытков по эпизодам

Серия убытков больше не считается по сырым строкам broker history. Для SMART_MONEY/OLD_MONEY один directional trade = один episode. Для GRID/HARE/LUIZA перекрывающиеся L0/L1/L2 одной корзины суммируются в один basket outcome.

`global_risk_consecutive_loss_limit` теперь замораживает только текущую стратегию. Общий account-wide streak имеет отдельный `global_risk_account_consecutive_loss_limit` и по умолчанию выключен (`0`). Дневной/недельный/session loss, drawdown, margin, open risk, FREEZE и CRITICAL reconciliation остаются общими для счёта.
