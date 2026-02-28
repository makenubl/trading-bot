#!/bin/bash
# EC2 User Data Bootstrap Script for Trading Bot
set -e
exec > /var/log/userdata.log 2>&1

# Update system
apt-get update -y
apt-get upgrade -y

# Install Python, pip, and essential tools
apt-get install -y python3 python3-venv python3-pip git unzip

# Create app directory
mkdir -p /opt/trading-bot
chown ubuntu:ubuntu /opt/trading-bot

# Install NTP for time synchronization (critical for Binance API)
apt-get install -y chrony
systemctl enable chrony
systemctl start chrony

echo "Bootstrap complete $(date)" > /opt/trading-bot/bootstrap.log
