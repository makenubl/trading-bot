#!/bin/bash
# Quick launcher for v2.3.0 test bot with Claude

cd /Users/ubl/trading-bot
source venv/bin/activate
set -a
source .env.test
set +a
python main.py
