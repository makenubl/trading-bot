#!/bin/bash
# =============================================================================
# AWS EC2 Deployment Script for Trading Bot
# Uploads code, builds Docker image, and starts the bot
# Usage: bash deploy/deploy-ec2.sh <EC2_PUBLIC_IP> <KEY_PATH>
# =============================================================================
set -euo pipefail

EC2_IP="${1:?Usage: $0 <EC2_PUBLIC_IP> <SSH_KEY_PATH>}"
KEY_PATH="${2:?Usage: $0 <EC2_PUBLIC_IP> <SSH_KEY_PATH>}"
REMOTE_USER="ubuntu"
REMOTE_DIR="/home/ubuntu/trading-bot"

echo "=== Deploying Trading Bot to $EC2_IP ==="

# Sync code to EC2 (exclude unnecessary files)
echo "[1/4] Uploading code..."
rsync -avz --progress \
  --exclude='.venv' \
  --exclude='__pycache__' \
  --exclude='.git' \
  --exclude='*.pyc' \
  --exclude='.env' \
  --exclude='logs/*.log' \
  --exclude='data/cache/*.parquet' \
  -e "ssh -i $KEY_PATH -o StrictHostKeyChecking=no" \
  ./ "${REMOTE_USER}@${EC2_IP}:${REMOTE_DIR}/"

# Upload .env separately if it exists
if [ -f .env ]; then
  echo "[2/4] Uploading .env..."
  scp -i "$KEY_PATH" -o StrictHostKeyChecking=no .env "${REMOTE_USER}@${EC2_IP}:${REMOTE_DIR}/.env"
else
  echo "[2/4] WARNING: No .env file found. Create one on the server."
fi

# Build and run on EC2
echo "[3/4] Building Docker image on EC2..."
ssh -i "$KEY_PATH" -o StrictHostKeyChecking=no "${REMOTE_USER}@${EC2_IP}" << 'REMOTE_SCRIPT'
cd /home/ubuntu/trading-bot

# Stop existing containers if running
sudo docker compose down 2>/dev/null || true

# Build and start
sudo docker compose up -d --build

echo ""
echo "=== Container Status ==="
sudo docker compose ps
REMOTE_SCRIPT

echo "[4/4] Deployment complete!"
echo ""
echo "Dashboard: http://${EC2_IP}:8080"
echo "SSH:       ssh -i ${KEY_PATH} ubuntu@${EC2_IP}"
echo "Logs:      ssh -i ${KEY_PATH} ubuntu@${EC2_IP} 'sudo docker logs -f trading-bot'"
