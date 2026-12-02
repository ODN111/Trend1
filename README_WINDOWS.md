# MARK 2 PRO v10.4.4 ALWAYS-ON STABILITY RC

## 24/7 Always-On xAPI Supervisor

by from Herman Batts

MARK 2 PRO — Windows-терминал на PySide6/Qt для рыночного анализа, нескольких
торговых стратегий, контролируемого исполнения и forensic-аудита рядом с xStation
/ X Open Hub. В v10.4.4 соединение переведено на режим 24/7 Always-On Supervisor:
закрытый рынок, выходные, HTTP 503, timeout/reset/refused connection и временное
обслуживание шлюза не требуют ручного переподключения. MARK блокирует только
новый риск, сохраняет runtime ARM, бесконечно переподключается с bounded backoff
и снимает DEGRADED только после account/margin probe + broker reconciliation.
Прозрачная диагностика исполнения сигнала, отдельная трёхколоночная страница
execution-фильтров и типизированные настройки сохранены.
Shadow & Audit с периодом, broker history и Excel-отчётом сохранён. Русский
интерфейс, темы, простой режим, матрица запуска и Global Risk Kernel сохранены.

## Сборка на Windows

Требования: Windows 10/11 x64, интернет для первой установки Python-зависимостей.

1. Распакуйте ZIP в новую папку.
2. Запустите CHECK_V10.bat.
3. Запустите BUILD_WINDOWS.bat.
4. Готовый файл: dist\Mark2PRO\Mark2PRO.exe.

Дополнительно:

- BUILD_ONEFILE.bat — portable EXE;
- BUILD_INSTALLER.bat — установщик после основной сборки;
- RUN_SOURCE.bat — запуск из исходников;
- RUN_DIAGNOSTIC.bat — диагностический запуск с crash log;
- OPEN_CRASH_LOG.bat — открыть журнал аварий.

BUILD_WINDOWS.bat создаёт изолированное окружение, устанавливает зависимости,
собирает основной Qt-терминал, Research Lab и Tick Downloader.

## Первый запуск

1. Запустите приложение.
2. Введите xAPI user ID и password.
3. Выберите DEMO.
4. Подключитесь и убедитесь, что account/margin и символы загружены.
5. Оставьте AUTO выключенным.
6. Откройте Strategy Control: после миграции новые строки безопасно начинаются с SHADOW.
7. Откройте Shadow & Audit и убедитесь, что Shadow Mode включён.
8. Для DEMO откройте `Настройки → Исполнение сигнала`, выберите стратегии и
   инструменты, нажмите `Подготовить выбранное к DEMO`, затем отдельно START AUTO.

В `Настройки → Простой режим` выберите стратегии галочками и режим объёма.
Минимальный лот в динамическом режиме является порогом допуска: если безопасный
расчёт ниже него, сделка блокируется. В фиксированном режиме он становится
базовым объёмом для направленных стратегий, Grid и HARE. Luiza использует свои
отдельные настройки объёма. Темы и ширина меню находятся в разделе `Интерфейс`.

На карточке сигнала теперь отдельно показано, готов ли он к исполнению. Quality
100% не обходит AUTO/ARM, матрицу, RR/history, news/spread, PIE, GRK, лимиты
позиций и broker guards. При блокировке терминал показывает конкретную причину.

Логин и пароль не сохраняются. После каждого запуска AUTO и REAL разоружены.

## Закрытый рынок, выходные и временная недоступность xAPI

MARK 2 PRO v10.4.4 рассчитан на постоянную работу на VPS. Закрытый рынок ночью,
выходные, `503 Service Temporarily Unavailable`, timeout, reset/refused connection
или временное обслуживание шлюза считаются operational outage, а не поводом
останавливать терминал.

- статус меняется на `XAPI WAITING / RECONNECTING`;
- новые заявки и новые recovery-уровни fail-closed блокируются на время outage;
- ранее подтверждённый runtime AUTO/REAL ARM сохраняется в памяти процесса;
- reconnect идёт бесконечно с задержками `5, 10, 20, 40, 60, 120, 180, 300` сек.,
  затем с ограниченной максимальной паузой (по умолчанию 300 сек.);
- после возврата шлюза MARK заново подтверждает авторизацию, запрашивает account и
  margin, затем выполняет broker reconciliation;
- только после успешной сверки состояние возвращается в `CONNECTED` и новый риск
  снова допускается;
- MAIN и A2–A4 восстанавливаются независимо друг от друга;
- временные ошибки не показывают повторяющиеся модальные окна;
- `tradeTransaction` после неоднозначного transport failure никогда не
  воспроизводится автоматически, чтобы не создать дубликат позиции;
- ручной `Disconnect` явно прекращает supervision выбранного счёта.

Ошибки, требующие вмешательства оператора (например, неверные credentials или
ошибка TLS/certificate verification), не маскируются бесконечным reconnect. Для
MAIN терминал останавливает автоматическое восстановление и просит исправить
причину.

Важно: credentials не записываются на диск. Always-On работает через закрытие
рынка/выходные, пока процесс MARK продолжает работать. После полного перезапуска
приложения/VPS логин и пароль необходимо ввести заново, а AUTO заново ARM-нуть.

Подробно: `XAPI_RECONNECT_GUIDE_RU.md` и `ALWAYS_ON_STABILITY_RU.md`.

## Что есть в терминале

- Smart Money и Old Money directional-стратегии;
- Grid Martingale с жёсткими ограничителями;
- Herman Adaptive Recovery Engine (HARE);
- самостоятельная стратегия Luiza;
- Portfolio Intelligence Engine (PIE);
- Strategy Deployment Matrix OFF/SHADOW/DEMO/REAL;
- Global Risk Kernel ALLOW/REDUCE/BLOCK и ручной FREEZE;
- Strategy Genome и декларативные пакеты .tialgo;
- M5, M15, M30, H1, H4, D1 отдельно для каждой стратегии;
- Research Lab, optimizer и Tick Downloader;
- Journal / Reports;
- Shadow Mode, Episode Replay и MARK 2 ↔ broker reconciliation.

## Shadow Mode

Shadow получает реальные Bid/Ask и те же сигналы, но не может вызвать broker
trade command. Он работает даже при AUTO OFF и сохраняет:

- сигнал, quality, market regime, entry/SL/TP;
- deployment mode, решение и причину PIE/GRK;
- виртуальный вход/выход, MAE/MFE, длительность, P/L и R;
- реальную заявку, fill, slippage и результат после broker reconciliation;
- снимки настроек и активных алгоритмов.

При включённом shadow_include_blocked блокированные PIE сигналы исследуются в
отдельной группе PIE_BLOCKED_COUNTERFACTUAL.

В v10.3.6 диаграммы разделены на `REAL` и `SHADOW`. REAL строится по закрытой
истории сделок MARK 2 у брокера и включает commission/storage; Shadow показывает
результат виртуальных эпизодов в R. Нажатие `Полная сверка с брокером` загружает
историю и обновляет диаграммы. Участвующие REAL-строки видны в таблице
`Закрытые сделки брокера`; совпадающие episode/broker записи не дублируются.

Над диаграммами задаётся период UTC `с / по`. Дата `по` включается целиком.
Галочка `Только сделки MARK 2` оставляет в REAL только сделки с метками терминала;
без галочки после полной сверки показывается вся история брокера. Кнопка
`Выгрузить Excel` создаёт книгу со сводкой, REAL/SHADOW, решениями риска,
блокировками, заявками, сверкой, настройками и версиями алгоритмов.

Подробно: SHADOW_AUDIT_GUIDE_RU.md.

## Сверка заявок и позиций

Кнопка Полная сверка с брокером сравнивает локальные order intents с открытыми
позициями и закрытой историей MARK 2. Автоматическая сверка запускается
периодически во время подключённой сессии.

Критические статусы:

- LOST_ORDER_ACK — записано намерение, но нет ответа брокера;
- LOST_ORDER — принятый номер не найден у брокера;
- DUPLICATE_LOCAL_INTENT — повтор локального idempotency key;
- DUPLICATE_BROKER_ORDER / POSITION_SIGNATURE — дубликат у брокера;
- UNTRACKED_BROKER_POSITION — позиция MARK 2 без локальной заявки;
- POSITION_FIELD_MISMATCH — не совпали symbol, side или volume.

При LOST_ORDER_ACK не отправляйте заявку повторно до ручной проверки xStation.
Сверка является диагностической и сама не открывает/закрывает позиции.

## Journal / Reports

Постоянная база:

%APPDATA%\TechnoInvestSMC\analytics_v8.sqlite3

Подробный ZIP-отчёт содержит:

- report.html;
- broker_trades.csv;
- global_risk_decisions.csv и global_risk_blocks.csv;
- events.csv, signals.csv, executions.csv, recovery_events.csv;
- trade_episodes.csv и blocked_signals.csv;
- episode_quotes.csv;
- order_intents.csv;
- reconciliation_runs.csv и reconciliation_issues.csv;
- settings_snapshot.json и active_algorithms.json;
- report_manifest.json.

Секретные поля в снимках заменяются на REDACTED.

## Luiza

Luiza имеет отдельную стратегию LUIZA и брокерский префикс TI-LUIZA10.
По умолчанию каждые полные 100 единиц equity дают 0.01 lot:

- 100 → 0.01;
- 500 → 0.05;
- 1000 → 0.10.

Источник капитала, единица депозита, lot на единицу, entry-модель, шаг, rollback,
прогрессия, уровни и hard caps настраиваются отдельно. Значение 0.01/100
агрессивное; используйте минимальный DEMO-риск.

## Таймфреймы и инструменты

Каждая стратегия имеет независимый выбор M5/M15/M30/H1/H4/D1. Directional
стратегии могут действовать по нескольким выбранным TF. Grid/HARE/Luiza анализируют
все выбранные TF, но используют один сильнейший seed на инструмент для одной
логической корзины.

В стандартном списке есть EURUSD, GBPUSD, USDJPY, AUDUSD, NZDUSD, USDCHF,
USDCAD, GOLD, US500, US100, DE40 и OIL. Брокерские suffix-имена разрешаются
существующим symbol lookup.

## Strategy Control и безопасность REAL

Матрица `стратегия × инструмент × TF` задаёт потолок: OFF запрещает новый
эпизод, SHADOW разрешает только виртуальный, DEMO — Shadow/DEMO, REAL —
Shadow/DEMO/REAL. Переход вниз не прекращает защитное сопровождение уже открытой
recovery-корзины. Сохранение матрицы разоружает AUTO.

В v10.3.6 исправлен ложный REAL ARM при полностью SHADOW scope. START AUTO
проверяет точный выбранный scope и откажется ARM, если для подключённого счёта
разрешено 0 строк. В «Настройки → Исполнение сигнала» есть отдельная кнопка
«Подготовить выбранное к REAL», которая повышает только выбранные стратегии ×
AUTO-инструменты × их TF. Shadow при этом остаётся параллельным audit-контуром.

GRK учитывает daily/weekly/session loss, drawdown, открытый риск до SL, позиции
без SL, общий lot, валютную экспозицию, margin, серию убытков и CRITICAL-аномалии
сверки. FREEZE блокирует новый риск, но не отправляет торговых команд и не
закрывает позиции.

PIE может только ALLOW, REDUCE или BLOCK новый риск; увеличить установленный
пользователем риск он не может. Действуют hard cap портфеля, max lot/levels,
margin, spread, news, basket-loss и hard-stop ограничения.

REAL требует явного подтверждения в текущей сессии. Смена режима, стратегии,
профиля или важных настроек разоружает AUTO.

## Проверка и ограничения

В релизе прошло 150/150 автоматических тестов, включая 6 новых REAL/SHADOW regression tests, ускоренную 10-минутную
подключённую сессию и полный сценарий повторяющегося HTTP 503 с восстановлением.
Финальная Windows-сборка и
фактические xAPI permissions,
symbol suffixes, stopsLevel, execution, spread/slippage и server rejects должны
быть проверены на DEMO у брокера.

Shadow, backtest, OOS и Research Lab не гарантируют будущую прибыль.

## Основные файлы

- main.py — запуск Qt;
- pro_ui.py — интерфейс;
- headless_controller.py — безоконный адаптер состояния;
- app.py — orchestration;
- audit_engine.py — Shadow, эпизоды, заявки и reconciliation;
- analytics_log.py — SQLite и подробный отчёт;
- portfolio_intelligence.py — PIE;
- deployment_policy.py — потолок OFF/SHADOW/DEMO/REAL;
- execution_readiness.py — причины допуска/блокировки исполнения;
- global_risk.py — account-wide Global Risk Kernel;
- luiza_strategy.py — Luiza;
- herman_recovery.py — HARE;
- grid_martingale.py — Grid;
- trading.py — directional execution;
- xapi_client.py — xAPI;
- CPP_MIGRATION_ROADMAP.md — план перехода ядра на C++.

Полное руководство: MARK2_PRO_USER_MANUAL_RU.md. Матрица и GRK:
STRATEGY_CONTROL_GUIDE_RU.md.

## v10.3.10 Reconciliation Hotfix

Версия построена от стабильной v10.3.7 и не использует market-data cache 10.3.8/10.3.9.
Исправлено ложное `GLOBAL_RISK_BLOCK`, когда закрытая xAPI-сделка имела другой
history `order`, но тот же `position`. После первого запуска выполните вручную
`Shadow & Audit -> Полная сверка с брокером` и убедитесь, что CRITICAL anomalies
`LOST_ORDER` / `DUPLICATE_LOCAL_INTENT` исчезли.

## v10.4.1 Multi-Account Alpha

MARK может держать MAIN и до трех дополнительных xAPI-счетов A2–A4 одновременно.
Откройте кнопку `ACCOUNTS` в верхней панели. Каждый follower имеет отдельную
xAPI-сессию, PIE, GRK, TradeJournal, forensic SQLite и reconciliation. Credentials
не сохраняются. Risk multiplier follower-счета ограничен 5–100% и не может
увеличить базовый риск.

В Alpha market-data и стратегия рассчитываются один раз на MAIN и затем signal
маршрутизируется по дополнительным счетам. Broker quote/specification, volume,
margin, open positions, PIE, GRK и order execution проверяются отдельно на каждом
счете. Подробности и ограничения: `MULTI_ACCOUNT_GUIDE_RU.md`.

## v10.4.1 Signal Control Hotfix

В `Настройки → Исполнение сигнала` добавлен блок `Быстрые переключатели`:

- системные уведомления;
- уведомления по торговым сигналам;
- звук уведомлений;
- блокировка сделок по historical hit-rate.

Если historical gate выключен, статистика historical hit-rate продолжает рассчитываться и отображаться, но не блокирует Smart Money / Old Money. Остальные execution/risk guards продолжают работать.

Ветка v10.4.1 не содержит market-data cache / incremental refresh из экспериментальных v10.3.8–v10.3.9; используется стабильный прямой xAPI market-data path.


## v10.4.2 Fast-Close Reconciliation Hotfix

Исправляет ложный `LOST_ORDER`, когда сделка успевает открыться и закрыться до первой сверки и xAPI closed history уже не содержит acknowledgement-order. Используется только уникальное строгое signature-сопоставление; неоднозначность остаётся fail-closed. Подробности: `FAST_CLOSE_RECONCILIATION_HOTFIX_RU.md`.


## v10.4.4 Always-On Stability RC

- постоянный supervisor для MAIN и A2–A4;
- weekend/night/503/timeout больше не требуют ручного Connect;
- runtime ARM сохраняется при временной недоступности;
- account/margin + reconciliation являются обязательным recovery barrier;
- неизвестные post-auth broker maintenance ошибки остаются fail-closed и
  повторяются позже вместо ежедневного disarm/rebuild;
- временные ошибки не создают modal-dialog loop;
- ручной Disconnect остаётся явным операторским stop;
- market-data cache из экспериментальных v10.3.8/v10.3.9 в этой ветке отсутствует.
