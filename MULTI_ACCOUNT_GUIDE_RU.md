# MARK 2 PRO v10.4.4 — Multi-Account + Always-On Supervisor

## Назначение

MARK 2 PRO v10.4.4 позволяет одновременно держать до четырех торговых счетов:

- `MAIN` — основной счет и источник market-data/анализа;
- `A2`, `A3`, `A4` — независимые дополнительные xAPI-сессии.

Сигнал рассчитывается один раз на данных MAIN, после чего каждый дополнительный
счет независимо проходит собственные broker quote/specification, Portfolio
Intelligence, Global Risk Kernel, sizing, execution и reconciliation.

## Что независимо для каждого A2–A4

- xAPI WebSocket/login session;
- DEMO/REAL mode;
- START/STOP AUTO runtime ARM;
- список стратегий;
- список AUTO-инструментов;
- account-level execution ceiling `OFF / DEMO / REAL`;
- reduction-only risk multiplier 5–100%;
- текущие позиции, margin/equity и broker guards;
- Portfolio Intelligence Engine;
- Global Risk Kernel;
- directional/Grid/HARE/LUIZA execution controllers;
- TradeJournal;
- SQLite forensic/audit database;
- broker reconciliation.

Пароль и User ID не записываются в settings. Они существуют только в памяти
текущего процесса и передаются XApiClient для восстановления этой сессии.

## Что в Alpha пока общее

- рыночные свечи и Strategy/MTF analysis приходят от MAIN;
- параметры самой математики стратегий общие;
- strategy timeframes общие для одного strategy ID;
- Shadow dashboard MAIN не объединяет статистику A2–A4 в одну диаграмму;
- нет account-wide редактора `strategy × symbol × TF` для каждого follower — у
  A2–A4 используется отдельный account-level execution ceiling плюс списки
  стратегий/символов;
- нет Global Multi-Account Risk поверх суммы всех счетов;
- нет master-copy режима по уже исполненной позиции: follower получает тот же
  исходный signal и проходит свои независимые проверки.

Это сознательные ограничения Alpha. Они позволяют проверить multi-session и
multi-execution без переписывания стабильного trading core.

## Как открыть

В верхней панели нажмите `ACCOUNTS`.

Для каждого A2–A4 задаются:

1. название;
2. DEMO/REAL;
3. xAPI URL;
4. User ID и пароль;
5. execution ceiling;
6. risk multiplier;
7. AUTO-инструменты;
8. стратегии.

Нажмите `Подключить`. После успешного login пароль очищается из поля.

## ARM

Подключение счета не запускает торговлю.

Для DEMO нажмите `START AUTO` и подтвердите диалог.

Для REAL требуется отдельная фраза:

- A2: `A2 REAL`;
- A3: `A3 REAL`;
- A4: `A4 REAL`.

После этого дополнительно требуется подтверждение REAL AUTO.

`STOP AUTO` относится только к выбранному дополнительному счету и не разоружает
MAIN или другие follower accounts.

## Risk multiplier

Multiplier ограничен диапазоном 5–100% и может только уменьшать базовые настройки.
Он не может повысить риск выше настроек MAIN.

Масштабируются базовые параметры риска/объема, включая portfolio risk,
directional risk, fixed lot и стартовые объемы recovery/Luiza. Все hard caps,
PIE/GRK и broker limits остаются сверху.

## 24/7 восстановление A2–A4

Каждый follower A2–A4 имеет независимый reconnect state. При weekend/market
closed/503/timeout счёт переходит в `WAITING / RECONNECTING`, сохраняет runtime
ARM в памяти и запрещает новый execution до восстановления. Supervisor повторяет
проверку бесконечно с bounded backoff.

Счёт считается восстановленным только после успешных account/margin запросов и
собственной broker reconciliation. Ошибка одного follower не приостанавливает
другие аккаунты. Ручной `Disconnect` удаляет context и останавливает его retries.


## Reconciliation

У каждого дополнительного счета отдельная кнопка `Сверка`.

Forensic данные записываются раздельно в `%APPDATA%\TechnoInvestSMC\multi_accounts`.
Имя базы строится по одностороннему fingerprint URL + User ID; сам User ID в имя
файла не записывается.

Перед REAL обязательно выполните reconciliation каждого account отдельно.

## Требования к MAIN

В Alpha MAIN является market-data leader. Поэтому:

- MAIN должен быть подключен;
- мониторинг MARK должен работать;
- MAIN-провайдер должен иметь инструменты, выбранные A2–A4;
- рекомендуется использовать одного xAPI-провайдера или счета с совместимыми
  котировками/контрактными спецификациями.

Follower получает собственную текущую Bid/Ask и broker specification перед ордером.
Если котировки отличаются настолько, что SL/TP или live RR становятся невалидными,
его сделка будет отдельно заблокирована — MAIN при этом не блокируется.

## Первый приемочный тест

1. MAIN DEMO + A2 DEMO.
2. На A2 выбрать одну directional strategy и один symbol.
3. Risk multiplier 25–50%.
4. Execution ceiling `DEMO`.
5. Подключить A2 и нажать START AUTO.
6. Убедиться, что MAIN и A2 показывают независимые account states.
7. Дождаться одного сигнала или использовать обычный DEMO acceptance flow.
8. Проверить, что A2 проходит собственные PIE/GRK/broker checks.
9. Выполнить `Сверка` A2.
10. Только после этого подключать второй follower или тестировать REAL.

## Следующая версия

После подтверждения Alpha следующая архитектурная итерация должна добавить:

- независимую Deployment Matrix для каждого account;
- Global Multi-Account Risk / consolidated exposure;
- общую Account Portfolio dashboard;
- broker/account ID во всех unified event records;
- optional Master/Hybrid routing policies;
- account-specific strategy parameter overlays;
- независимый market-data adapter, чтобы MAIN не был единственной точкой данных.
