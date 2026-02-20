#!/bin/bash
# Stop Order Flow Strategy Test

echo "🛑 Stopping Order Flow Strategy Test..."
echo ""

if [ -f .orderflow_test.pid ]; then
    PID=$(cat .orderflow_test.pid)

    if ps -p $PID > /dev/null; then
        echo "Found bot process: $PID"
        kill $PID
        sleep 2

        if ps -p $PID > /dev/null; then
            echo "⚠️  Force killing..."
            kill -9 $PID
        fi

        echo "✅ Bot stopped"
        rm .orderflow_test.pid
    else
        echo "⚠️  Bot is not running (PID $PID not found)"
        rm .orderflow_test.pid
    fi
else
    echo "⚠️  No PID file found"

    # Try to find and kill any running orderflow process
    if pgrep -f "python.*main.py" > /dev/null; then
        echo "Found running bot processes:"
        ps aux | grep -E "python.*main.py" | grep -v grep
        echo ""
        read -p "Kill all bot processes? (yes/no): " confirm
        if [ "$confirm" = "yes" ]; then
            pkill -f "python.*main.py"
            echo "✅ All bot processes killed"
        fi
    else
        echo "No bot processes found"
    fi
fi

echo ""
echo "📊 Final Statistics:"
python3 << 'EOF'
import sqlite3
import json
from datetime import datetime

try:
    # Load final capital
    with open('data/risk_state.json') as f:
        state = json.load(f)

    current_capital = state.get('current_capital', 10.0)
    pnl = current_capital - 10.0
    pnl_pct = (pnl / 10.0) * 100

    print(f"   Initial Capital: $10.00")
    print(f"   Final Capital:   ${current_capital:.2f}")
    print(f"   P&L:             ${pnl:+.2f} ({pnl_pct:+.1f}%)")
    print("")

    # Load trade statistics
    conn = sqlite3.connect('data/trading_bot.db')
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            COUNT(*) as total,
            SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins,
            SUM(pnl) as total_pnl,
            AVG(pnl) as avg_pnl,
            MAX(pnl) as best,
            MIN(pnl) as worst
        FROM trades
        WHERE strategy = 'OrderFlowStrategy'
    """)

    result = cursor.fetchone()
    if result and result[0] > 0:
        total, wins, total_pnl, avg_pnl, best, worst = result
        losses = total - wins
        win_rate = (wins / total) * 100

        print("   Trade Statistics:")
        print(f"      Total Trades: {total}")
        print(f"      Wins: {wins} | Losses: {losses}")
        print(f"      Win Rate: {win_rate:.1f}%")
        print(f"      Total P&L: ${total_pnl:.2f}")
        print(f"      Avg P&L: ${avg_pnl:.2f}")
        print(f"      Best Trade: ${best:.2f}")
        print(f"      Worst Trade: ${worst:.2f}")
    else:
        print("   No trades executed")

    conn.close()

except Exception as e:
    print(f"   Error loading statistics: {e}")

EOF

echo ""
echo "✅ Test stopped"
