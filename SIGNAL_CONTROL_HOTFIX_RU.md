# MARK 2 PRO v10.4.1 — Signal Control Hotfix

## Что подтверждено по отчету 14.09.2026

После исправления reconciliation Global Risk Kernel снова выдаёт `ALLOW`. Терминал генерирует живые сигналы, но направленные сделки Smart Money / Old Money массово блокировались execution guard из-за historical hit-rate ниже установленного порога. Примеры из отчёта: EURUSD 44.0% при пороге 50%, GBPUSD 36.8% при пороге 50%.

## Изменения

### 1. VPS market-data optimization удалена из рабочей ветки

v10.4.1 основана на v10.4.0 / v10.3.10 stable market-data path. В релизе нет `market_data_cache.py`, `MarketDataCache` и incremental candle cache из v10.3.8–v10.3.9. Стратегии получают рыночные данные через старый прямой xAPI path.

### 2. Явный переключатель уведомлений по сигналам

`Настройки → Исполнение сигнала → Быстрые переключатели`:

- `Включить системные уведомления` — master switch;
- `Уведомления по торговым сигналам` — включает/выключает только signal alerts;
- `Звук уведомления` — звук системного уведомления.

Отключение signal alerts не отключает расчёт сигналов и не влияет на AUTO execution.

### 3. Явный переключатель historical execution gate

`Блокировать сделки по историческому hit-rate`:

- ON — Smart Money / Old Money должны пройти `autotrade_min_history_rate` и `autotrade_min_history_sample`;
- OFF — historical hit-rate всё равно рассчитывается, отображается в сигнале и журнале, но больше не может блокировать broker execution.

Пороговые поля становятся неактивными визуально, когда historical gate выключен.

Отключение history gate не отключает Quality, RR, spread, news, Deployment Matrix, PIE, GRK, margin/position limits или broker guards.

## Важно по Grid

В приложенном отчёте часть Grid-сделок блокируется независимо от history filter: расчётный объём `0.004125` или `0.007500` меньше broker minimum `0.01`. Этот guard не изменён, потому что автоматическое округление вверх увеличило бы риск выше рассчитанного бюджета.
