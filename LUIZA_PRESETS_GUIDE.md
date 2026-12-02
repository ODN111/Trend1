# Luiza preset family

**Author / idea: Herman Batts**

Included instruments: `US500`, `US100`, `GOLD`, `USDJPY`, `GBPUSD`, `EURUSD`, `DE40`.

Each instrument has three `.tialgo` profiles:

| Profile | Character | Position progression | Levels | Basket loss cap | Typical use |
|---|---|---|---:|---:|---|
| **Luiza Slow** | conservative | LINEAR, x1.00 | 3 | 1.25% | high volatility / strong trend / capital preservation |
| **Luiza Neutral** | moderate | bounded PROGRESSIVE, base x1.25 | 4 | 2.25% | normal conditions |
| **Luiza Agressive** | aggressive | bounded PROGRESSIVE, base x1.50 | 5 | 3.75% | calm range only; highest tail risk |

These caps are profile-level basket guards. The actual trade can be smaller because global portfolio risk allocation, broker lot rules and margin guards are applied as additional limits.

## Instrument bias in the starting presets

The values below are **heuristic starting values**, not performance claims.

| Instrument | Slow quality | Neutral quality | Agressive quality | Slow ATR spacing | Neutral | Agressive |
|---|---:|---:|---:|---:|---:|---:|
| US500 | 85 | 77 | 69 | 1.30 | 1.05 | 0.80 |
| US100 | 86 | 78 | 70 | 1.40 | 1.15 | 0.90 |
| GOLD | 87 | 79 | 71 | 1.45 | 1.20 | 0.95 |
| USDJPY | 86 | 78 | 70 | 1.30 | 1.05 | 0.80 |
| GBPUSD | 85 | 77 | 69 | 1.35 | 1.10 | 0.85 |
| EURUSD | 84 | 76 | 68 | 1.25 | 1.00 | 0.75 |
| DE40 | 87 | 79 | 71 | 1.45 | 1.20 | 0.95 |

Although every bundled Luiza package defaults to Fibonacci spacing, ATR spacing remains available in manual settings and Research Lab.

## Strategy Genome AUTO rule

Current transparent rule:
- `HIGH_VOL` or relative volatility >= 1.45x -> **Luiza Slow**;
- strong `TREND` with MTF alignment >= 70% -> **Luiza Slow**;
- weaker trend -> **Luiza Neutral**;
- calm `RANGE` with volatility <= 0.90x -> **Luiza Agressive**;
- other range -> **Luiza Neutral**.

Inside HARE `Entry Engine = AUTO` then selects:
- RANGE -> Bollinger;
- TREND -> Smart Money;
- HIGH_VOL -> Hybrid.

Validated Research/OOS packages have priority over this heuristic router.
