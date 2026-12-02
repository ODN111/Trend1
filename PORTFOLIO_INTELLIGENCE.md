# Portfolio Intelligence Engine (PIE)

**TechnoInvest Trading Lab 8.0 — from by Herman Batts**

## Задача
PIE превращает несколько независимых алгоритмов в портфель. Его вопрос не «есть ли сигнал?», а:

> **можно ли этому сигналу сейчас дать новый капитал и какой процент от уже разрешенного risk budget ему оставить?**

## Принцип безопасности
PIE никогда не увеличивает риск относительно настроек пользователя. Итоговый множитель ограничен диапазоном `0.00–1.00`.

`Final strategy budget = User strategy budget × PIE multiplier`

При `BLOCK NEW RISK` multiplier для нового риска становится 0. Существующая позиция/корзина не бросается без сопровождения: HARE/Grid по-прежнему могут закрывать корзину, выполнять hard-stop/kill-switch и поддерживать защитный TP/SL. Добавление нового recovery level блокируется.

## Факторы
### Account layer
- equity drawdown brake;
- equity drawdown stop;
- margin-use brake;
- margin-use stop.

### Concentration layer
PIE считает логические корзины, а не каждую ногу усреднения.

По умолчанию:
- US500 + US100 = `US_EQUITY`;
- EURUSD + GBPUSD + USDJPY = `USD_FX`;
- DE40 = `EU_EQUITY`;
- GOLD = `PRECIOUS_METALS`;
- OIL = `ENERGY`.

Можно ограничить:
- число стратегий на одном символе;
- число одновременно работающих корзин в одном risk cluster.

### Market layer
Recovery-системы получают особенно жесткие ограничения в HIGH_VOL и направленном TREND. Directional strategies получают risk haircut при высоком volatility ratio и слабом MTF alignment.

### Signal layer
Низкий quality score не повышает риск. PIE может только уменьшить allocation.

### Genome research layer
Для HARE учитывается research status профиля:
- эвристический Luiza получает дополнительный haircut;
- validated OOS profile может получить более высокий **относительный** allocation, но никогда выше пользовательского budget;
- низкий stability_score снижает allocation.

## Стартовые значения v8
- DD brake: 5%
- DD stop: 10%
- Margin brake: 35%
- Margin stop: 55%
- Cluster basket cap: 3
- Symbol strategy cap: 2
- High-vol ratio: 1.45
- Min allowed PIE multiplier: 0.25

Это не «оптимальные» торговые параметры. Это защитные стартовые значения для DEMO-исследования.

## Журналирование
Каждое существенное решение PIE может быть записано как `PORTFOLIO_DECISION` с:
- UTC;
- symbol/strategy;
- regime/volatility/alignment;
- existing basket yes/no;
- cluster concentration;
- account drawdown/margin use;
- base budget;
- adjusted budget;
- multiplier;
- список факторов;
- final reason.

Это позволяет позже анализировать не только P/L стратегии, но и полезность самого Portfolio Intelligence Engine: какие блокировки спасали от убытка, а какие отсеивали хорошие сделки.
