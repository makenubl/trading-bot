# 🚀 Order Flow Strategy - $10 Live Test Guide

**Created:** February 16, 2026
**Capital:** $10.00
**Strategy:** Order Flow Ultra-Precision (v1.0)
**Target Win Rate:** 75-85%

---

## ⚠️ Important: Why No Backtesting?

**Order Flow Strategy CANNOT be backtested** because it requires:
- ✅ Real-time order book depth (not in historical data)
- ✅ Live trades tape (taker buy/sell pressure)
- ✅ Liquidation events (not stored historically)
- ✅ Order book imbalance changes (real-time only)

**Historical data only has:** OHLCV (Open, High, Low, Close, Volume)

**Solution:** Forward testing with real money but strict risk controls.

---

## 💰 Test Configuration

### Capital & Risk
- **Initial Capital:** $10.00
- **Position Size:** $8.00 per trade (80%)
- **Max Daily Loss:** $2.00 (20% of capital) → **Bot auto-stops**
- **Max Open Positions:** 1 (only one trade at a time)
- **Max Daily Trades:** 5

### Strategy Parameters
- **Min Confidence:** 75%
- **Min Confluences:** 4 (out of 7 data sources)
- **Stop Loss:** 1.5% (tight!)
- **Take Profit:** 3.0% (2:1 risk/reward)
- **Max Hold Time:** 24 hours

### Risk per Trade
- **Entry:** $8.00
- **Risk:** $8.00 × 1.5% = **$0.12 per trade**
- **Reward:** $8.00 × 3.0% = **$0.24 per trade**

**At 75% win rate:**
- 3 wins: +$0.72
- 1 loss: -$0.12
- **Net: +$0.60 per 4 trades**

---

## 🚀 How to Start

### Step 1: Verify Setup
```bash
cd /Users/ubl/trading-bot

# Test WebSocket connections (30 seconds)
python3 test_orderflow.py BTCUSDT 30
```

**Expected:** All connections show "✅ CONNECTED"

### Step 2: Check Current Bot Status
```bash
# Check if any bot is already running
ps aux | grep "python.*main.py"

# If running, decide:
# - Stop it: pkill -f "python.*main.py"
# - Or run Order Flow in parallel (different capital)
```

### Step 3: Start $10 Test
```bash
# Start the test
./start_orderflow_test.sh
```

**It will:**
1. Create backup of current data
2. Load configuration
3. Show test parameters
4. Ask for confirmation: **Type "yes" to start**
5. Start bot in background
6. Show initial logs

### Step 4: Monitor Live
```bash
# View live logs
tail -f logs/orderflow_$10_test.log

# Check status anytime
./check_orderflow_status.sh

# Stop bot
./stop_orderflow_test.sh
```

---

## 📊 What to Expect

### Signal Frequency
- **High volatility:** 3-5 signals per day
- **Low volatility:** 0-2 signals per day
- **Average:** 2-3 trades per day

**This is normal!** Strategy is ultra-selective.

### Log Patterns to Look For

**Signal Generated:**
```
[BTCUSDT] OrderFlow Signal: LONG | Confidence: 82% | Confluences: 5
  ✅ Order book imbalance: +38% (bullish)
  ✅ Aggressive buying: 74%
  ✅ Long liquidations spike detected
  ✅ CVD rising trend
  ✅ HTF structure: BULLISH
```

**Signal Rejected (Most Common):**
```
[BTCUSDT] Signal rejected: Confidence 62% < 75%
[ETHUSDT] Signal rejected: Only 3 confluences (need 4+)
[SOLUSDT] Signal rejected: HTF bearish, signal bullish
```

**Trade Opened:**
```
✅ LONG BTCUSDT @ $43,250
   Size: $8.00
   Stop Loss: $42,602 (-1.5%)
   Take Profit: $44,548 (+3.0%)
```

**Trade Closed:**
```
✅ CLOSED BTCUSDT: +$0.24 (+3.0%)
   Entry: $43,250 | Exit: $44,548
   Duration: 2h 15m
```

---

## 📈 Monitoring Commands

### Real-Time Monitoring
```bash
# Live logs (Ctrl+C to exit)
tail -f logs/orderflow_$10_test.log

# Status dashboard (updates on each run)
./check_orderflow_status.sh

# Watch logs with auto-refresh (every 5s)
watch -n 5 tail -50 logs/orderflow_$10_test.log
```

### Performance Check
```bash
# Quick P&L check
python3 << 'EOF'
import json
with open('data/risk_state.json') as f:
    state = json.load(f)
current = state['current_capital']
pnl = current - 10.0
print(f"Capital: ${current:.2f} | P&L: ${pnl:+.2f} ({pnl/10*100:+.1f}%)")
EOF
```

### Trade History
```bash
# All Order Flow trades
python3 << 'EOF'
import sqlite3
conn = sqlite3.connect('data/trading_bot.db')
cursor = conn.cursor()
cursor.execute("""
    SELECT entry_time, symbol, side, entry_price, exit_price, pnl
    FROM trades
    WHERE strategy = 'OrderFlowStrategy'
    ORDER BY entry_time DESC
    LIMIT 20
""")
for row in cursor.fetchall():
    print(f"{row[0]} | {row[1]} {row[2]} | Entry: ${row[3]:.2f} Exit: ${row[4]:.2f} | P&L: ${row[5]:+.2f}")
conn.close()
EOF
```

---

## 🛑 Emergency Stop Conditions

### Automatic Stops (Built-in)
1. **Daily loss ≥ $2.00** → Bot stops immediately
2. **Capital drops below $8.00** → No new trades
3. **5 trades in one day** → No more trades today

### Manual Stop
```bash
./stop_orderflow_test.sh
```

### Force Stop (if script fails)
```bash
# Find PID
ps aux | grep "python.*main.py"

# Kill process
kill <PID>

# Or kill all bots
pkill -f "python.*main.py"
```

---

## ✅ Success Criteria (After 10+ Trades)

| Metric | Target | Status |
|--------|--------|--------|
| Win Rate | ≥ 70% | 🎯 Monitor |
| Total P&L | Positive | 💰 Monitor |
| Avg P&L/Trade | ≥ $0.10 | 📊 Monitor |
| Max Drawdown | < $3.00 | 🛡️ Monitor |

**If all criteria met after 10-20 trades:** ✅ Scale up capital
**If win rate < 65% after 20 trades:** ⚠️ Stop and investigate

---

## 🔧 Troubleshooting

### Issue 1: No Signals Generated
**Problem:** Bot runs but never opens trades
**Cause:** Ultra-selective strategy waiting for perfect setup
**Solution:** This is NORMAL. Check logs for rejection reasons:
```bash
grep "Signal rejected" logs/orderflow_$10_test.log | tail -20
```

**If you see:**
- "Confidence XX% < 75%" → Market conditions not strong enough
- "Only X confluences" → Not enough confirmations
- "HTF bearish" → Higher timeframe not aligned

**Action:** Wait patiently. Strategy may only trade 1-3 times per day.

### Issue 2: WebSocket Disconnections
**Problem:** "WebSocket connection closed" in logs
**Cause:** Network issues or Binance maintenance
**Solution:** Auto-reconnect is built-in (5s delay)

**If persistent:**
```bash
# Restart bot
./stop_orderflow_test.sh
./start_orderflow_test.sh
```

### Issue 3: Orders Not Filling
**Problem:** Signal generated but no order executed
**Cause:** Insufficient capital or API error
**Check:**
```bash
# Verify capital
python3 -c "import json; f=open('data/risk_state.json'); print(json.load(f)['current_capital']); f.close()"

# Check API connection
python3 -c "from core.exchange import BinanceExchange; print(BinanceExchange().client.ping())"
```

### Issue 4: Bot Crashed
**Problem:** Bot process not running but no error shown
**Check logs:**
```bash
tail -100 logs/orderflow_$10_test.log
```

**Restart:**
```bash
./start_orderflow_test.sh
```

---

## 📊 Expected Timeline

### Day 1 (First 24 Hours)
- **Trades:** 0-3 (low frequency is normal)
- **Focus:** Verify WebSocket connections stable
- **Monitor:** Signal rejection reasons

### Day 2-3
- **Trades:** 3-8 total
- **Focus:** Track win rate trend
- **Monitor:** P&L progression

### After 10 Trades
- **Evaluate:** Win rate, P&L, max drawdown
- **Decide:** Continue, adjust, or stop

### After 20 Trades (Statistically Significant)
- **Assess:** Performance meets targets?
- **If YES:** Scale up capital to $50-100
- **If NO:** Investigate logs, adjust parameters

---

## 🎯 Next Steps Based on Results

### Scenario 1: Win Rate 75%+, P&L > $2
**Action:** ✅ SCALE UP
```bash
# Stop test
./stop_orderflow_test.sh

# Update capital in .env.orderflow_live_test
# Change: INITIAL_CAPITAL=50.0

# Restart with more capital
./start_orderflow_test.sh
```

### Scenario 2: Win Rate 60-74%, P&L Positive
**Action:** ⚠️ CONTINUE MONITORING
- Need more data (20-30 trades)
- Strategy may need tuning

### Scenario 3: Win Rate < 60% or P&L < -$1
**Action:** 🛑 STOP & INVESTIGATE
```bash
./stop_orderflow_test.sh

# Review all trades
python3 << 'EOF'
import sqlite3
conn = sqlite3.connect('data/trading_bot.db')
cursor = conn.cursor()
cursor.execute("SELECT * FROM trades WHERE strategy = 'OrderFlowStrategy'")
for row in cursor.fetchall():
    print(row)
conn.close()
EOF

# Check logs for patterns
grep "CLOSED" logs/orderflow_$10_test.log
```

**Possible adjustments:**
- Increase `ORDERFLOW_MIN_CONFIDENCE` to 80% (fewer but better trades)
- Increase `ORDERFLOW_MIN_CONFLUENCES` to 5 (more selective)
- Focus on high-volume pairs only (BTC, ETH)

---

## 📞 Quick Reference

### Start Test
```bash
./start_orderflow_test.sh
```

### Check Status
```bash
./check_orderflow_status.sh
```

### View Logs
```bash
tail -f logs/orderflow_$10_test.log
```

### Stop Test
```bash
./stop_orderflow_test.sh
```

### Files Created
- `.env.orderflow_live_test` - Configuration
- `start_orderflow_test.sh` - Start script
- `stop_orderflow_test.sh` - Stop script
- `check_orderflow_status.sh` - Status checker
- `logs/orderflow_$10_test.log` - Log file
- `.orderflow_test.pid` - Process ID (when running)
- `backups/before_orderflow_test_*` - Backup folder

---

## 💡 Pro Tips

1. **Be Patient:** Strategy is designed for quality, not quantity
2. **Trust the Process:** No signal for hours? That's by design
3. **Don't Panic:** One loss doesn't mean failure (need 20+ trades)
4. **Monitor Reasons:** Check WHY signals are rejected in logs
5. **Stay Calm:** $10 test is for learning, not profit

---

## ⚠️ Final Safety Check

Before starting:
- [ ] Verified WebSocket test passes
- [ ] Checked current bot status
- [ ] Confirmed $10 capital is acceptable loss
- [ ] Telegram notifications configured (optional)
- [ ] Understand strategy may not trade for hours
- [ ] Ready to monitor for 24-48 hours

**When ready:**
```bash
./start_orderflow_test.sh
```

---

**Remember:** This is a forward test, not backtest. Real market conditions, real capital, real results.

**Target:** 75%+ win rate → If achieved → Scale up capital
**Risk:** Max $2 loss (20%) → Bot auto-stops
**Timeframe:** 3-5 days for 20+ trades → Statistical significance
