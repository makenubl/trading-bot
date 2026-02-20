# 🎯 Order Flow Strategy v1.0 - Ultra High Probability Trading

**Target: 80%+ Win Rate | Entry Only on Perfect Setups**

---

## 📊 Strategy Philosophy

**Core Principle:** Only trade when the market shows overwhelming evidence of direction.

Instead of taking 20 mediocre trades, take 5 perfect trades.

**Approach:**
- Wait for multiple confluences (minimum 4)
- Require 75%+ confidence score
- Enter after liquidation cascades
- Follow order flow direction
- Respect HTF structure
- Trade only during volatility expansion

---

## 🔍 Data Sources (All Real-Time)

### 1. Order Book (Level 2) ✅
**What:** Top 100 bid/ask levels via WebSocket
**How:** `wss://fstream.binance.com/ws/<symbol>@depth20@100ms`
**Metrics:**
- Order book imbalance: `(bid_vol - ask_vol) / total_vol`
- Large walls: Orders 5x+ larger than average
- Imbalance history: Track changes over time

**Signal:**
- Imbalance > +30% = Bullish (strong bid support)
- Imbalance < -30% = Bearish (strong ask resistance)

### 2. Trades Tape (Time & Sales) ✅
**What:** Every market buy/sell
**How:** `wss://fstream.binance.com/ws/<symbol>@aggTrade`
**Metrics:**
- Aggressive buy volume (taker buys)
- Aggressive sell volume (taker sells)
- Buy vs sell ratio

**Signal:**
- Buy ratio > 65% = Bullish pressure
- Buy ratio < 35% = Bearish pressure

### 3. Liquidation Feed ✅
**What:** Forced liquidation events
**How:** `wss://fstream.binance.com/ws/<symbol>@forceOrder`
**Metrics:**
- Long liquidation volume
- Short liquidation volume
- Liquidation cascades

**Signal:**
- Long liquidations spike = Counter-trade LONG (best entries!)
- Short liquidations spike = Counter-trade SHORT

### 4. Cumulative Volume Delta (CVD) ✅
**What:** Running total of buy volume - sell volume
**Calculated from:** Trades tape data
**Metrics:**
- Current CVD
- CVD trend (rising/falling)
- Delta per candle

**Signal:**
- CVD rising = Accumulation (bullish)
- CVD falling = Distribution (bearish)

### 5. HTF Structure ✅
**What:** 4h trend using EMAs
**Metrics:**
- EMA20 vs EMA50
- Price vs EMAs
- Trend strength

**Signal:**
- EMA20 > EMA50 + price > EMA20 = Bullish bias
- EMA20 < EMA50 + price < EMA20 = Bearish bias

### 6. Volatility Regime ✅
**What:** ATR expansion/contraction
**Metrics:**
- ATR(14) current
- ATR(14) 20-period average
- Expansion threshold: 20%+

**Signal:**
- ATR > avg * 1.2 = Trade (expansion)
- ATR < avg * 1.2 = Hold (chop)

---

## ✅ Entry Criteria (ALL Must Be Met)

### Minimum Requirements:
1. ✅ **Confidence ≥ 75%**
2. ✅ **At least 4 confluences**
3. ✅ **HTF structure aligned**
4. ✅ **Volatility expanding (not choppy)**

### Perfect Setup Example (LONG):

```
Symbol: BTCUSDT
Confidence: 87%

Confluences (6):
1. Order book imbalance: +42% (strong bid support)
2. Aggressive buying: 71% (buyers in control)
3. Long liquidation cascade: $1.2M (counter-trade setup)
4. CVD rising: +2,847 (accumulation)
5. Large bid wall @ $43,250 (support zone)
6. HTF 4h bullish (EMA20 > EMA50)

Additional Checks:
✅ HTF structure: Bullish
✅ Volatility: ATR 1.43x average (expanding)

ACTION: LONG @ $43,500
SL: 1.5% ($42,847)
TP: 3.0% ($44,805)
R:R = 2:1
```

---

## 🚫 What Makes This Strategy NOT Trade

**Rejected Scenarios:**
- ❌ Confidence < 75%
- ❌ Less than 4 confluences
- ❌ HTF structure opposes signal
- ❌ Choppy market (ATR not expanding)
- ❌ Order flow mixed/unclear
- ❌ No liquidation cascade
- ❌ Order book balanced (no edge)

**Philosophy:** Better to miss a trade than take a mediocre one.

---

## 📈 Scoring System

### Confluence Weights:

| Confluence | Bullish Points | Bearish Points |
|-----------|----------------|----------------|
| **Order Book Imbalance** | +2 (>30%) | +2 (<-30%) |
| **Aggressive Volume** | +3 (buy >65%) | +3 (sell >65%) |
| **Liquidation Cascade** | +4 (long liqs) | +4 (short liqs) |
| **CVD Trend** | +2 (rising) | +2 (falling) |
| **Large Walls** | +1 (bid wall) | +1 (ask wall) |

### Confidence Calculation:
```python
if bullish_points > bearish_points * 1.5:  # Need clear edge
    confidence = (bullish_points / total_points) * 100
    direction = "LONG"

elif bearish_points > bullish_points * 1.5:
    confidence = (bearish_points / total_points) * 100
    direction = "SHORT"

else:
    # Mixed signals - no trade
    direction = "NEUTRAL"
```

**Minimum threshold:** 75% confidence

---

## 🎯 Risk Management

### Position Sizing:
- **Same as existing bot:** 2% risk per trade
- **Leverage:** 5x (conservative)
- **Max positions:** 3 simultaneous

### Stop Loss:
- **1.5%** (tight - we want precision)
- **Placed:** Below recent swing low (LONG) / Above swing high (SHORT)
- **No moving SL** until in profit

### Take Profit:
- **3.0%** (2:1 R:R minimum)
- **Partial TP:** 50% at 2%, rest at 3%
- **Trailing:** Activate after +2%

### Max Loss:
- **Daily:** -5% (same as existing)
- **Per trade:** -1.5% (tight SL)

---

## 🔧 Configuration

### Enable Order Flow Strategy:

**File:** `config/settings.py`
```python
# Set active strategy
ACTIVE_STRATEGY = "orderflow"  # Switch from "gpt" to "orderflow"

# Order Flow Strategy Settings
ORDERFLOW_MIN_CONFIDENCE = 75  # Minimum 75% confidence
ORDERFLOW_MIN_CONFLUENCES = 4  # Minimum 4 confirmations
ORDERFLOW_ENABLE_WS = True     # Enable WebSocket streams
```

### Start WebSocket Streams:

The strategy automatically starts WebSocket connections for:
- Order book depth
- Trades tape
- Liquidation feed

**No manual setup required!**

---

## 🚀 How to Use

### 1. Switch Strategy:
```python
# In config/settings.py
ACTIVE_STRATEGY = "orderflow"
```

### 2. Restart Bot:
```bash
cd /Users/ubl/trading-bot
kill <BOT_PID>
python3 main.py
```

### 3. Monitor Logs:
```bash
tail -f logs/trading_bot.log | grep "Order Flow"
```

**Expected logs:**
```
Order Flow Strategy v1.0 Initialized
Target: 80%+ Win Rate | Ultra High Probability Only

[BTCUSDT] Order Flow Analysis Started
[BTCUSDT] Order Flow: LONG (confidence: 87%)
✅ BTCUSDT ULTRA-HIGH PROBABILITY LONG SIGNAL
   Confidence: 87%
   Confluences: 6
   Entry: $43500 | SL: 1.5% | TP: 3.0%
   1. Order book imbalance: +42% (bullish)
   2. Aggressive buying: 71%
   3. Long liquidation cascade: $1.2M
   4. CVD rising: +2847
   5. Large bid wall @ $43250
```

---

## 📊 Expected Performance

### Target Metrics:
- **Win Rate:** 80%+ (through extreme selectivity)
- **Avg Win:** +3.0% (+$3 on $100)
- **Avg Loss:** -1.5% (-$1.5 on $100)
- **R:R:** 2:1 minimum
- **Trade Frequency:** 5-10 trades/day (quality over quantity)

### Comparison to GPT Strategy:
| Metric | GPT Strategy | Order Flow Strategy |
|--------|--------------|---------------------|
| **Win Rate** | 55-60% | 80%+ target |
| **Trades/Day** | 20-30 | 5-10 |
| **Avg Win** | +$2-3 | +$3 |
| **Avg Loss** | -$3-4 | -$1.5 |
| **Approach** | Technical analysis | Order flow + microstructure |

---

## 🧪 Testing Approach

### Phase 1: Paper Trading (1 week)
- Run alongside existing GPT strategy
- Log all signals without executing
- Verify data accuracy
- Monitor win rate

### Phase 2: Small Capital (1 week)
- $50-100 capital
- Full execution
- Track performance vs GPT
- Tune thresholds if needed

### Phase 3: Full Deployment
- Switch to order flow if:
  - Win rate > 70%
  - Avg R:R > 1.8:1
  - No major bugs

---

## ⚠️ Important Notes

### Data Requirements:
- **WebSocket connection required**
- **Real-time data streams** (order book, trades, liquidations)
- **Stable internet** (any disconnection = missed data)

### Limitations:
- **Only works on Binance Futures** (WebSocket endpoints specific to Binance)
- **Requires good latency** (order flow is time-sensitive)
- **Not suitable for slow connections** (data delays = poor signals)

### Monitoring:
- Check WebSocket connection status
- Monitor data freshness
- Verify order book updates
- Track liquidation feed

---

## 🔍 Debugging

### Check WebSocket Status:
```bash
# Check if streams are connected
lsof -i :443 | grep python
```

### View Order Flow Data:
```python
# In Python console
from strategies.orderflow_strategy import OrderFlowStrategy
strategy = OrderFlowStrategy(exchange)

# Check order book
print(strategy.analyzer.order_books['BTCUSDT'])

# Check recent trades
print(len(strategy.analyzer.recent_trades['BTCUSDT']))

# Check liquidations
print(strategy.analyzer.liquidation_pressure['BTCUSDT'])
```

### Common Issues:
1. **No signals:** Check if WebSocket streams are connected
2. **Low confidence:** Market might be choppy - strategy will wait
3. **No liquidations:** Normal - liquidations are periodic events

---

## 🎯 Summary

**What makes this strategy different:**
1. ✅ Uses **real order flow data** (not just price/volume)
2. ✅ Waits for **perfect setups** (not every setup)
3. ✅ Enters after **liquidation cascades** (best opportunities)
4. ✅ Requires **multiple confirmations** (4+ confluences)
5. ✅ **Tight risk management** (1.5% SL, 3% TP)

**Target: 80%+ win rate through extreme precision**

Only take the very best trades. Miss 95% of setups. Capture the 5% that work.

---

**Strategy Ready! Switch ACTIVE_STRATEGY to "orderflow" to activate.**
