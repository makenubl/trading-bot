# Scalper Bot v1.0

Fast 1m/5m scalping strategy running in parallel with the main v3.0.0 swing trader.

## Architecture
- Separate process from main bot
- Shares exchange connection module but has own risk/position management
- Uses 1m candles for entries, 5m for trend confirmation
- Targets 0.3-0.8% moves with tight 0.15-0.3% stop losses
- High frequency: scans every 3 seconds

## Running
```bash
# Run alongside main bot
nohup venv/bin/python scalper/scalper_main.py > scalper.log 2>&1 &
```
