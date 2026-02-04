# Crypto Futures Trading Bot

A fully automated trading bot for Binance USDT-M Perpetual Futures using a multi-factor momentum strategy.

## Features

- **Multi-Factor Strategy**: Combines trend following, momentum, mean reversion, and funding rate analysis
- **Technical Indicators**: EMA, RSI, MACD, Bollinger Bands, ATR, Stochastic, ADX
- **Risk Management**: Position sizing, stop-loss, take-profit, trailing stops, daily loss limits
- **Real-time Data**: WebSocket integration for low-latency market data
- **Telegram Notifications**: Trade alerts, daily reports, error notifications
- **Persistent State**: Saves trading state to recover from restarts

## Quick Start

### 1. Install Python 3.10+

Make sure you have Python 3.10 or higher installed.

### 2. Setup Environment

```bash
cd trading-bot

# Create virtual environment
python3 -m venv venv

# Activate virtual environment
source venv/bin/activate  # On macOS/Linux
# OR
venv\Scripts\activate     # On Windows

# Install dependencies
pip install -r requirements.txt
```

### 3. Configure API Keys

```bash
# Copy the example env file
cp .env.example .env

# Edit .env and add your Binance API keys
nano .env  # or use any text editor
```

Edit `.env` file:
```
BINANCE_API_KEY=your_actual_api_key
BINANCE_API_SECRET=your_actual_secret_key
STARTING_CAPITAL=200
LEVERAGE=3
```

### 4. Run the Bot

```bash
python main.py
```

## Configuration

### Trading Pairs

Edit `config/pairs.py` to customize which pairs to trade:

```python
TRADING_PAIRS = [
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
]
```

### Risk Settings

Edit `config/settings.py` or `.env`:

| Setting | Default | Description |
|---------|---------|-------------|
| `LEVERAGE` | 3 | Position leverage |
| `RISK_PER_TRADE` | 1.5% | Max risk per trade |
| `MAX_OPEN_POSITIONS` | 3 | Maximum concurrent positions |
| `DAILY_LOSS_LIMIT_PCT` | 4% | Stop trading if daily loss exceeds this |
| `DEFAULT_STOP_LOSS_PCT` | 2% | Default stop loss percentage |
| `DEFAULT_TAKE_PROFIT_PCT` | 4% | Default take profit (2:1 R:R) |

### Telegram Notifications (Optional)

1. Create a Telegram bot via [@BotFather](https://t.me/botfather)
2. Get your chat ID from [@userinfobot](https://t.me/userinfobot)
3. Add to `.env`:

```
TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=your_chat_id
```

## Strategy Overview

The bot uses a **Multi-Factor Momentum Strategy** that combines:

### 1. Trend Analysis (25%)
- EMA alignment (9, 21, 50)
- Price position relative to EMAs

### 2. Momentum - RSI (15%)
- Oversold/overbought detection
- RSI divergence

### 3. Momentum - MACD (15%)
- Histogram direction
- Signal line crossovers

### 4. Mean Reversion - Bollinger Bands (15%)
- Price at band extremes
- Band squeeze detection

### 5. Volume Confirmation (10%)
- Volume ratio to average
- OBV trend

### 6. Stochastic (10%)
- Crossovers from extreme zones

### 7. Funding Rate (10%)
- Fade extreme funding (contrarian)

### Signal Validation
- Minimum signal strength: 60%
- Higher timeframe trend confirmation
- Volume confirmation required

## Risk Management

- **Position Sizing**: Based on ATR and risk percentage
- **Stop Loss**: ATR-based dynamic stops
- **Trailing Stop**: Activates after 2% profit
- **Daily Loss Limit**: Stops trading if down 4%
- **Cooldown**: 30 minutes between trades on same pair
- **Correlation Filter**: Limits exposure to correlated pairs

## File Structure

```
trading-bot/
├── config/
│   ├── settings.py       # Main configuration
│   └── pairs.py          # Trading pairs config
├── core/
│   ├── exchange.py       # Binance API wrapper
│   ├── websocket_handler.py  # Real-time data
│   └── order_manager.py  # Order execution
├── indicators/
│   └── technical.py      # Technical indicators
├── strategies/
│   └── strategy.py       # Trading strategy
├── risk/
│   └── risk_manager.py   # Risk management
├── utils/
│   ├── logger.py         # Logging
│   └── notifications.py  # Telegram alerts
├── main.py               # Entry point
├── requirements.txt
└── .env.example
```

## Logs

- Console: Real-time colored output
- File: `logs/trading_bot.log` (rotated at 10MB)
- Trades: `logs/trades.log`

## Important Warnings

⚠️ **USE AT YOUR OWN RISK** - Trading involves significant risk of loss.

- Start with small capital to test
- Monitor the bot regularly
- Never invest more than you can afford to lose
- Past performance does not guarantee future results
- This is for educational purposes

## Troubleshooting

### "Insufficient balance" error
- Ensure USDT is in your **Futures** wallet, not Spot

### "API key invalid" error
- Regenerate API keys
- Ensure "Enable Futures" is checked
- Check IP restrictions

### Bot not opening trades
- Check `logs/trading_bot.log` for signal analysis
- Ensure sufficient signal strength (min 60%)
- Check daily loss limit hasn't been hit

## License

MIT License - Use at your own risk.
