# 📊 Order Flow Strategy Dashboard - Quick Start

**Local real-time monitoring dashboard for your $10 trading bot test**

---

## ✨ Features

### Real-Time Monitoring (Updates every 5 seconds)
- 💰 **Capital & P&L Tracking** - Live updates, color-coded profit/loss
- 🎯 **Signal Analysis** - See WHY trades were taken or rejected
- 📊 **Order Flow Metrics** - Order book imbalance, aggressive volume, liquidations
- 📈 **Recent Trades** - Last 10 trades with P&L, duration, exit reasons
- 📊 **Open Positions** - Live tracking of active trades
- 📝 **Live Logs** - Last 50 log lines with auto-scroll

### Alert System
- ⚠️ Risk limit warnings when approaching $2 max loss
- ✅ Win rate target achievement notifications
- 🛑 Bot status alerts (running/stopped)

---

## 🚀 How to Start (2 Commands)

### 1. Start the Dashboard
```bash
cd /Users/ubl/trading-bot
./start_dashboard.sh
```

**This will:**
- Start API server on port 5003
- Open dashboard in your browser automatically
- Begin monitoring your $10 test

### 2. Start the Trading Bot
```bash
./start_orderflow_test.sh
```

**That's it!** The dashboard will now show live data from your bot.

---

## 📊 Dashboard Sections Explained

### Stats Cards (Top)
1. **Current Capital** - Your live account balance
   - Shows initial vs current capital
   - Updates every 5 seconds

2. **Total P&L** - Profit/Loss tracker
   - Green = Profitable
   - Red = Loss
   - Shows dollar amount and percentage

3. **Trades** - Trade counter
   - Total trades executed
   - Wins vs Losses breakdown

4. **Win Rate** - Success percentage
   - Shows current win rate
   - Highlights when target (75%+) is met
   - Shows progress toward 10 trades (statistical significance)

### Open Positions
- Real-time tracking of active trades
- Shows entry price, stop loss, take profit
- Position value and opening time

### Signal Analysis (The Most Important Section!)
**This shows WHY the bot took or didn't take a trade:**

**Signal Generated (Blue):**
```
✅ SIGNAL GENERATED
BTCUSDT • LONG
Confidence: 82% • Confluences: 5

✅ Order book imbalance: +38% (bullish)
✅ Aggressive buying: 74%
✅ Long liquidations spike detected
✅ CVD rising trend
✅ HTF structure: BULLISH
```

**Signal Rejected (Orange):**
```
❌ REJECTED
ETHUSDT
Confidence 62% < 75%
```

**Common rejection reasons:**
- "Confidence XX% < 75%" → Not strong enough
- "Only X confluences" → Need 4+ confirmations
- "HTF bearish, signal bullish" → Higher timeframe misalignment
- "Volatility not expanding" → Market too choppy

### Recent Trades
- Last 10 closed trades
- Shows entry/exit prices, P&L, duration
- Exit reason (TP hit, SL hit, timeout, etc.)

### Live Logs
- Real-time log streaming
- Color-coded by severity (info, warning, error, success)
- Auto-scrolls to latest entries
- Shows order flow calculations and decisions

---

## 🔍 What to Look For

### During First Hour
- ✅ **WebSocket connections stable** - Check logs for "Order Book: CONNECTED"
- ✅ **Signal analysis appearing** - Even if rejected, shows bot is working
- ⚠️ **No signals for 1-2 hours** - NORMAL for ultra-selective strategy

### After First Trade
- ✅ **Trade appears in Recent Trades** with proper P&L
- ✅ **Capital updated** correctly
- ✅ **Confluence reasons** made sense (check Signal Analysis)

### After 5-10 Trades
- ✅ **Win rate trending toward 75%+**
- ✅ **P&L positive** or break-even
- ✅ **Average trade duration** reasonable (< 24h)
- ⚠️ **If win rate < 60%** - Check rejection reasons, may need tuning

---

## 🎯 Understanding Signal Rejection

**Most signals will be rejected!** This is by design.

### Good Rejections (Strategy Working)
```
❌ Confidence 68% < 75%
```
→ Setup wasn't strong enough. Good!

```
❌ Only 3 confluences (need 4+)
```
→ Not enough confirmations. Good!

```
❌ HTF bearish, signal bullish
```
→ Higher timeframe not aligned. Good!

### Bad Rejections (Possible Issue)
```
❌ No order book data available
```
→ WebSocket connection issue. Check logs.

```
❌ API error: Insufficient capital
```
→ Check capital in risk_state.json

**Expected:** 80-90% of signals rejected. Only perfect setups pass.

---

## 📱 Monitoring Workflow

### Quick Check (30 seconds)
1. Open dashboard: `./start_dashboard.sh`
2. Check bot status (green = running)
3. Check capital and P&L
4. Check if any new trades

### Deep Analysis (5 minutes)
1. Open dashboard
2. Review Signal Analysis section
   - How many signals analyzed?
   - Why were they rejected?
   - Any patterns?
3. Review Recent Trades
   - Exit reasons making sense?
   - P&L distribution reasonable?
4. Scroll through Live Logs
   - Any errors or warnings?
   - Order flow calculations working?

### Daily Review (10 minutes)
1. Check performance:
   ```bash
   ./check_orderflow_status.sh
   ```
2. Review dashboard statistics
3. Compare win rate to target (75%+)
4. Decide: Continue, adjust, or stop

---

## 🛠️ Troubleshooting

### Dashboard not loading
**Problem:** Blank page or "Cannot connect"
**Solution:**
```bash
# Check if API server is running
ps aux | grep "api_server_orderflow.py"

# Restart dashboard
./stop_dashboard.sh
./start_dashboard.sh
```

### Dashboard shows "Bot NOT running"
**Problem:** Orange alert "Bot is NOT running"
**Solution:**
```bash
# Start the trading bot
./start_orderflow_test.sh
```

### No signals appearing
**Problem:** Signal Analysis section empty
**Solution:**
- Check logs: `tail -50 logs/orderflow_$10_test.log`
- Verify WebSocket connections: `python3 test_orderflow.py BTCUSDT 30`
- Wait longer - strategy is ultra-selective (may take hours)

### Data not updating
**Problem:** Stats frozen, not refreshing
**Solution:**
- Refresh browser (F5 or Cmd+R)
- Check API server: `curl http://localhost:5003/api/health`
- Restart dashboard if needed

---

## 🎛️ Dashboard Controls

### Auto-Refresh
- Dashboard updates **every 5 seconds** automatically
- No manual refresh needed
- Real-time log streaming

### Manual Refresh
- Press **F5** or **Cmd+R** to force refresh
- Useful if data seems stale

### Logs Auto-Scroll
- Logs auto-scroll to bottom when new entries arrive
- Scroll up to read older entries
- Scroll to bottom to re-enable auto-scroll

---

## 🔧 Advanced Usage

### View API Data Directly
```bash
# Bot status
curl http://localhost:5003/api/orderflow/status | python3 -m json.tool

# Signal analysis
curl http://localhost:5003/api/orderflow/signals | python3 -m json.tool

# Recent logs
curl http://localhost:5003/api/orderflow/logs?lines=20 | python3 -m json.tool
```

### Run Multiple Dashboards
```bash
# If running multiple bots, each can have its own dashboard
# Just change the port in api_server_orderflow.py
```

### Export Data
```bash
# Capital over time
python3 -c "import json; print(json.load(open('data/risk_state.json'))['current_capital'])"

# Trade history
sqlite3 data/trading_bot.db "SELECT * FROM trades WHERE strategy = 'OrderFlowStrategy'"
```

---

## 📊 Dashboard Interpretation Guide

### Healthy Test Indicators
- ✅ Bot status: Green "Bot is running"
- ✅ Capital: Stable or increasing
- ✅ Win rate: Trending toward 75%+
- ✅ Signals: Mix of generated and rejected (mostly rejected is good!)
- ✅ Logs: No errors, normal INFO messages

### Warning Signs
- ⚠️ Capital: Dropping quickly
- ⚠️ Win rate: < 50% after 10+ trades
- ⚠️ Signals: All rejected for hours (WebSocket issue?)
- ⚠️ Logs: Frequent errors or warnings

### Critical Issues
- 🛑 Bot status: Red "Bot is NOT running"
- 🛑 Capital: Approaching -$2.00 (auto-stop trigger)
- 🛑 Errors: "WebSocket connection closed" repeatedly
- 🛑 No data: Dashboard can't connect to API

---

## 🎯 Quick Commands

### Start Everything
```bash
./start_dashboard.sh        # Start dashboard
./start_orderflow_test.sh   # Start bot
```

### Monitor
```bash
# Via dashboard (recommended)
open dashboard_orderflow.html

# Via terminal
./check_orderflow_status.sh

# Via logs
tail -f logs/orderflow_$10_test.log
```

### Stop Everything
```bash
./stop_orderflow_test.sh    # Stop bot
./stop_dashboard.sh         # Stop dashboard
```

---

## 📁 Files

| File | Purpose |
|------|---------|
| `dashboard_orderflow.html` | Dashboard UI (single file, no npm needed!) |
| `api_server_orderflow.py` | API server (Flask, port 5003) |
| `start_dashboard.sh` | Start dashboard + API server |
| `stop_dashboard.sh` | Stop dashboard + API server |
| `logs/api_orderflow.log` | API server logs |
| `.api_orderflow.pid` | API server process ID |

---

## 💡 Pro Tips

1. **Keep dashboard open in a separate tab/window** - Monitor while doing other work

2. **Check Signal Analysis first** - Understand WHY before looking at trades

3. **Don't panic if no trades for hours** - Ultra-selective strategy is designed this way

4. **Watch rejection reasons** - If same reason repeatedly, might need tuning

5. **Trust the metrics over feelings** - After 10+ trades, data tells the story

6. **Use both dashboard and terminal** - Dashboard for visuals, terminal for details

7. **Take screenshots** - Document interesting signals or patterns for later analysis

---

## 🎉 You're Ready!

**Start monitoring your $10 test:**

```bash
# Terminal 1: Start dashboard
./start_dashboard.sh

# Terminal 2: Start bot
./start_orderflow_test.sh

# Dashboard will open in browser automatically
# Updates every 5 seconds
# Shows WHY trades were/weren't taken
```

**Watch the magic happen!** 🚀

---

**Questions?** Check logs or review Signal Analysis section for clues.
