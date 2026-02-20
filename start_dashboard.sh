#!/bin/bash
# Start Order Flow Strategy Dashboard

echo "════════════════════════════════════════════════════════════"
echo "📊 Starting Order Flow Strategy Dashboard"
echo "════════════════════════════════════════════════════════════"
echo ""

cd "$(dirname "$0")"

# Check if API server is already running
if pgrep -f "api_server_orderflow.py" > /dev/null; then
    echo "✅ API server is already running"
else
    echo "🚀 Starting API server on port 5003..."

    # Activate venv if exists
    if [ -d "venv" ]; then
        source venv/bin/activate
    fi

    # Start API server in background
    python3 api_server_orderflow.py > logs/api_orderflow.log 2>&1 &
    API_PID=$!
    echo $API_PID > .api_orderflow.pid

    echo "   API Server PID: $API_PID"

    # Wait a moment for server to start
    sleep 2

    if ps -p $API_PID > /dev/null; then
        echo "   ✅ API server started successfully"
    else
        echo "   ❌ API server failed to start. Check logs/api_orderflow.log"
        exit 1
    fi
fi

echo ""
echo "════════════════════════════════════════════════════════════"
echo "✅ Dashboard Ready!"
echo "════════════════════════════════════════════════════════════"
echo ""
echo "📊 Opening dashboard in browser..."
echo ""
echo "Dashboard: file://$(pwd)/dashboard_orderflow.html"
echo "API:       http://localhost:5003"
echo ""
echo "Features:"
echo "  • Real-time capital & P&L tracking"
echo "  • Live signal analysis (why trades were/weren't taken)"
echo "  • Order flow metrics (order book, aggressive volume, liquidations)"
echo "  • Recent trades with reasons"
echo "  • Live log streaming"
echo "  • Auto-refresh every 5 seconds"
echo ""
echo "To stop dashboard:"
echo "  kill \$(cat .api_orderflow.pid)"
echo ""
echo "════════════════════════════════════════════════════════════"

# Open dashboard in default browser
if command -v open > /dev/null; then
    # macOS
    open "dashboard_orderflow.html"
elif command -v xdg-open > /dev/null; then
    # Linux
    xdg-open "dashboard_orderflow.html"
elif command -v start > /dev/null; then
    # Windows
    start "dashboard_orderflow.html"
else
    echo "Please open manually: file://$(pwd)/dashboard_orderflow.html"
fi
