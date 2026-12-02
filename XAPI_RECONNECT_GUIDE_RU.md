# MARK 2 PRO v10.4.4 — Always-On xAPI Supervisor

**by from Herman Batts**

## Цель

MARK должен оставаться запущенным на VPS 24/7 и самостоятельно переживать
закрытый рынок, выходные, ночные maintenance windows, HTTP 503, timeout, reset,
connection refused и временные проблемы xAPI gateway. Такие события не должны
требовать ежедневного ручного Connect или сборки новой версии.

## State machine

`CONNECTED → WAITING / RECONNECTING → AUTH/ACCOUNT PROBE → RECONCILIATION → CONNECTED`

Пока счёт находится между `WAITING` и завершением reconciliation, новый риск
fail-closed запрещён. Существующие broker-side позиции и установленные SL/TP
остаются у брокера.

## Backoff

Базовая последовательность: `5, 10, 20, 40, 60, 120, 180, 300` секунд. После
достижения потолка попытки продолжаются без ограничения по количеству. Значение
`xapi_reconnect_max_sec` ограничивает максимальную паузу (default 300 sec).

Heartbeat по умолчанию выполняется каждые 120 секунд. Не рекомендуется ставить
слишком короткий интервал: закрытый рынок от частоты запросов не откроется.

## Что сохраняется при временном outage

- текущая конфигурация;
- runtime ARM MAIN/A2–A4;
- in-memory xAPI credentials текущего процесса;
- открытые forensic/order-intent данные;
- независимый supervisor каждого account.

Временный outage сам по себе не вызывает AUTO DISARM.

## Recovery barrier

Открытый WebSocket ещё не означает готовность к торговле. После восстановления
MARK обязан:

1. восстановить login;
2. получить current user/account data;
3. получить margin/equity;
4. выполнить broker reconciliation;
5. только затем снять DEGRADED и разрешить новый execution.

Если reconciliation/history временно недоступны, счёт остаётся fail-closed и
повторяет recovery позже.

## MAIN и дополнительные счета

MAIN и A2–A4 восстанавливаются независимо. Если A2 ждёт открытия рынка, MAIN, A3
и A4 продолжают собственную работу. Для каждого follower reconciliation также
является обязательным recovery barrier.

## Что никогда не повторяется автоматически

`tradeTransaction` нельзя безопасно replay-нуть после сетевого обрыва: брокер мог
успеть принять заявку, а клиент — потерять acknowledgement. Поэтому MARK может
повторять read/status команды, но не торговую команду. Сначала reconciliation
должна установить фактическое broker state.

## Когда требуется оператор

Always-On не должен маскировать ошибки, которые не исправятся ожиданием:

- неверный/отозванный пароль;
- disabled account/user;
- TLS certificate verification / hostname mismatch;
- ручной Disconnect.

Для MAIN такие ошибки останавливают automatic recovery и требуют вмешательства.
Для A2–A4 context остаётся fail-closed до ручного Disconnect/исправления, при этом
торговля через этот счёт не разрешается.

## Ограничение после restart

Пароли xAPI не сохраняются на диск. Поэтому Always-On переживает часы и дни
закрытого рынка, пока MARK/VPS-процесс продолжает работать. После полного restart
Windows или MARK нужно снова ввести credentials и ARM-нуть AUTO. Secure
DPAPI-autologin следует проектировать отдельным, явно включаемым модулем, а не
скрыто сохранять брокерские пароли.

## Рекомендуемые настройки 24/7

- `Автовосстановление xAPI 24/7`: ON;
- `Heartbeat`: 120 sec;
- `Максимальная пауза reconnect`: 300 sec;
- broker-side hard SL/TP для REAL: обязательно;
- Windows/VPS sleep/hibernation: OFF;
- стабильное системное время/NTP: ON.

## Приёмочная проверка

1. Подключить DEMO и ARM.
2. Имитировать/дождаться временного outage.
3. Проверить `WAITING / RECONNECTING` без modal spam.
4. Убедиться, что ARM остался сохранён в runtime, но новый execution запрещён.
5. После возврата gateway проверить `XAPI RECOVERED`.
6. Проверить account/margin и reconciliation result.
7. Убедиться, что monitor продолжился без ручного Connect.
8. Повторить отдельно для A2.
