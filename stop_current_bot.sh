#!/bin/bash
# Stop currently running bot

echo "🛑 Stopping current trading bot..."
echo ""

# Find all running Python bot processes
PIDS=$(pgrep -f "python.*main.py")

if [ -z "$PIDS" ]; then
    echo "✅ No bot processes found running"
    exit 0
fi

echo "Found bot process(es):"
ps aux | grep -E "python.*main.py" | grep -v grep
echo ""

read -p "Stop all bot processes? (yes/no): " confirm

if [ "$confirm" = "yes" ]; then
    echo "Stopping bot(s)..."
    pkill -f "python.*main.py"
    sleep 2

    # Force kill if still running
    if pgrep -f "python.*main.py" > /dev/null; then
        echo "Force killing..."
        pkill -9 -f "python.*main.py"
    fi

    echo "✅ All bot processes stopped"
else
    echo "❌ Cancelled"
fi
