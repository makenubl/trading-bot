#!/bin/bash
set -euo pipefail
exec > /var/log/trading-bot-setup.log 2>&1

echo "=== Trading Bot EC2 Setup ==="
echo "Started at: $(date)"

# Update system
apt-get update -y
apt-get upgrade -y

# Install Docker
apt-get install -y docker.io docker-compose-v2 git unzip python3-pip
systemctl enable docker
systemctl start docker
usermod -aG docker ubuntu

# Create app directory
mkdir -p /home/ubuntu/trading-bot
chown ubuntu:ubuntu /home/ubuntu/trading-bot

echo "=== Setup complete at $(date) ==="
echo "Upload your code with: scp -r ./* ubuntu@<IP>:/home/ubuntu/trading-bot/"
