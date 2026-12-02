# MARK 2 PRO v10.3.6 — анализ и исправление REAL execution

## Итог

Причина «REAL включён, SHADOW работает, сделок нет» подтверждена в developer/owner v10.3.5.
Проблема находилась **до xAPI tradeTransaction**, а не в отправке ордера.

На заводских настройках:

- `deployment_matrix_enabled = True`;
- `deployment_default_mode = "SHADOW"`;
- `deployment_matrix = {}`;
- `shadow_mode_enabled = True`;
- `autotrade_enabled = False`.

После включения AUTO пользователь мог выполнить START AUTO на REAL, но если ни одна
строка Deployment Matrix не была вручную переведена в `REAL`, функция
`deployment_permission()` возвращала `broker_new_risk_allowed=False`.
В `_process_strategy_actions()` это приводило к выходу **до** вызова торгового
контроллера и `tradeTransaction`.

При типичном factory scope проекта это означало 90 выбранных строк и 0 строк,
разрешающих REAL execution.

## Почему SHADOW продолжал работать

Это ожидаемая архитектура, а не причина блокировки.

`shadow_mode_enabled` используется для forensic/counterfactual наблюдения. Shadow
может создавать audit episode, записывать котировки и считать альтернативный исход,
но у него нет собственного broker command path. Его задача — работать параллельно
с DEMO/REAL и собирать доказательства поведения алгоритма.

Broker execution определяется отдельно:

1. xAPI connection/session state;
2. `autotrade_enabled`;
3. runtime `autotrade_armed` / `real_armed`;
4. выбранный AUTO symbol;
5. Deployment Matrix permission;
6. signal/readiness filters;
7. Portfolio Intelligence;
8. Global Risk Kernel;
9. strategy-specific guards;
10. broker symbol/volume/margin/spread specification;
11. `tradeTransaction` и проверка `tradeTransactionStatus`.

## Исправления v10.3.6

### 1. START AUTO preflight

Перед ARM терминал теперь считает точный selected AUTO scope:

`enabled strategies × AUTO symbols × strategy timeframes`.

Если Deployment Matrix включена и для подключённого счёта разрешено 0 строк,
START AUTO прекращается с явным предупреждением. Состояние `AUTO REAL ARMED` при
полностью SHADOW scope больше не создаётся.

### 2. «Подготовить выбранное к REAL»

В «Настройки → Исполнение сигнала» добавлена отдельная операция, которая переводит
в `REAL` **только выбранный scope**. Весь watchlist глобально не повышается.

Операция не отправляет сделку. После неё всё равно требуются REAL xAPI session,
START AUTO, кодовая фраза и все risk guards.

### 3. Точная сводка Deployment Matrix

UI больше не делает ложный вывод только из `deployment_default_mode=SHADOW`.
Он считает реальные индивидуальные строки и показывает `разрешено X/Y` для DEMO
или REAL.

### 4. Видимый scope при ARM

REAL/DEMO confirmation показывает количество executable rows, а статус ARM содержит
badge `X/Y`. Это позволяет сразу видеть частичное разрешение матрицы.

### 5. Safety-инварианты сохранены

Хотфикс **не**:

- отключает SHADOW;
- отключает PIE;
- отключает Global Risk Kernel;
- меняет hard stops / basket loss caps;
- автоматически переводит весь терминал в REAL;
- повторяет `tradeTransaction` после неоднозначного network failure;
- обходит manual REAL confirmation.

## Проверка торгового пути

Проверены реальные точки отправки broker command:

- directional execution: `trading.py`;
- Grid: `grid_martingale.py`;
- HARE/LUIZA recovery execution: `herman_recovery.py`;
- transport: `xapi_client.py`.

`xapi_client.trade_transaction()` отправляет `tradeTransaction`, получает `order`,
после чего проверяется `tradeTransactionStatus`; accepted status = `3`.
Проблема v10.3.5 происходила раньше этой точки.

## Автотесты

Исходная developer v10.3.5:

- compileall: PASS;
- 144/144 tests: PASS.

Developer hotfix v10.3.6:

- compileall: PASS;
- 150/150 tests: PASS;
- +6 regression tests по REAL/SHADOW hotfix.

Новые тесты подтверждают:

1. default SHADOW scope не разрешает REAL;
2. REAL preparation меняет только выбранный scope;
3. DEMO и REAL permission остаются различными;
4. START AUTO отказывается создавать ложный REAL ARM при 0 REAL rows;
5. REAL ARM допускается после явного REAL permission;
6. UI содержит явный REAL preparation path и preflight.

## Что ещё может легитимно остановить сделку после исправления

Если после подготовки REAL сигнал есть, но сделка не открылась, нужно смотреть
Execution Readiness / Events. Нормальные блокирующие причины включают:

- reconnect/degraded xAPI state;
- инструмент не входит в AUTO symbols;
- конкретный strategy/symbol/TF row не REAL;
- history/quality/RR/news/spread filter;
- PIE BLOCK;
- Global Risk BLOCK/FREEZE/daily-loss/currency concentration;
- open-position / per-symbol / daily-trade cap;
- margin or volume floor/specification;
- duplicate signal;
- strategy-specific Grid/HARE/LUIZA guard.

Это защитные условия, и v10.3.6 их намеренно сохраняет.

## Рекомендуемая smoke-проверка перед REAL

1. Собрать v10.3.6 на Windows.
2. Запустить `CHECK_V10.bat`.
3. Проверить выбранную стратегию/инструмент на DEMO.
4. Убедиться, что DEMO показывает executable rows > 0.
5. После подтверждения поведения переключить **только нужный scope** через
   «Подготовить выбранное к REAL».
6. Подключиться к REAL и убедиться, что UI показывает `REAL: X/Y`, X > 0.
7. Выполнить START AUTO + кодовую фразу.
8. Для первого реального запуска использовать минимально допустимый объём и
   проверить `Events`, Execution Readiness и broker history.
