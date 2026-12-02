# MARK 2 PRO — C++ Migration Roadmap

**Concept and authorship: by from Herman Batts**

The goal is not a blind Python-to-C++ rewrite. The safe path is to freeze stable
domain contracts first, move deterministic computation into a tested C++ core,
and leave broker connectivity and the Qt terminal operational during migration.

## Target boundaries

- `StrategyCore`: candles, market context, signals and strategy state machines.
- `RiskCore`: position sizing, basket projections, portfolio limits and guards.
- `ExecutionPlan`: immutable order intent; no strategy talks directly to xAPI.
- `BrokerAdapter`: xAPI transport, session recovery and symbol normalization.
- `EventJournal`: versioned event stream for replay and forensic comparison.
- `Qt UI`: reads state and issues commands; it never owns trading rules.

## Contracts to freeze now

- `Candle`, `Signal`, `MTFAnalysis`, `RiskRequest`, `ExecutionPlan`, `TradeResult`.
- Stable strategy IDs: `SMART_MONEY`, `OLD_MONEY`, `GRID_MARTINGALE`,
  `HERMAN_RECOVERY`, `LUIZA`.
- Versioned JSON settings with independent `strategy_timeframes` and `luiza_*`.
- Deterministic timestamps, price/volume rounding rules and broker ownership tags.

## Migration phases

1. Add golden replay fixtures: identical candle/event input must produce identical
   signals, risk decisions and order plans.
2. Implement C++20 value types and strategy interfaces with Catch2/GoogleTest.
3. Move pure calculations first: indicators, MTF analysis, signal scoring, Luiza
   volume calculation and recovery geometry.
4. Expose the core through a narrow C ABI or pybind11 adapter while Python remains
   the production broker/runtime shell.
5. Run Python and C++ engines in shadow mode and compare every emitted event.
6. Promote C++ RiskCore only after zero unexplained replay differences.
7. Move the session/execution runtime and then, if useful, the UI to Qt 6 C++.

## Platform additions proposed

- Shadow mode per strategy: calculate and journal without placing orders.
- Deterministic market replay with a single portable event format.
- Portfolio correlation exposure by currency and asset cluster.
- Parameter-set registry by strategy/symbol/timeframe with validation status.
- Walk-forward/OOS promotion gates before a set can enter REAL routing.

These additions turn MARK 2 PRO into a platform without coupling research,
execution and interface code, and make the later C++ transition measurable rather
than disruptive.
