"""
Trading Bot Configuration Settings
"""
import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# =============================================================================
# API CONFIGURATION
# =============================================================================
BINANCE_API_KEY = os.getenv("BINANCE_API_KEY", "")
BINANCE_API_SECRET = os.getenv("BINANCE_API_SECRET", "")

# =============================================================================
# TELEGRAM NOTIFICATIONS
# =============================================================================
TELEGRAM_ENABLED = bool(os.getenv("TELEGRAM_BOT_TOKEN"))
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# =============================================================================
# TRADING CONFIGURATION
# =============================================================================
# Capital and leverage
STARTING_CAPITAL = float(os.getenv("STARTING_CAPITAL", 200))
LEVERAGE = int(os.getenv("LEVERAGE", 3))

# Timeframes for analysis
PRIMARY_TIMEFRAME = "15m"  # Main trading timeframe
SECONDARY_TIMEFRAME = "1h"  # Trend confirmation
HIGHER_TIMEFRAME = "4h"    # Major trend direction

# =============================================================================
# RISK MANAGEMENT
# =============================================================================
# Per-trade risk (% of capital)
RISK_PER_TRADE = 1.5  # 1.5% risk per trade

# Maximum positions
MAX_OPEN_POSITIONS = 3  # Max 3 positions at once
MAX_POSITION_SIZE_PCT = 30  # Max 30% of capital per position

# Daily limits
DAILY_LOSS_LIMIT_PCT = 4.0  # Stop trading if down 4% in a day
DAILY_PROFIT_TARGET_PCT = 6.0  # Optional: reduce risk after hitting target

# Stop loss and take profit
DEFAULT_STOP_LOSS_PCT = 2.0  # 2% stop loss
DEFAULT_TAKE_PROFIT_PCT = 4.0  # 4% take profit (2:1 R:R)
TRAILING_STOP_ENABLED = True
TRAILING_STOP_ACTIVATION_PCT = 2.0  # Activate trailing after 2% profit
TRAILING_STOP_CALLBACK_PCT = 1.0  # Trail by 1%

# =============================================================================
# STRATEGY PARAMETERS
# =============================================================================
# EMA settings
EMA_FAST = 9
EMA_MEDIUM = 21
EMA_SLOW = 50

# RSI settings
RSI_PERIOD = 14
RSI_OVERBOUGHT = 70
RSI_OVERSOLD = 30

# Bollinger Bands
BB_PERIOD = 20
BB_STD_DEV = 2.0

# MACD
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9

# ATR for volatility
ATR_PERIOD = 14

# Volume
VOLUME_MA_PERIOD = 20

# =============================================================================
# FUNDING RATE STRATEGY
# =============================================================================
# Extreme funding thresholds (for contrarian signals)
FUNDING_RATE_EXTREME_LONG = 0.1  # 0.1% = very bullish sentiment (fade)
FUNDING_RATE_EXTREME_SHORT = -0.1  # -0.1% = very bearish sentiment (fade)

# =============================================================================
# SIGNAL THRESHOLDS
# =============================================================================
MIN_SIGNAL_STRENGTH = 0.6  # Minimum combined signal strength to enter (0-1)
MIN_VOLUME_RATIO = 1.2  # Volume must be 1.2x average to confirm

# =============================================================================
# OPERATIONAL SETTINGS
# =============================================================================
# Candle fetch limits
CANDLE_LIMIT = 200  # Number of candles to fetch for analysis

# Order settings
USE_MARKET_ORDERS = True  # True for immediate execution
LIMIT_ORDER_OFFSET_PCT = 0.05  # Offset for limit orders

# Cooldown between trades on same pair
TRADE_COOLDOWN_MINUTES = 30

# Logging
LOG_LEVEL = "INFO"
LOG_TO_FILE = True
LOG_FILE_PATH = "logs/trading_bot.log"

# =============================================================================
# VALIDATION
# =============================================================================
def validate_config():
    """Validate configuration settings"""
    errors = []
    
    if not BINANCE_API_KEY or BINANCE_API_KEY == "your_api_key_here":
        errors.append("BINANCE_API_KEY not set in .env file")
    
    if not BINANCE_API_SECRET or BINANCE_API_SECRET == "your_secret_key_here":
        errors.append("BINANCE_API_SECRET not set in .env file")
    
    if STARTING_CAPITAL < 5:
        errors.append("STARTING_CAPITAL should be at least 5 USDT")
    
    if LEVERAGE < 1 or LEVERAGE > 20:
        errors.append("LEVERAGE should be between 1 and 20")
    
    if RISK_PER_TRADE > 5:
        errors.append("RISK_PER_TRADE is too high (max 5%)")
    
    return errors
