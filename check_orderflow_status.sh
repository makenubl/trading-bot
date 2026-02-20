#!/bin/bash
# Check Order Flow Strategy Status

echo "════════════════════════════════════════════════════════════"
echo "📊 Order Flow Strategy - Live Status"
echo "════════════════════════════════════════════════════════════"
echo ""

# Check if running
if [ -f .orderflow_test.pid ]; then
    PID=$(cat .orderflow_test.pid)

    if ps -p $PID > /dev/null; then
        echo "✅ Bot is RUNNING (PID: $PID)"

        # Show process info
        echo ""
        echo "Process Info:"
        ps -p $PID -o pid,pcpu,pmem,etime,command | tail -1
    else
        echo "❌ Bot is NOT RUNNING (stale PID: $PID)"
        rm .orderflow_test.pid
        exit 1
    fi
else
    echo "⚠️  No PID file found"

    # Check if any bot is running
    if pgrep -f "python.*main.py" > /dev/null; then
        echo "⚠️  Found bot process(es) but no PID file:"
        ps aux | grep -E "python.*main.py" | grep -v grep
    else
        echo "❌ Bot is NOT RUNNING"
        exit 1
    fi
fi

echo ""
echo "════════════════════════════════════════════════════════════"
echo "💰 Current Performance"
echo "════════════════════════════════════════════════════════════"

python3 << 'EOF'
import sqlite3
import json
from datetime import datetime

try:
    # Load current capital
    with open('data/risk_state.json') as f:
        state = json.load(f)

    current_capital = state.get('current_capital', 10.0)
    pnl = current_capital - 10.0
    pnl_pct = (pnl / 10.0) * 100

    print(f"Initial Capital: $10.00")
    print(f"Current Capital: ${current_capital:.2f}")
    print(f"P&L:             ${pnl:+.2f} ({pnl_pct:+.1f}%)")

    # Color-coded status
    if pnl > 0:
        print(f"Status:          ✅ PROFITABLE")
    elif pnl < -2:
        print(f"Status:          ⚠️  LOSS LIMIT APPROACHING (${-2 - pnl:.2f} from stop)")
    else:
        print(f"Status:          ⚪ IN PROGRESS")

    print("")

    # Load trade statistics
    conn = sqlite3.connect('data/trading_bot.db')
    cursor = conn.cursor()

    # Today's trades
    cursor.execute("""
        SELECT
            COUNT(*) as total,
            SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins,
            SUM(pnl) as total_pnl
        FROM trades
        WHERE strategy = 'OrderFlowStrategy'
        AND date(entry_time) = date('now')
    """)

    result = cursor.fetchone()
    if result and result[0] > 0:
        total, wins, total_pnl = result
        losses = total - wins
        win_rate = (wins / total) * 100

        print("Today's Statistics:")
        print(f"   Trades: {total} ({wins}W / {losses}L)")
        print(f"   Win Rate: {win_rate:.1f}%")
        print(f"   P&L: ${total_pnl:+.2f}")
    else:
        print("Today's Statistics:")
        print("   No trades yet today")

    print("")

    # All-time stats
    cursor.execute("""
        SELECT
            COUNT(*) as total,
            SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins,
            SUM(pnl) as total_pnl,
            AVG(pnl) as avg_pnl
        FROM trades
        WHERE strategy = 'OrderFlowStrategy'
    """)

    result = cursor.fetchone()
    if result and result[0] > 0:
        total, wins, total_pnl, avg_pnl = result
        losses = total - wins
        win_rate = (wins / total) * 100

        print("All-Time Statistics:")
        print(f"   Total Trades: {total}")
        print(f"   Win Rate: {win_rate:.1f}% ({wins}W / {losses}L)")
        print(f"   Total P&L: ${total_pnl:+.2f}")
        print(f"   Avg P&L/Trade: ${avg_pnl:+.2f}")

        # Check if meeting target
        if total >= 10:
            if win_rate >= 75:
                print(f"   ✅ TARGET MET: Win rate {win_rate:.1f}% ≥ 75%")
            else:
                print(f"   ⚠️  Below target: Win rate {win_rate:.1f}% < 75%")
    else:
        print("All-Time Statistics:")
        print("   No trades executed yet")

    print("")

    # Open positions
    cursor.execute("""
        SELECT symbol, side, entry_price, entry_time
        FROM trades
        WHERE exit_time IS NULL
        AND strategy = 'OrderFlowStrategy'
    """)

    open_positions = cursor.fetchall()
    if open_positions:
        print("Open Positions:")
        for symbol, side, entry_price, entry_time in open_positions:
            print(f"   {symbol}: {side} @ ${entry_price:.4f} (opened {entry_time})")
    else:
        print("Open Positions: None")

    conn.close()

except Exception as e:
    print(f"Error: {e}")

EOF

echo ""
echo "════════════════════════════════════════════════════════════"
echo "📝 Recent Log Entries (last 20 lines)"
echo "════════════════════════════════════════════════════════════"

if [ -f logs/orderflow_\$10_test.log ]; then
    tail -20 logs/orderflow_\$10_test.log
else
    echo "⚠️  Log file not found"
fi

echo ""
echo "════════════════════════════════════════════════════════════"
echo "Commands:"
echo "   View live logs:  tail -f logs/orderflow_\$10_test.log"
echo "   Stop bot:        ./stop_orderflow_test.sh"
echo "   Refresh status:  ./check_orderflow_status.sh"
echo "════════════════════════════════════════════════════════════"
