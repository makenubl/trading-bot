#!/bin/bash
# Stop Order Flow Strategy Dashboard

echo "🛑 Stopping Order Flow Dashboard..."
echo ""

cd "$(dirname "$0")"

if [ -f .api_orderflow.pid ]; then
    PID=$(cat .api_orderflow.pid)

    if ps -p $PID > /dev/null; then
        echo "Stopping API server (PID: $PID)..."
        kill $PID
        sleep 1

        if ps -p $PID > /dev/null; then
            echo "Force killing..."
            kill -9 $PID
        fi

        echo "✅ API server stopped"
        rm .api_orderflow.pid
    else
        echo "⚠️  API server not running (PID $PID not found)"
        rm .api_orderflow.pid
    fi
else
    echo "⚠️  No PID file found"

    # Try to find and kill any running API server
    if pgrep -f "api_server_orderflow.py" > /dev/null; then
        echo "Found running API server processes:"
        ps aux | grep -E "api_server_orderflow.py" | grep -v grep
        echo ""
        read -p "Kill all API server processes? (yes/no): " confirm
        if [ "$confirm" = "yes" ]; then
            pkill -f "api_server_orderflow.py"
            echo "✅ All API server processes killed"
        fi
    else
        echo "No API server processes found"
    fi
fi

echo ""
echo "✅ Dashboard stopped"
