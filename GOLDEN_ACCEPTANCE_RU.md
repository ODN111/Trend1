# MARK 2 PRO v10.3.7 — Golden Acceptance

## Цель
Доказать полный путь исполнения на целевом Windows-компьютере и у фактического
брокера, а не только в unit/mock-тестах.

## A. Локальная проверка
1. Распаковать релиз в новую папку.
2. Запустить `CHECK_V10.bat`.
3. Требование: все тесты PASS.
4. Собрать `BUILD_WINDOWS.bat`.
5. Запустить терминал и проверить отсутствие crash log при старте.

## B. DEMO — обязательная приемка
1. Подключить DEMO к правильному xAPI provider URL.
2. AUTO оставить OFF; убедиться, что Account/Equity/Free Margin/Symbols читаются.
3. Выбрать ровно одну стратегию, один символ и один TF для smoke-test.
4. В `Strategy Control`/Execution settings выполнить `Подготовить выбранное к DEMO`.
5. Убедиться, что executable rows > 0.
6. Включить `START AUTO`.
7. Дождаться валидного сигнала либо использовать штатный тестовый сценарий, если он
   доступен без изменения торговой логики.
8. Для первой заявки использовать минимально допустимый брокером объем.
9. Проверить цепочку Events/Execution Readiness:
   signal → deployment PASS → PIE/GRK → strategy guard → order intent → broker status.
10. Требование: `tradeTransactionStatus.requestStatus = 3 (ACCEPTED)`.
11. Выполнить `Полная сверка с брокером`.
12. Требование: нет `LOST_ORDER_ACK`, `LOST_ORDER`, `DUPLICATE_*`,
    `UNTRACKED_BROKER_POSITION`, `POSITION_FIELD_MISMATCH`.
13. Сопоставить order/position/volume/SL/TP с xStation.

## C. Reconnect
При естественном 503/reset/timeout:
1. статус должен перейти в `RECONNECTING/DEGRADED` без модального блокирующего окна;
2. новый риск в этот период запрещен;
3. `tradeTransaction` не переотправляется автоматически;
4. после восстановления выполняются account/margin probe и reconciliation;
5. только затем возвращается CONNECTED/AUTO monitoring.

Не надо искусственно ломать production-соединение ради этого пункта. Можно считать
автоматические regression tests достаточным предварительным доказательством до
первого естественного сетевого инцидента.

## D. REAL — только после успешного DEMO
1. Подключить REAL.
2. AUTO OFF.
3. Выбрать только один проверенный strategy × symbol × TF.
4. Нажать `Подготовить выбранное к REAL`.
5. Требование: UI показывает `REAL executable rows > 0`.
6. Проверить FREEZE=OFF, PIE/GRK без BLOCK, margin/spread/news guards.
7. `START AUTO` + ручная кодовая фраза.
8. Если оператор принимает решение проводить REAL smoke-test — использовать
   минимальный разрешенный объем и одну сделку.
9. После заявки немедленно выполнить reconciliation и сверить xStation.
10. При LOST_ORDER_ACK ничего не повторять вручную до сверки.

## Golden PASS
Релиз получает статус GOLDEN только если:
- automated suite PASS;
- Windows build/start PASS;
- DEMO execution + broker reconciliation PASS;
- REAL preflight PASS;
- если REAL smoke был выбран оператором: broker acceptance + reconciliation PASS;
- нет критических reconciliation anomalies;
- нет повторной заявки после ambiguous network failure.
