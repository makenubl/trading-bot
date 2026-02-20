#!/bin/bash
# Start Order Flow Strategy - $10 Live Test
# Created: 2026-02-16

echo "════════════════════════════════════════════════════════════"
echo "🚀 Order Flow Strategy - $10 Live Test"
echo "════════════════════════════════════════════════════════════"
echo ""

# Navigate to project directory
cd "$(dirname "$0")"

# Check if already running
if pgrep -f "python.*main.py.*orderflow" > /dev/null; then
    echo "⚠️  Order Flow Strategy is already running!"
    echo ""
    echo "Process details:"
    ps aux | grep -E "python.*main.py" | grep -v grep
    echo ""
    echo "To stop: pkill -f 'python.*main.py'"
    exit 1
fi

# Backup current state
echo "📦 Creating backup..."
BACKUP_DIR="backups/before_orderflow_test_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$BACKUP_DIR"
cp data/risk_state.json "$BACKUP_DIR/" 2>/dev/null || echo "No risk_state.json to backup"
cp data/trading_bot.db "$BACKUP_DIR/" 2>/dev/null || echo "No trading_bot.db to backup"
echo "   ✅ Backup saved to: $BACKUP_DIR"
echo ""

# Load environment
echo "⚙️  Loading configuration..."
if [ ! -f .env.orderflow_live_test ]; then
    echo "❌ Error: .env.orderflow_live_test not found!"
    exit 1
fi

# Copy API credentials from main .env
if [ -f .env ]; then
    echo "   Loading API credentials from .env..."
    grep -E "^(BINANCE_API_KEY|BINANCE_SECRET|TELEGRAM_BOT_TOKEN|TELEGRAM_CHAT_ID)" .env >> .env.orderflow_live_test
fi

source .env.orderflow_live_test
echo "   ✅ Configuration loaded"
echo ""

# Display test parameters
echo "📊 Test Parameters:"
echo "   Capital: \$${INITIAL_CAPITAL}"
echo "   Max Daily Loss: \$${MAX_DAILY_LOSS_AMOUNT} (${MAX_DAILY_LOSS_PCT}%)"
echo "   Position Size: ${POSITION_SIZE_MULTIPLIER} ($(echo "$INITIAL_CAPITAL * $POSITION_SIZE_MULTIPLIER" | bc))"
echo "   Max Positions: ${MAX_OPEN_POSITIONS}"
echo "   Max Daily Trades: ${MAX_DAILY_TRADES}"
echo "   Stop Loss: ${ORDERFLOW_STOP_LOSS_PCT}%"
echo "   Take Profit: ${ORDERFLOW_TAKE_PROFIT_PCT}%"
echo ""

# Confirm start
echo "⚠️  WARNING: This will start REAL MONEY trading!"
echo ""
read -p "Continue? (yes/no): " confirm

if [ "$confirm" != "yes" ]; then
    echo "❌ Cancelled"
    exit 0
fi

echo ""
echo "════════════════════════════════════════════════════════════"
echo "🚀 Starting Order Flow Strategy..."
echo "════════════════════════════════════════════════════════════"
echo ""

# Activate virtual environment
if [ -d "venv" ]; then
    source venv/bin/activate
fi

# Start bot in background
python3 main.py >> logs/orderflow_\$10_test.log 2>&1 &
BOT_PID=$!

# Save PID
echo $BOT_PID > .orderflow_test.pid

echo "✅ Bot started!"
echo ""
echo "Process ID: $BOT_PID"
echo "Log file: logs/orderflow_\$10_test.log"
echo ""

# Wait a moment to check if it's running
sleep 3

if ps -p $BOT_PID > /dev/null; then
    echo "✅ Bot is running successfully"
    echo ""
    echo "════════════════════════════════════════════════════════════"
    echo "📊 Monitoring Commands:"
    echo "════════════════════════════════════════════════════════════"
    echo "View logs:     tail -f logs/orderflow_\$10_test.log"
    echo "Check status:  ps -p $BOT_PID"
    echo "Stop bot:      kill $BOT_PID"
    echo ""
    echo "📈 Show recent logs (last 50 lines):"
    echo "════════════════════════════════════════════════════════════"
    tail -50 logs/orderflow_\$10_test.log
    echo ""
    echo "════════════════════════════════════════════════════════════"
    echo "🎯 Test is running! Monitor logs for signals and trades."
    echo "════════════════════════════════════════════════════════════"
else
    echo "❌ Bot failed to start. Check logs:"
    tail -20 logs/orderflow_\$10_test.log
    exit 1
fi
