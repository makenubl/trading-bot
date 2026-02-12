"""
Trading Bot Configuration Settings - ULTRA LOW RISK + CONTINUOUS LEARNING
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
LEVERAGE = int(os.getenv("LEVERAGE", 10))  # v3.4.0: 10x leverage for aggressive growth ($10 account)

# Timeframes for analysis
PRIMARY_TIMEFRAME = "15m"  # Main trading timeframe
SECONDARY_TIMEFRAME = "1h"  # Trend confirmation
HIGHER_TIMEFRAME = "4h"    # Major trend direction

# =============================================================================
# RISK MANAGEMENT - DOUBLE-DAILY MODE
# =============================================================================
# Per-trade risk (% of capital) — v6.0: Reduced from 5% → 2%. Best-setup-only
# means fewer trades but each one is high-conviction. No need to risk 5%.
RISK_PER_TRADE = 2.0  # 2% risk per trade — protect capital, let quality do the work

# Maximum positions — v6.0: Reduced from 5 → 3. Focus capital on best setups.
MAX_OPEN_POSITIONS = 3  # 3 concurrent positions — concentrated on A-grade setups
MAX_POSITION_SIZE_PCT = 60  # 60% of capital per position (leveraged) — controlled risk

# Daily limits — v6.0: Tightened. With $4-5 balance, old $5 limit = 100% wipeout.
DAILY_LOSS_LIMIT_PCT = 15.0  # 15% daily max loss — preserve capital
DAILY_LOSS_LIMIT_USD = 1.50  # Hard stop: $1.50 daily loss limit (proportional to balance)
DAILY_PROFIT_TARGET_PCT = 999.0  # No profit cap — never stop when winning

# Stop loss and take profit — v5.1: WIDENED to reduce premature stopouts
DEFAULT_STOP_LOSS_PCT = 1.2  # 1.2% SL (12% with 10x lev) — wider to avoid noise stopouts
DEFAULT_TAKE_PROFIT_PCT = 3.0  # 3.0% TP (30% with 10x lev) — 2.5:1 reward:risk ratio
TRAILING_STOP_ENABLED = True  # Trail profits to let winners run
TRAILING_STOP_ACTIVATION_PCT = 1.0  # Activate trail after 1.0% profit (10% w/ 10x)
TRAILING_STOP_CALLBACK_PCT = 0.4  # 0.4% callback — give room to run

# Adaptive SL - Automatically widens during high volatility
ADAPTIVE_SL_ENABLED = False  # REPLACED by DYNAMIC_SL in v3.0.0
ADAPTIVE_SL_MIN_PCT = 0.8   # (legacy, unused)
ADAPTIVE_SL_MAX_PCT = 1.5   # (legacy, unused)
HIGH_VOLATILITY_THRESHOLD = 1.5  # (legacy, unused)

# v3.0.0: Dynamic SL based on ATR% tiers (M8 winner from 30-config sweep)
# Calm markets → tighter SL (save on losers), volatile → wider SL (avoid premature stops)
# Backtest: $+617, PF 2.43, 0 negative months over 1 year
# v3.4.0: Dynamic SL tiers recalibrated for 10x leverage aggressive mode
DYNAMIC_SL_ENABLED = True
DYNAMIC_SL_TIERS = [
    # v5.1: WIDENED all tiers — 68% of losses were premature stopouts under 10 min
    # Wider SL = fewer stopouts = fewer fee-burning round-trips
    (0.0, 0.8, 0.8),   # Calm: ATR < 0.8% -> 0.8% SL (8% w/ 10x)
    (0.8, 1.5, 1.2),   # Normal: ATR 0.8-1.5% -> 1.2% SL (12% w/ 10x)
    (1.5, 99.0, 1.8),  # Volatile: ATR > 1.5% -> 1.8% SL (18% w/ 10x)
]


# Breakeven protection
BREAKEVEN_ACTIVATION_PCT = 99.0  # DISABLED — v2.5.0 OPTIMAL: BE chokes winners (was 2.0%, 43% trades exit at $0). Set to 99% = never triggers
BREAKEVEN_BUFFER_PCT = 0.1  # Small buffer above entry for breakeven (unused when BE disabled)

# =============================================================================
# STRATEGY PARAMETERS
# =============================================================================
# EMA settings
EMA_FAST = 9
EMA_MEDIUM = 21
EMA_SLOW = 50

# RSI settings — v6.0: Restored to standard thresholds. 45/55 was too aggressive,
# classifying nearly every candle as "in a zone" with no filtering power.
RSI_PERIOD = 14
RSI_OVERBOUGHT = 65  # v6.0: was 55 (too aggressive)
RSI_OVERSOLD = 35    # v6.0: was 45 (too aggressive)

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

# v2.9.0: Skip shorts when funding rate is negative (crowded shorts filter)
# When FR < -0.01%, shorts are crowded — joining them is a losing trade
# Backtest: +$81.62 improvement, PF 2.17, 0 negative months
# v3.3.0: Relaxed threshold from -0.0001 (-0.01%) to -0.001 (-0.10%)
#   Old threshold blocked ALL shorts in bear market (normal -0.01% to -0.03% rates)
#   New threshold only blocks truly crowded shorts (funding < -0.10%)
FUNDING_SKIP_SHORTS_ENABLED = True
FUNDING_SKIP_SHORTS_THRESHOLD = -0.001  # Raw rate: -0.10% = -0.001 (was -0.0001)

# =============================================================================
# SIGNAL THRESHOLDS - v3.0.0 OPTIMIZED (1-year backtest: $+617, PF 2.43, 0 neg months)
# =============================================================================
# v6.0: Raised signal minimums — only take strong, clean signals
MIN_SIGNAL_STRENGTH = 0.55  # v6.0: was 0.45. Require stronger conviction signals
MIN_SIGNAL_STRENGTH_VOLATILE = 0.50  # v6.0: was 0.40. Volatile coins need even more proof
MIN_VOLUME_RATIO = 0.8  # v6.0: was 0.5. Need real volume participation
MIN_ADX_THRESHOLD = 20  # v6.0: was 18. Need genuine trend, not chop

# Bear Market Protection — v6.0: Actually reduce size in bear markets
BEAR_MARKET_PROTECTION = True
BEAR_MARKET_MIN_STRENGTH = 0.50  # v6.0: was 0.35. Higher bar in bear market
BEAR_MARKET_RISK_REDUCTION = 0.5  # v6.0: was 1.0 (no reduction!). Now 50% size in bear

# Momentum chasing settings - More conservative
MOMENTUM_THRESHOLD = 4.0  # % move in last hour to trigger momentum signal
MOMENTUM_VOLUME_MULTIPLIER = 2.5  # Volume must be 2.5x average for momentum

# =============================================================================
# CONTINUOUS LEARNING SETTINGS
# =============================================================================
LEARNING_ENABLED = True
MIN_TRADES_FOR_LEARNING = 10  # Need at least 10 trades before adjusting
LEARNING_LOOKBACK_DAYS = 7  # Analyze last 7 days of trades
ADAPTIVE_THRESHOLD_ENABLED = True  # Adjust thresholds based on performance
MIN_WIN_RATE_FOR_PAIR = 40  # Skip pairs with <40% win rate
MAX_CONSECUTIVE_LOSSES = 3  # Skip pair after 3 consecutive losses

# =============================================================================
# OPERATIONAL SETTINGS
# =============================================================================
# Candle fetch limits
CANDLE_LIMIT = 200  # Number of candles to fetch for analysis

# Order settings — v3.1.0: maker/post-only orders to halve fees (0.04% → 0.02% per side)
# v3.3.0: Switched to market orders — post-only was getting rejected (APIError -5022)
#   with $10 balance, fee difference is negligible (< $0.003 per trade)
USE_MARKET_ORDERS = True  # Market orders for reliable execution
USE_POST_ONLY_ORDERS = False  # Disabled: post-only rejects when price crosses spread
LIMIT_ORDER_OFFSET_PCT = 0.15  # 0.15% offset - requires price confirmation before fill
CONFIRMATION_ENTRY_ENABLED = False  # Disabled with market orders
CONFIRMATION_TIMEOUT_SECONDS = 300  # Cancel unfilled orders after 5 minutes

# =============================================================================
# MARKET REGIME DETECTION - Auto-adapts to bull/bear/sideways using BTC daily
# Replaces hardcoded SHORTS_ONLY with intelligent direction switching
# =============================================================================
REGIME_DETECTION_ENABLED = True   # Master switch for regime detection
REGIME_BULL_ACTION = 'longs_only' # Switch to longs in bull markets — trade BOTH directions
                                   #   'pause'          = stop all trading (safest)
                                   #   'longs_only'     = switch to longs (trade every regime)
                                   #   'reduced_shorts' = keep shorting at 30% size (counter-trend)

# Legacy fallback — only used when REGIME_DETECTION_ENABLED = False
SHORTS_ONLY_MODE = True  # Only take SHORT signals (longs lose money structurally)

# Trading Hours Filter (UTC) - Skip hours with negative PnL (live data confirmed)
TRADING_HOURS_ENABLED = True
BAD_TRADING_HOURS = [0, 1, 3, 4, 5, 12, 13]  # v4.0: All negative-PnL hours from live data

# Day of Week Filter (UTC) — v3.1.0: DISABLED (backtest showed no edge from blocking 4/7 days)
# Was blocking Mon/Wed/Fri/Sun = missing 57% of trading opportunities for zero benefit
TRADING_DAYS_ENABLED = False
BAD_TRADING_DAYS = []  # v3.1.0: removed all day filters (COMBO_B winner uses no bad days)

# Cooldown between trades on same pair — v6.0: Increased to prevent revenge trading
TRADE_COOLDOWN_MINUTES = 30  # v6.0: was 10. After a loss, wait for a fresh setup

# Max trades per day — v6.0: Added limit. Quality > quantity.
# With best-setup-only, should naturally be 3-8 trades/day.
MAX_DAILY_TRADES = 10  # v6.0: was None. Hard cap prevents overtrading

# Logging
LOG_LEVEL = "INFO"
LOG_TO_FILE = True  # Disabled to save disk space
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
