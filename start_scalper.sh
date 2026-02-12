#!/bin/bash
cd /Users/ubl/trading-bot

# Kill any existing scalper
pkill -f 'scalper_main.py' 2>/dev/null
sleep 1

# Start scalper in LIVE mode (ultra-low risk: 0.3% per trade, 1 position max)
nohup /Users/ubl/trading-bot/venv/bin/python -u scalper/scalper_main.py > scalper_live.log 2>&1 &
SPID=$!
disown $SPID
echo "Scalper LIVE PID: $SPID"
sleep 3
# Verify it's running
if kill -0 $SPID 2>/dev/null; then
    echo "Scalper is running OK"
    tail -5 /Users/ubl/trading-bot/scalper.log
else
    echo "ERROR: Scalper died!"
    tail -20 /Users/ubl/trading-bot/scalper.log
fi
