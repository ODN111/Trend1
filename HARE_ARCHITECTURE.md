# Herman Adaptive Recovery Engine (HARE)

**from by Herman Batts**

HARE separates the system into independent layers instead of treating a grid as one monolithic rule.

## Pipeline

`Market Regime -> Entry Engine -> Seed Quality -> Recovery Geometry -> Rollback -> Basket TP -> Hard Risk -> Portfolio Intelligence`

### 1. Market regime
Strategy Genome consumes multi-timeframe direction, alignment and relative ATR volatility and classifies the environment as `TREND`, `RANGE` or `HIGH_VOL`.

### 2. Entry Engine
Available models:
- `BOLLINGER` — mean-reversion seed using Bollinger/RSI;
- `FRACTAL` — confirmed swing sweep/reclaim plus RSI/reversal;
- `SMART_MONEY` — liquidity/structure/FVG/OB seed;
- `HYBRID` — requires agreement of multiple models;
- `AUTO` — RANGE -> Bollinger, TREND -> Smart Money, HIGH_VOL -> Hybrid.

The key design principle is that the first entry and the recovery ladder are separate decisions.

### 3. Recovery Geometry
- `ATR` spacing adapts to current volatility.
- `FIBONACCI` spacing anchors adverse levels to the recent dealing range.
- `LINEAR` volume keeps all levels the same size.
- `PROGRESSIVE` uses a bounded multiplier. Luiza profiles never permit unlimited doubling.

### 4. Rollback confirmation
After price reaches the next adverse level HARE does **not** automatically average immediately. It records the adverse extreme, waits for a configurable rebound in ATR units and can additionally require a reversal candle.

### 5. Dynamic Basket TP
The basket target is calculated from weighted average entry. As levels accumulate, target distance can decay toward the weighted average, but never below `hare_min_target_atr`.

### 6. Hard risk
The hard stop is anchored to the first basket position and is never moved farther away by recovery additions. Independent guards exist for:
- maximum levels;
- maximum lot per level;
- maximum basket loss;
- portfolio risk budget;
- free-margin usage;
- spread;
- high-impact news;
- total positions.

### 7. Deposit-based sizing
When enabled, HARE simulates the planned basket to its hard stop and selects L0 from the allocated strategy risk budget. If broker minimum lot exceeds the allowed budget, the trade is skipped rather than rounded up beyond risk.

## Research status
The 21 bundled Luiza packages are marked `HEURISTIC_UNVALIDATED`. They are transparent starting hypotheses derived from HARE design and reverse-analysis of several SpeedRun presets. They are **not** presented as 20-year optimized settings. Research Lab v8 can optimize HARE and export `WALK_FORWARD_TICK_VALIDATED` `.tialgo` packages containing stability metadata. Strategy Genome ranks those validated packages above bundled heuristics.
