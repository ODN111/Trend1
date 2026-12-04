//+------------------------------------------------------------------+
//|                                              OldMoney_Simple.mq5 |
//|  Simple "Old Money" EA - a port of the OLD_MONEY strategy from   |
//|  the Trend1 / MARK 2 PRO repository (strategy_engines.py,       |
//|  detect_old_money_signals). Default parameters come from the     |
//|  Old_Money_Universal_Herman_v1.tialgo preset.                    |
//|                                                                  |
//|  LONG signal (SHORT is mirrored), on the last closed bar:        |
//|   1) trend: close > EMA200, EMA50 > EMA200, EMA200 rising        |
//|      (above its value InpSlopeBars bars ago);                   |
//|   2) pullback: low <= EMA20 + 0.60*ATR and close >= EMA20;      |
//|   3) RSI recovery: cross of the trigger 45 upward, OR the        |
//|      45..62 zone with a bullish candle closing above the        |
//|      previous high.                                              |
//|  SL = min(swing low of InpSwingLookback bars, EMA20 - 1.20*ATR);|
//|  TP = max(entry + InpMinRR*risk, highest high of 20 bars).       |
//|  Quality 0..100 is a confluence score; enter when Q >= 82 and    |
//|  RR >= 2.0.                                                      |
//|                                                                  |
//|  Simplifications vs the desktop version: a single HTF filter     |
//|  (EMA50/EMA200 on H4) instead of the weighted MTF consensus;     |
//|  one position per symbol; broker-side SL/TP; no news filter and  |
//|  no Portfolio Intelligence.                                      |
//+------------------------------------------------------------------+
#property copyright "Port of MARK 2 PRO (Trend1) OLD_MONEY - simplified single-file EA"
#property link     "https://github.com/test97048-sys/Trend1"
#property version  "1.00"
#property description "Old Money: EMA50/200 trend + pullback to EMA20 + RSI recovery. HTF filter, quality (82) and RR (2.0) gates, percent risk sizing, broker-side SL/TP."

#include <Trade\Trade.mqh>

//--- trade volume calculation mode
enum ENUM_LOT_MODE
  {
   LOT_FIXED    = 0, // Fixed lot
   LOT_RISK_PCT = 1  // Risk, % of capital
  };

input group "=== Old Money: trading settings ==="
input long            InpMagic        = 20261204;      // Magic number
input ENUM_TIMEFRAMES InpExecTF       = PERIOD_CURRENT; // Working timeframe
input bool            InpAllowShort   = true;          // Allow SHORT
input double          InpMaxSpreadPts = 50;            // Max spread, points (0 = off)
input double          InpDailyLossPct = 3.0;           // Daily loss stop, % (0 = off)

input group "=== Old Money: strategy ==="
input int    InpFastEma         = 50;   // Fast EMA
input int    InpSlowEma         = 200;  // Slow EMA
input int    InpPullbackEma     = 20;   // Pullback EMA
input int    InpRsiPeriod       = 14;   // RSI period
input int    InpAtrPeriod       = 14;   // ATR period
input double InpRsiLongTrigger  = 45.0; // RSI trigger, LONG
input double InpRsiShortTrigger = 55.0; // RSI trigger, SHORT
input double InpPullbackAtr     = 0.60; // Pullback tolerance to the EMA, ATR
input double InpStopAtr         = 1.20; // Stop beyond the pullback EMA, ATR
input double InpMinRR           = 2.0;  // Minimum RR of the target
input int    InpSlopeBars       = 8;    // Bars for the slow EMA slope
input int    InpSwingLookback   = 10;   // Structural swing window

input group "=== Signal quality gates ==="
input int    InpMinQuality     = 70;  // Min quality of a valid signal, %
input int    InpAutoMinQuality = 82;  // Min quality to trade, %
input double InpAutoMinRR      = 2.0; // Min RR to trade

input group "=== HTF context (replaces the MTF consensus) ==="
input bool            InpUseHtf      = true;      // Use the higher-timeframe filter
input ENUM_TIMEFRAMES InpHtfTF      = PERIOD_H4; // Higher timeframe
input int             InpHtfFastEma = 50;         // HTF fast EMA
input int             InpHtfSlowEma = 200;        // HTF slow EMA

input group "=== Risk and volume ==="
input ENUM_LOT_MODE InpLotMode     = LOT_RISK_PCT; // Volume calculation mode
input double        InpFixedLot    = 0.10;         // Fixed lot
input double        InpRiskPercent = 1.0;          // Risk % of capital per trade
//+------------------------------------------------------------------+
//| Global state                                                     |
//+------------------------------------------------------------------+
CTrade         g_trade;
ENUM_TIMEFRAMES g_tf = PERIOD_CURRENT;
int            g_hFast    = INVALID_HANDLE;
int            g_hSlow    = INVALID_HANDLE;
int            g_hPull    = INVALID_HANDLE;
int            g_hRsi     = INVALID_HANDLE;
int            g_hAtr     = INVALID_HANDLE;
int            g_hHtfFast = INVALID_HANDLE;
int            g_hHtfSlow = INVALID_HANDLE;
datetime       g_lastBar        = 0;
datetime       g_dayMark        = 0;
double         g_dayStartEquity = 0.0;
int            g_statSignals    = 0;
int            g_statTrades     = 0;

//+------------------------------------------------------------------+
//| Initialization                                                   |
//+------------------------------------------------------------------+
int OnInit()
  {
   g_tf = (InpExecTF == PERIOD_CURRENT) ? (ENUM_TIMEFRAMES)Period() : InpExecTF;
   if(InpPullbackEma >= InpFastEma || InpFastEma >= InpSlowEma)
     {
      Print("Invalid parameters: must be InpPullbackEma < InpFastEma < InpSlowEma");
      return(INIT_PARAMETERS_INCORRECT);
     }
   g_hFast = iMA(_Symbol, g_tf, InpFastEma, 0, MODE_EMA, PRICE_CLOSE);
   g_hSlow = iMA(_Symbol, g_tf, InpSlowEma, 0, MODE_EMA, PRICE_CLOSE);
   g_hPull = iMA(_Symbol, g_tf, InpPullbackEma, 0, MODE_EMA, PRICE_CLOSE);
   g_hRsi  = iRSI(_Symbol, g_tf, InpRsiPeriod, PRICE_CLOSE);
   g_hAtr  = iATR(_Symbol, g_tf, InpAtrPeriod);
   if(g_hFast == INVALID_HANDLE || g_hSlow == INVALID_HANDLE || g_hPull == INVALID_HANDLE ||
      g_hRsi == INVALID_HANDLE || g_hAtr == INVALID_HANDLE)
     {
      Print("Failed to create indicator handles, code ", GetLastError());
      return(INIT_FAILED);
     }
   if(InpUseHtf)
     {
      g_hHtfFast = iMA(_Symbol, InpHtfTF, InpHtfFastEma, 0, MODE_EMA, PRICE_CLOSE);
      g_hHtfSlow = iMA(_Symbol, InpHtfTF, InpHtfSlowEma, 0, MODE_EMA, PRICE_CLOSE);
      if(g_hHtfFast == INVALID_HANDLE || g_hHtfSlow == INVALID_HANDLE)
        {
         Print("Failed to create HTF handles, code ", GetLastError());
         return(INIT_FAILED);
        }
     }
   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetDeviationInPoints(20);
   if(!g_trade.SetTypeFillingBySymbol(_Symbol))
      Print("Warning: could not set the filling type for the symbol");
   PrintFormat("OldMoney_Simple started: %s %s, magic=%I64d, volume: %s",
               _Symbol, EnumToString(g_tf), InpMagic,
               InpLotMode == LOT_FIXED ? "fixed lot" : "risk % of capital");
   return(INIT_SUCCEEDED);
  }

//+------------------------------------------------------------------+
//| Deinitialization                                                 |
//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
   if(g_hFast    != INVALID_HANDLE) IndicatorRelease(g_hFast);
   if(g_hSlow    != INVALID_HANDLE) IndicatorRelease(g_hSlow);
   if(g_hPull    != INVALID_HANDLE) IndicatorRelease(g_hPull);
   if(g_hRsi     != INVALID_HANDLE) IndicatorRelease(g_hRsi);
   if(g_hAtr     != INVALID_HANDLE) IndicatorRelease(g_hAtr);
   if(g_hHtfFast != INVALID_HANDLE) IndicatorRelease(g_hHtfFast);
   if(g_hHtfSlow != INVALID_HANDLE) IndicatorRelease(g_hHtfSlow);
   Comment("");
   PrintFormat("OldMoney_Simple stopped (reason=%d). Signals: %d, trades: %d",
               reason, g_statSignals, g_statTrades);
  }

//+------------------------------------------------------------------+
//| Indicator buffer value at a given shift                          |
//+------------------------------------------------------------------+
double GetBuf(const int handle, const int shift)
  {
   double v[1];
   if(handle == INVALID_HANDLE || CopyBuffer(handle, 0, shift, 1, v) != 1)
      return EMPTY_VALUE;
   return v[0];
  }

//+------------------------------------------------------------------+
//| HTF context: 1 = BULLISH, -1 = BEARISH, 0 = RANGE                |
//| (a simplified replacement of the MTF consensus from              |
//|  market_context.py)                                              |
//+------------------------------------------------------------------+
int HTFBias()
  {
   if(!InpUseHtf)
      return 0;
   double f = GetBuf(g_hHtfFast, 1);
   double s = GetBuf(g_hHtfSlow, 1);
   double c = iClose(_Symbol, InpHtfTF, 1);
   if(f == EMPTY_VALUE || s == EMPTY_VALUE || c <= 0.0)
      return 0;
   if(f > s && c > s)
      return 1;
   if(f < s && c < s)
      return -1;
   return 0;
  }
//+------------------------------------------------------------------+
//| Price normalization to the tick size                             |
//+------------------------------------------------------------------+
double NormalizePrice(double price)
  {
   double tick = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tick > 0.0)
      price = MathRound(price / tick) * tick;
   return NormalizeDouble(price, (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS));
  }

//+------------------------------------------------------------------+
//| Volume normalization; 0.0 = the lot is below the broker minimum   |
//| (repo principle: never round up beyond the risk budget)           |
//+------------------------------------------------------------------+
double NormalizeVolume(double lot)
  {
   double minLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double maxLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   double step   = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   if(step > 0.0)
      lot = MathFloor(lot / step + 1e-9) * step;
   if(lot < minLot)
      return 0.0;
   if(lot > maxLot)
      lot = maxLot;
   return lot;
  }

//+------------------------------------------------------------------+
//| Volume from the risk budget (or a fixed one)                     |
//+------------------------------------------------------------------+
double CalcLot(const double entry, const double sl)
  {
   if(InpLotMode == LOT_FIXED)
      return NormalizeVolume(InpFixedLot);
   double equity    = AccountInfoDouble(ACCOUNT_EQUITY);
   double riskMoney = equity * InpRiskPercent / 100.0;
   double tickSize  = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   double tickValue = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   if(tickSize <= 0.0 || tickValue <= 0.0)
      return 0.0;
   double lossPerLot = MathAbs(entry - sl) / tickSize * tickValue;
   if(lossPerLot <= 0.0)
      return 0.0;
   return NormalizeVolume(riskMoney / lossPerLot);
  }

//+------------------------------------------------------------------+
//| Check/reduce the lot to fit the free margin                      |
//+------------------------------------------------------------------+
bool MarginOk(const int side, const double price, double &lot)
  {
   double freeMargin = AccountInfoDouble(ACCOUNT_MARGIN_FREE);
   double step   = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double margin = 0.0;
   ENUM_ORDER_TYPE type = (side > 0) ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   for(int i = 0; i <= 50; i++)
     {
      if(lot <= 0.0)
         return false;
      if(!OrderCalcMargin(type, _Symbol, lot, price, margin))
         return false;
      if(margin <= freeMargin * 0.85)
         return true;
      lot = NormalizeVolume(lot - step);
     }
   return false;
  }

//+------------------------------------------------------------------+
//| Is there an open position of this EA already?                    |
//+------------------------------------------------------------------+
bool HasOurPosition()
  {
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;
      if(PositionGetString(POSITION_SYMBOL) == _Symbol &&
         PositionGetInteger(POSITION_MAGIC) == InpMagic)
         return true;
     }
   return false;
  }

//+------------------------------------------------------------------+
//| Signal structure                                                 |
//+------------------------------------------------------------------+
struct MSignal
  {
   bool   valid;
   int    side;    // 1 = LONG, -1 = SHORT
   double entry;
   double sl;
   double tp;
   double rr;
   int    score;
   string reason;
  };
//+------------------------------------------------------------------+
//| OLD_MONEY signal on the last closed bar                          |
//+------------------------------------------------------------------+
MSignal BuildSignal(const int side, const int htfBias)
  {
   MSignal s;
   s.valid = false; s.side = 0;
   s.entry = 0.0; s.sl = 0.0; s.tp = 0.0; s.rr = 0.0;
   s.score = 0; s.reason = "";

   double close1 = iClose(_Symbol, g_tf, 1);
   double open1  = iOpen(_Symbol, g_tf, 1);
   double high1  = iHigh(_Symbol, g_tf, 1);
   double low1   = iLow(_Symbol, g_tf, 1);
   double high2  = iHigh(_Symbol, g_tf, 2);
   double low2   = iLow(_Symbol, g_tf, 2);
   double fast1  = GetBuf(g_hFast, 1);
   double slow1  = GetBuf(g_hSlow, 1);
   double slope1 = GetBuf(g_hSlow, 1 + InpSlopeBars);
   double pull1  = GetBuf(g_hPull, 1);
   double rsi1   = GetBuf(g_hRsi, 1);
   double rsi2   = GetBuf(g_hRsi, 2);
   double atr1   = GetBuf(g_hAtr, 1);
   if(fast1 == EMPTY_VALUE || slow1 == EMPTY_VALUE || slope1 == EMPTY_VALUE ||
      pull1 == EMPTY_VALUE || rsi1 == EMPTY_VALUE || rsi2 == EMPTY_VALUE ||
      atr1 == EMPTY_VALUE || atr1 <= 0.0)
      return s;

   if(side > 0) // LONG
     {
      bool trendUp  = (close1 > slow1 && fast1 > slow1 && slow1 > slope1);
      bool biasOk   = (htfBias >= 0); // BULLISH or RANGE
      bool nearPull = (low1 <= pull1 + InpPullbackAtr * atr1 && close1 >= pull1);
      bool crossUp  = (rsi2 <= InpRsiLongTrigger && rsi1 > InpRsiLongTrigger);
      bool zoneUp   = (InpRsiLongTrigger <= rsi1 && rsi1 <= 62.0 &&
                       close1 > open1 && close1 > high2);
      if(trendUp && biasOk && nearPull && (crossUp || zoneUp))
        {
         int lowIdx = iLowest(_Symbol, g_tf, MODE_LOW, InpSwingLookback, 1);
         double structural = (lowIdx >= 0) ? iLow(_Symbol, g_tf, lowIdx) : low1;
         double sl   = MathMin(structural, pull1 - InpStopAtr * atr1);
         double risk = close1 - sl;
         if(risk > 0.0)
           {
            int extBars = InpSwingLookback * 2;
            if(extBars < 20)
               extBars = 20;
            int hiIdx = iHighest(_Symbol, g_tf, MODE_HIGH, extBars, 1);
            double recentHigh = (hiIdx >= 0) ? iHigh(_Symbol, g_tf, hiIdx) : high1;
            double tp   = MathMax(close1 + InpMinRR * risk, recentHigh);
            double rr   = (tp - close1) / risk;
            double dist = MathAbs(close1 - pull1) / atr1;
            int score = 45;
            score += (htfBias > 0) ? 14 : 5;   // MTF-aligned / neutral
            if(close1 > high2)
               score += 10;                     // local bullish breakout
            score += crossUp ? 12 : 7;          // RSI cross / recovery zone
            if(dist <= 0.30)
               score += 9;                      // tight pullback
            else if(dist <= 0.60)
               score += 6;                       // controlled pullback
            if(rr >= 3.0)
               score += 8;
            else if(rr >= 2.0)
               score += 5;
            s.valid = true; s.side = 1;
            s.entry = close1; s.sl = sl; s.tp = tp; s.rr = rr; s.score = score;
            s.reason = StringFormat("LONG: uptrend, pullback to EMA20=%g, close=%g, RSI=%.1f, dist=%.2f ATR",
                                    pull1, close1, rsi1, dist);
           }
        }
      return s;
     }

   // SHORT - mirrored
   bool trendDown = (close1 < slow1 && fast1 < slow1 && slow1 < slope1);
   bool biasOk    = (htfBias <= 0); // BEARISH or RANGE
   bool nearPull  = (high1 >= pull1 - InpPullbackAtr * atr1 && close1 <= pull1);
   bool crossDn   = (rsi2 >= InpRsiShortTrigger && rsi1 < InpRsiShortTrigger);
   bool zoneDn    = (38.0 <= rsi1 && rsi1 <= InpRsiShortTrigger &&
                     close1 < open1 && close1 < low2);
   if(trendDown && biasOk && nearPull && (crossDn || zoneDn))
     {
      int hiIdx = iHighest(_Symbol, g_tf, MODE_HIGH, InpSwingLookback, 1);
      double structural = (hiIdx >= 0) ? iHigh(_Symbol, g_tf, hiIdx) : high1;
      double sl   = MathMax(structural, pull1 + InpStopAtr * atr1);
      double risk = sl - close1;
      if(risk > 0.0)
        {
         int extBars = InpSwingLookback * 2;
         if(extBars < 20)
            extBars = 20;
         int loIdx = iLowest(_Symbol, g_tf, MODE_LOW, extBars, 1);
         double recentLow = (loIdx >= 0) ? iLow(_Symbol, g_tf, loIdx) : low1;
         double tp   = MathMin(close1 - InpMinRR * risk, recentLow);
         double rr   = (close1 - tp) / risk;
         double dist = MathAbs(close1 - pull1) / atr1;
         int score = 45;
         score += (htfBias < 0) ? 14 : 5;
         if(close1 < low2)
            score += 10;
         score += crossDn ? 12 : 7;
         if(dist <= 0.30)
            score += 9;
         else if(dist <= 0.60)
            score += 6;
         if(rr >= 3.0)
            score += 8;
         else if(rr >= 2.0)
            score += 5;
         s.valid = true; s.side = -1;
         s.entry = close1; s.sl = sl; s.tp = tp; s.rr = rr; s.score = score;
         s.reason = StringFormat("SHORT: downtrend, pullback to EMA20=%g, close=%g, RSI=%.1f, dist=%.2f ATR",
                                 pull1, close1, rsi1, dist);
        }
     }
   return s;
  }
//+------------------------------------------------------------------+
//| Opening a trade with broker-side SL/TP                            |
//+------------------------------------------------------------------+
bool OpenTrade(const MSignal &s)
  {
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(ask <= 0.0 || bid <= 0.0)
      return false;
   double stopsDist = (double)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point;
   double sl  = NormalizePrice(s.sl);
   double tp  = NormalizePrice(s.tp);
   bool isLong = (s.side > 0);
   double lot = CalcLot(isLong ? ask : bid, sl);
   if(lot <= 0.0)
     {
      PrintFormat("Signal %s Q%d skipped: the lot is below the broker minimum",
                  isLong ? "LONG" : "SHORT", s.score);
      return false;
     }
   double price = isLong ? ask : bid;
   if(!MarginOk(s.side, price, lot))
     {
      PrintFormat("Signal %s Q%d skipped: not enough margin",
                  isLong ? "LONG" : "SHORT", s.score);
      return false;
     }
   string cmt = StringFormat("OM_%s_Q%d", isLong ? "L" : "S", s.score);
   bool sent = false;
   if(isLong)
     {
      if(bid - sl < stopsDist)
         sl = NormalizePrice(bid - stopsDist);
      if(tp - bid < stopsDist)
         tp = NormalizePrice(bid + stopsDist);
      sent = g_trade.Buy(lot, _Symbol, 0.0, sl, tp, cmt);
     }
   else
     {
      if(sl - ask < stopsDist)
         sl = NormalizePrice(ask + stopsDist);
      if(ask - tp < stopsDist)
         tp = NormalizePrice(ask - stopsDist);
      sent = g_trade.Sell(lot, _Symbol, 0.0, sl, tp, cmt);
     }
   if(!sent || g_trade.ResultRetcode() != TRADE_RETCODE_DONE)
     {
      PrintFormat("%s not executed: %u (%s)",
                  isLong ? "Buy" : "Sell",
                  g_trade.ResultRetcode(), g_trade.ResultRetcodeDescription());
      return false;
     }
   PrintFormat("OPENED %s %s lot=%g SL=%g TP=%g Q=%d RR=%.2f (%s)",
               isLong ? "LONG" : "SHORT", _Symbol, lot, sl, tp, s.score, s.rr, s.reason);
   return true;
  }

//+------------------------------------------------------------------+
//| Main loop                                                        |
//+------------------------------------------------------------------+
void OnTick()
  {
   // --- track the trading day and the daily loss limit
   datetime dayNow = iTime(_Symbol, PERIOD_D1, 0);
   if(dayNow != g_dayMark)
     {
      g_dayMark = dayNow;
      g_dayStartEquity = AccountInfoDouble(ACCOUNT_EQUITY);
     }
   bool dailyBlocked = false;
   if(InpDailyLossPct > 0.0 && g_dayStartEquity > 0.0 &&
      AccountInfoDouble(ACCOUNT_EQUITY) <=
      g_dayStartEquity * (1.0 - InpDailyLossPct / 100.0))
      dailyBlocked = true;

   // --- analyze once per new bar of the working timeframe
   datetime t0 = iTime(_Symbol, g_tf, 0);
   if(t0 == 0 || t0 == g_lastBar)
      return;
   int need = InpSlowEma + InpSlopeBars + 5;
   if(iBars(_Symbol, g_tf) < need + 2)
      return;
   g_lastBar = t0;

   int    bias = HTFBias();
   string biasName = (bias > 0) ? "BULLISH" : (bias < 0 ? "BEARISH" : "RANGE");
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double spreadPts = (ask > 0.0 && bid > 0.0) ? (ask - bid) / _Point : 0.0;
   bool spreadOk = (InpMaxSpreadPts <= 0.0 || spreadPts <= InpMaxSpreadPts);

   string status = "no signal";
   if(HasOurPosition())
      status = "position already open - new entries skipped";
   else if(!spreadOk)
      status = StringFormat("spread %.1f pts above the limit %.1f", spreadPts, InpMaxSpreadPts);
   else if(dailyBlocked)
      status = "daily loss limit reached";
   else
     {
      MSignal sig = BuildSignal(1, bias);
      if(!sig.valid && InpAllowShort)
         sig = BuildSignal(-1, bias);
      if(sig.valid)
        {
         g_statSignals++;
         string sideName = (sig.side > 0) ? "LONG" : "SHORT";
         if(sig.score < InpMinQuality)
            status = StringFormat("%s Q%d below the minimum quality (%d) - rejected",
                                  sideName, sig.score, InpMinQuality);
         else if(sig.score < InpAutoMinQuality || sig.rr < InpAutoMinRR)
            status = StringFormat("%s Q%d RR=%.2f cut by the gate (need Q%d, RR>=%g)",
                                  sideName, sig.score, sig.rr, InpAutoMinQuality, InpAutoMinRR);
         else
           {
            bool done = OpenTrade(sig);
            status = StringFormat("%s Q%d RR=%.2f -> %s", sideName, sig.score, sig.rr,
                                  done ? "TRADE OPENED" : "error/skipped");
            if(done)
               g_statTrades++;
           }
        }
     }
   Comment("Old Money Simple (", EnumToString(g_tf), ")\n",
           "HTF context: ", biasName, "\n",
           "Status: ", status);
  }
//+------------------------------------------------------------------+