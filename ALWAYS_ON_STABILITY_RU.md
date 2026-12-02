# MARK 2 PRO v10.4.4 — ALWAYS-ON STABILITY RC

## Зачем этот релиз

Релиз посвящён не новым стратегиям, а операционной стабильности 24/7. Цель —
перестать выпускать ежедневные hotfix из-за штатной недоступности рынка/gateway.

## Инварианты

Торговая математика SMC/Old Money/Grid/HARE/LUIZA, PIE, GRK, sizing, Deployment,
Execution Readiness и Audit reconciliation logic v10.4.2 не изменялись.
Экспериментальный market-data cache из v10.3.8/v10.3.9 отсутствует.

## Always-On поведение

- закрытый рынок / weekend / 503 / timeout / reset → `WAITING / RECONNECTING`;
- новый риск блокируется fail-closed;
- runtime ARM сохраняется;
- reconnect не имеет лимита попыток;
- backoff ограничен потолком (default 300 sec);
- recovery = auth + account/margin + reconciliation;
- MAIN и A2–A4 восстанавливаются независимо;
- временные ошибки не открывают повторяющиеся modal dialogs;
- ambiguous `tradeTransaction` никогда не replay-ится автоматически;
- ручной Disconnect останавливает supervisor выбранного account.

## Не обещает невозможного

Если VPS/Windows/процесс полностью перезапущен, RAM credentials и runtime ARM
теряются — это намеренная security-модель. Для unattended reboot потребуется
отдельный opt-in Windows DPAPI credential vault + service autostart. Он не входит
в этот RC, чтобы не внедрять скрытое хранение broker passwords в stability-релиз.

## Что считать успехом

Терминал можно оставить запущенным перед закрытием рынка. Он должен пережить
многчасовую/многодневную недоступность, автоматически дождаться gateway, выполнить
reconciliation и продолжить monitoring/ARM state без ручного Connect.
