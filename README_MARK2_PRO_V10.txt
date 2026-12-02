MARK 2 PRO v10.3.6 — REAL EXECUTION / DEPLOYMENT MATRIX HOTFIX
+ WEEKEND / HTTP 503 RECONNECT HOTFIX
by from Herman Batts

ЧТО ИСПРАВЛЕНО В 10.3.6
- Устранено ложное состояние, когда START AUTO мог показывать AUTO REAL ARMED,
  но все выбранные строки Deployment Matrix оставались SHADOW и broker order
  никогда не доходил до tradeTransaction.
- START AUTO теперь проверяет точный выбранный AUTO scope до ARM. Если для
  подключенного счёта разрешено 0 строк, ARM блокируется с понятной причиной.
- Добавлена кнопка «Подготовить выбранное к REAL». Она переводит в REAL только
  выбранные стратегии × AUTO-инструменты × настроенные для них таймфреймы.
- Экран исполнения показывает фактическое количество разрешённых строк матрицы,
  а не делает вывод только по deployment_default_mode.
- SHADOW НЕ отключён: он остаётся параллельным forensic-аудитом и не имеет права
  отправлять/изменять broker orders.

QUICK START — DEMO
1. Распакуйте архив в новую папку и запустите CHECK_V10.bat.
2. На Windows соберите приложение через BUILD_WINDOWS.bat.
3. Откройте «Настройки → Исполнение сигнала».
4. Выберите стратегии и инструменты AUTO.
5. Нажмите «Подготовить выбранное к DEMO».
6. Подключитесь к xAPI DEMO.
7. Отдельно нажмите START AUTO.

QUICK START — REAL
1. Сначала подтвердите работу стратегии и параметров на DEMO.
2. Откройте «Настройки → Исполнение сигнала».
3. Выберите только те стратегии и инструменты, которым хотите разрешить REAL.
4. Нажмите «Подготовить выбранное к REAL» и подтвердите изменение матрицы.
5. Подключитесь к xAPI REAL.
6. Нажмите START AUTO и введите требуемую кодовую фразу.
7. Перед ARM проверьте строку Deployment Matrix: X/Y выбранных строк должны
   разрешать REAL. Если X=0, v10.3.6 не даст создать ложный REAL ARM.

ВАЖНО ПРО SHADOW
- shadow_mode_enabled=True означает параллельный аудит и counterfactual tracking.
- Это не переключатель broker execution.
- Реальную заявку разрешает Deployment Matrix (REAL) вместе с REAL-сессией,
  START AUTO/real_armed, signal/readiness, PIE, Global Risk и broker guards.
- Поэтому SHADOW может и должен продолжать работать одновременно с REAL.

ПОЧЕМУ СИГНАЛ 100% МОЖЕТ НЕ СТАТЬ СДЕЛКОЙ
Quality оценивает setup. Исполнение дополнительно требует:
- подключённую xAPI-сессию без reconnect/degraded state;
- включённый модуль AUTO и ручной START AUTO;
- выбранные стратегию, инструмент и таймфрейм;
- подходящий режим Deployment Matrix;
- прохождение RR/history/news/spread;
- разрешения Portfolio Intelligence и Global Risk Kernel;
- прохождение лимитов позиции, маржи, объёма и broker specification;
- отсутствие duplicate-signal guard для уже обработанного сигнала.

ГДЕ УВИДЕТЬ ПРИЧИНУ
- В «Исполнение сигнала» отображается точный scope матрицы разрешено/всего.
- На карточке текущего сигнала отображается execution readiness.
- Полный список проверок находится во всплывающей подсказке карточки.
- Блокировки записываются в Events и forensic/audit журнал.

ЕСЛИ XAPI ВОЗВРАЩАЕТ HTTP 503
- Терминал переходит в RECONNECTING и блокирует новые broker-команды.
- Повторные подключения: backoff 5–300 секунд.
- После восстановления выполняются account/margin probe и reconciliation.
- Ранее включённый AUTO продолжится только после сверки.
- Неоднозначная tradeTransaction никогда не воспроизводится автоматически.

ВАЖНО
- Сохранение настроек всегда разоружает AUTO.
- «Подготовить выбранное к DEMO» никогда не разрешает REAL.
- «Подготовить выбранное к REAL» не отправляет сделку само по себе.
- REAL требует REAL-сессию, REAL в матрице, START AUTO и отдельное подтверждение.
- PIE/GRK и остальные risk/broker guards в хотфиксе не обходятся и не ослаблены.

VALIDATION
- 150/150 автоматических тестов PASS.
- Python compileall PASS.
- 6 новых регрессионных тестов покрывают REAL/SHADOW deployment hotfix.
- 10-минутная connected-runtime симуляция PASS.
- Сценарий HTTP 503 → backoff → reconciliation → resume PASS.
- Стабильная v10.3.4 и исходный архив v10.3.5 не перезаписаны.

Crash log: %APPDATA%\TechnoInvestSMC\MARK2_PRO_v10_crash.log
Analytics DB: %APPDATA%\TechnoInvestSMC\analytics_v8.sqlite3
