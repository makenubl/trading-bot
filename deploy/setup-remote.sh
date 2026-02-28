#!/bin/bash
# Remote setup script - runs on EC2 after code is uploaded
set -e

cd /opt/trading-bot

# Create virtual environment (use whatever python3 is available)
PYTHON=$(command -v python3.12 || command -v python3.11 || command -v python3)
echo "Using Python: $PYTHON"
$PYTHON -m venv venv
source venv/bin/activate

# Install dependencies
pip install --upgrade pip
pip install -r requirements.txt

# Create logs directory
mkdir -p logs

# Install systemd services
sudo cp deploy/trading-bot.service /etc/systemd/system/
sudo cp deploy/trading-dashboard.service /etc/systemd/system/
sudo systemctl daemon-reload

# Enable services to start on boot
sudo systemctl enable trading-bot
sudo systemctl enable trading-dashboard

# Start services
sudo systemctl start trading-bot
sudo systemctl start trading-dashboard

echo ""
echo "========================================"
echo "  Trading Bot Deployed Successfully!"
echo "========================================"
echo ""
echo "Bot status:       sudo systemctl status trading-bot"
echo "Dashboard status: sudo systemctl status trading-dashboard"
echo "Bot logs:         tail -f /opt/trading-bot/logs/trading_bot.log"
echo "Dashboard logs:   tail -f /opt/trading-bot/logs/dashboard.log"
echo ""
echo "Restart bot:      sudo systemctl restart trading-bot"
echo "Stop bot:         sudo systemctl stop trading-bot"
echo ""
