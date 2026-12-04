# MQL5 port of the OLD_MONEY strategy: OldMoney_Simple

A standalone (single file, ~500 lines) MetaTrader 5 Expert Advisor that ports
the OLD_MONEY strategy from `strategy_engines.py` (`detect_old_money_signals`)
of the MARK 2 PRO / TechnoInvest project to MQL5. Default parameters come
from the `algorithm_library/Old_Money_Universal_Herman_v1.tialgo` preset
(slow trend + pullback to the EMA + RSI recovery). Generated and tested on
2026-12-04 on Vantage International MT5 (portable, build 6328).

## Why OLD_MONEY

Of all engines in this repository (SMART_MONEY, OLD_MONEY, GRID_MARTINGALE,
HERMAN_RECOVERY, LUIZA), OLD_MONEY was chosen for a "simple EA" because:
- no martingale/grids/baskets - the recovery mechanics of HARE/Luiza/Grid are
  fundamentally more complex and do not fit a simple EA;
- fully deterministic rules on the classic EMA/RSI/ATR indicators, which MQL5
  provides out of the box (`iMA`/`iRSI`/`iATR`);
- a baseline parameter preset exists directly in the repository.

## Files

| File | Purpose |
|---|---|
| `OldMoney_Simple.mq5` | EA source (the only dependency is the standard `<Trade\Trade.mqh>`) |
| `tester/EURUSD_M15.ini` | Strategy Tester config to reproduce the EURUSD M15 backtest |
| `tester/GBPUSD_M15.ini` | the same for GBPUSD M15 |

## Logic (1:1 with the Python original)

LONG signal (SHORT is mirrored), evaluated on the last closed bar:
1. Trend: `close > EMA200`, `EMA50 > EMA200`, `EMA200` above its value
   `InpSlopeBars` bars ago;
2. Pullback: `low <= EMA20 + 0.60*ATR` and `close >= EMA20`;
3. RSI recovery: a cross of the trigger 45 upward, OR the 45..62 zone with a
   bullish candle closing above the previous high.

- `SL = min(swing low of InpSwingLookback bars, EMA20 - 1.20*ATR)` - structural low;
- `TP = max(entry + 2.0*risk, highest high of 20 bars)`;
- quality (a confluence score, 0..100) replicates the Python scoring: base 45;
  +14 for HTF agreement (else +5); +10 for a local breakout; +12 for the RSI
  cross / +7 for the zone; +9/+6 for a tight (<=0.30 ATR) / controlled
  (<=0.60 ATR) pullback; +8/+5 for RR>=3 / RR>=2;
- entry gates: `quality >= InpAutoMinQuality (82)` and `RR >= InpAutoMinRR (2.0)`
  (the preset's `autotrade_min_quality` / `autotrade_min_rr`).

Simplifications vs the desktop MARK 2 PRO version:
- one HTF filter (EMA50/EMA200 on H4, disabled by `InpUseHtf`) instead of the
  weighted MTF consensus of `market_context.py`;
- one position per symbol; broker-side SL/TP; no news filter and no Portfolio
  Intelligence;
- risk sizing: 1% of capital (the `LOT_RISK_PCT` mode) or a fixed lot; the lot
  is never rounded up beyond the budget (the repo principle: "skip the trade
  rather than exceed the risk").

Additional guards: spread, a daily loss stop (3%), margin, stops level.

## Build

```bat
MetaEditor64.exe /compile:"<terminal data>\MQL5\Experts\Simple\OldMoney_Simple.mq5" /log
```

Verified on build 6328: **0 errors, 0 warnings**.

## Reproducing the backtest

1. Put `OldMoney_Simple.mq5` into `<MT5>\MQL5\Experts\Simple\` and compile it.
2. Copy an ini file (for example `C:\cfg\EURUSD_M15.ini`); important: the path
   to the ini must not contain spaces, otherwise the terminal will not parse it.
3. Run:

```bat
terminal64.exe /portable /config:C:\cfg\EURUSD_M15.ini
```

The terminal runs the test, saves the report `OldMoneySimple_EURUSD_M15.htm`
into the root of the data folder and exits by itself (`ShutdownTerminal=1`).
The `Expert` parameter in the ini is relative to `MQL5\Experts`
(for example `Simple\OldMoney_Simple`, without an extension).

## Backtest results

VantageMarkets-Demo, the "1 minute OHLC" model, 2026.06.01-2026.12.01,
a deposit of 10000 USD, leverage 1:100, 1% risk per trade.

| Metric | EURUSD M15 | GBPUSD M15 |
|---|---|---|
| Net profit | **+434.24 (+4.34%)** | -1373.00 (-13.73%) |
| Profit factor | 1.05 | 0.80 |
| Sharpe ratio | 0.71 | -2.51 |
| Expected payoff | +3.24 | -13.08 |
| Deals / trades | 268 / 134 | 210 / 105 |
| Profitable trades | 35.07% | 30.48% |
| Balance drawdown (max) | 15.42% | 22.41% |
| Signals (passed the gate) | 266 (134) | 327 (105) |
| History quality | 100% | 100% |

**Conclusion.** The EA is technically correct: every entry matches the rules
(the tester agent journal confirms, for example
`OPENED SHORT lot=1.68 SL=1.08896 TP=1.08632 Q=93 RR=3.19`), and SL/TP are
placed on the broker side. The baseline preset profitability is modest and
matches the repository's own assessment: the `.tialgo` is flagged
`BASELINE_NOT_OPTIMIZED` ("requires further calibration on a long history"),
and `HARE_ARCHITECTURE.md` calls the presets heuristic hypotheses pending
Research Lab.

Next steps to improve: walk-forward optimization of `InpAutoMinQuality`,
`InpPullbackAtr`, the RSI triggers and the HTF period on a long history
(`Optimization=1..3` is available in the same ini files), an extra daily-trend
filter, and limiting SHORT (in H2-2026 on GBPUSD both sides lost - a
flat/choppy market).

## Compatibility

MetaTrader 5 (verified on build 6328); a hedging account
(VantageMarkets-Demo); also fine for netting - the logic keeps at most one
position per symbol.
