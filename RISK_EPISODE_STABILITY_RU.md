# MARK 2 PRO v10.4.4 — Risk Episode Stability

## Что исправлено

1. Directional idempotency: одна стратегия/символ/TF/направление/сигнальная свеча может породить только одну торговую идею. Изменение расчётной entry внутри формирующейся свечи больше не создаёт новый order key. Старые журналы с `|entry` по-прежнему распознаются.
2. Global Risk считает серию убытков по логическим исходам. Для Smart Money/Old Money один broker trade = один episode; для Grid/HARE/Luiza все перекрывающиеся L0/L1/L2 одной корзины агрегируются в один basket outcome.
3. Cooldown стратегии отделён от account-wide блокировки. `global_risk_consecutive_loss_limit` теперь относится к текущей стратегии. Счёт целиком можно блокировать отдельным `global_risk_account_consecutive_loss_limit`; по умолчанию он 0 (выключен).
4. Multi-account forensic/export получает `account_id`. MAIN/A2/A3/A4 маркируются в events, broker history и экспортируемых forensic CSV/Excel строках.

## Safety

Daily/weekly/session loss, drawdown, margin, open risk, missing SL, reconciliation CRITICAL и FREEZE остаются account-wide. Настоящая системная проблема по-прежнему может остановить весь счёт.
