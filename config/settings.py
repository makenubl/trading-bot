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
# OPENAI / GPT CONFIGURATION
# =============================================================================
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-5.2")

# GPT Strategy-specific settings
GPT_STRATEGY_MODEL = os.getenv("GPT_STRATEGY_MODEL", "")       # Override model for strategy (empty = use OPENAI_MODEL)
GPT_STRATEGY_TEMPERATURE = float(os.getenv("GPT_STRATEGY_TEMPERATURE", 0.2))
GPT_STRATEGY_MAX_TOKENS = int(os.getenv("GPT_STRATEGY_MAX_TOKENS", 1200))       # For non-reasoning models
GPT_REASONING_MAX_TOKENS = int(os.getenv("GPT_REASONING_MAX_TOKENS", 4096))    # For reasoning models (gpt-5-*, o-series) — needs 4096+ for reasoning+output
GPT_STRATEGY_COOLDOWN = int(os.getenv("GPT_STRATEGY_COOLDOWN", 300))  # Min seconds between GPT calls (5 min default)
GPT_PRE_FILTER_MIN = int(os.getenv("GPT_PRE_FILTER_MIN", 2))   # Min pre-filter conditions to call GPT
GPT_MIN_CONFIDENCE = float(os.getenv("GPT_MIN_CONFIDENCE", 0.60))  # Min GPT confidence to take a trade
GPT_SL_ATR_MULT = float(os.getenv("GPT_SL_ATR_MULT", 1.5))    # Default SL when GPT doesn't specify
GPT_TP_ATR_MULT = float(os.getenv("GPT_TP_ATR_MULT", 2.5))    # Default TP when GPT doesn't specify
GPT_CONDITIONAL_EXPIRY = int(os.getenv("GPT_CONDITIONAL_EXPIRY", 3600))  # Conditional trade expiry (1 hour)
GPT_CONDITIONAL_DRIFT = float(os.getenv("GPT_CONDITIONAL_DRIFT", 0.02))  # Max price drift before discarding conditional (2%)
# GPT_UNIVERSE removed — v2.2.0 uses CORE_UNIVERSE (~75 coins) defined in gpt_strategy.py + dynamic scanner

# GPT Fallback Configuration
GPT_REQUIRED = os.getenv("GPT_REQUIRED", "True").lower() in ("true", "1", "yes")  # If False, fallback to Order Flow when GPT fails
GPT_FALLBACK_MIN_CONFIDENCE = float(os.getenv("GPT_FALLBACK_MIN_CONFIDENCE", 70))  # Auto-approve if confidence >= this when GPT unavailable

# Market Signals Configuration (v1.1)
USE_MARKET_SIGNALS = os.getenv("USE_MARKET_SIGNALS", "True").lower() in ("true", "1", "yes")  # Enable Binance market signals (funding, OI, ratios)

# =============================================================================
# TRADING CONFIGURATION
# =============================================================================
# Capital and leverage
STARTING_CAPITAL = float(os.getenv("STARTING_CAPITAL", 200))
LEVERAGE = int(os.getenv("LEVERAGE", 15))  # 15x leverage — v4+ with tight ATR-based SL

# Timeframes for analysis
PRIMARY_TIMEFRAME = "15m"  # Main trading timeframe
SECONDARY_TIMEFRAME = "1h"  # Trend confirmation
HIGHER_TIMEFRAME = "4h"    # Major trend direction

# =============================================================================
# RISK MANAGEMENT - SAFE MODE
# =============================================================================
# Per-trade risk (% of capital) — v4.0.0: 2% for small accounts ($50)
# 0.5% = $0.25 risk which can't cover fees. 2% = $1 risk, meaningful trades.
RISK_PER_TRADE = 2.0  # 2% risk per trade — suitable for $50 capital

# Maximum positions
MAX_OPEN_POSITIONS = 8  # v4+: allow all 8 quality universe coins to trade simultaneously
MAX_POSITION_SIZE_PCT = 15  # Max 15% of capital per position

# Daily limits - Strict protection
DAILY_LOSS_LIMIT_PCT = 10.0  # 15x leverage: wider daily limit to avoid premature shutdown
DAILY_PROFIT_TARGET_PCT = 15.0  # 15x leverage: higher ceiling for big days

# Stop loss and take profit - WINNER from strategy comparison (MF Aggressive)
DEFAULT_STOP_LOSS_PCT = 0.8  # 0.8% stop loss (4% with 5x leverage) — v2.5.0 OPTIMAL: tight SL, cut losers fast
DEFAULT_TAKE_PROFIT_PCT = 1.5  # v3.3.0 tune: 1.5% TP improved recent 60-90d OOS hit-rate and PF
TRAILING_STOP_ENABLED = False  # v4+: DISABLED — backtest showed trailing hurts v4 (turns +3.2% into -4.7%)
TRAILING_STOP_ACTIVATION_PCT = 0.8  # (unused when disabled)
TRAILING_STOP_CALLBACK_PCT = 0.4  # (unused when disabled)

# Adaptive SL - Automatically widens during high volatility
ADAPTIVE_SL_ENABLED = False  # REPLACED by DYNAMIC_SL in v3.0.0
ADAPTIVE_SL_MIN_PCT = 0.8   # (legacy, unused)
ADAPTIVE_SL_MAX_PCT = 1.5   # (legacy, unused)
HIGH_VOLATILITY_THRESHOLD = 1.5  # (legacy, unused)

# v3.0.0: Dynamic SL based on ATR% tiers (M8 winner from 30-config sweep)
# Calm markets → tighter SL (save on losers), volatile → wider SL (avoid premature stops)
# Backtest: $+617, PF 2.43, 0 negative months over 1 year
DYNAMIC_SL_ENABLED = True
DYNAMIC_SL_TIERS = [
    # (atr_min%, atr_max%, stop_loss%)
    (0.0, 0.8, 0.6),   # Calm: ATR < 0.8% → tight 0.6% SL
    (0.8, 1.5, 0.8),   # Normal: ATR 0.8-1.5% → standard 0.8% SL
    (1.5, 99.0, 1.5),  # Volatile: ATR > 1.5% → wide 1.5% SL
]


# Breakeven protection
BREAKEVEN_ACTIVATION_PCT = 99.0  # DISABLED — v2.5.0 OPTIMAL: BE chokes winners (was 2.0%, 43% trades exit at $0). Set to 99% = never triggers
BREAKEVEN_BUFFER_PCT = 0.1  # Small buffer above entry for breakeven (unused when BE disabled)

# =============================================================================
# DIRECTIONAL CONVICTION - v2.2.3 Critical Enhancement
# =============================================================================
# Market moves in ONE direction at a time. Taking simultaneous LONG + SHORT
# positions creates hedging effect where profits cancel out losses.
# This system ensures all positions move in the same direction.
DIRECTIONAL_CONVICTION_ENABLED = bool(os.getenv("DIRECTIONAL_CONVICTION_ENABLED", "True"))

# =============================================================================
# BATCH-LEVEL SIGNAL AGGREGATION - v2.3.0
# =============================================================================
# Collect all signals from a scan cycle, compare directions, execute only
# the highest-probability direction. Prevents timing-dependent hedging where
# first GPT response wins regardless of strength.
BATCH_AGGREGATION_ENABLED = bool(os.getenv("BATCH_AGGREGATION_ENABLED", "True"))

# Minimum strength difference required to execute (5% = 0.05)
# If LONGs avg 70% and SHORTs avg 68%, difference is 2% < 5% → skip cycle
MIN_DIRECTION_STRENGTH_DIFF = float(os.getenv("MIN_DIRECTION_STRENGTH_DIFF", "0.03"))

# Minimum average strength to execute any direction (reject weak batches)
MIN_BATCH_AVG_STRENGTH = float(os.getenv("MIN_BATCH_AVG_STRENGTH", "0.60"))

# =============================================================================
# STRATEGY PARAMETERS
# =============================================================================
# Active strategy selector
# Options:
#   - "multifactor_v3"  (current production default)
#   - "momentum_short_v5" (best-tested 69d profile)
#   - "volatility_atr"  (alternative strategy family)
#   - "v4_plus"          (backtest-proven momentum short)
#   - "gpt"              (GPT AI-powered strategy)
ACTIVE_STRATEGY = os.getenv("ACTIVE_STRATEGY", "gpt").strip().lower()

# EMA settings
EMA_FAST = 9
EMA_MEDIUM = 21
EMA_SLOW = 50

# RSI settings — v4.0.0: 35/65 for meaningful overbought/oversold (45/55 triggered on everything)
RSI_PERIOD = 14
RSI_OVERBOUGHT = 65
RSI_OVERSOLD = 35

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
FUNDING_SKIP_SHORTS_ENABLED = True
FUNDING_SKIP_SHORTS_THRESHOLD = -0.0001  # Raw rate: -0.01% = -0.0001

# =============================================================================
# SIGNAL THRESHOLDS - v3.0.0 OPTIMIZED (1-year backtest: $+617, PF 2.43, 0 neg months)
# =============================================================================
MIN_SIGNAL_STRENGTH = 0.67  # v4.0.0: 0.67 is the profitability edge (backtest confirmed PF > 1.05)
MIN_SIGNAL_STRENGTH_VOLATILE = 0.60  # Volatile coins: slightly lower threshold (more signals needed)
MIN_VOLUME_RATIO = 0.5  # Relaxed volume filter for more entries
MIN_ADX_THRESHOLD = 22  # v4.0.0: 22 balances noise filtering vs missing valid setups (30 was too strict)

# Bear Market Protection (backtest showed -51.5% loss in bear markets)
BEAR_MARKET_PROTECTION = True
BEAR_MARKET_MIN_STRENGTH = 0.70  # v3.2.0: matches global threshold (was 0.55)
BEAR_MARKET_RISK_REDUCTION = 0.5  # Reduce position size by 50% in bear market

# Momentum chasing settings - More conservative
MOMENTUM_THRESHOLD = 4.0  # % move in last hour to trigger momentum signal
MOMENTUM_VOLUME_MULTIPLIER = 2.5  # Volume must be 2.5x average for momentum

# v4.0.0: Confluence requirement — minimum independent indicator confirmations
MIN_CONFIRMATIONS = 3  # Need 3+ agreeing indicators to take a trade

# Volatility-ATR strategy tuning (used when ACTIVE_STRATEGY="volatility_atr")
VOL_ATR_MIN_STRENGTH = float(os.getenv("VOL_ATR_MIN_STRENGTH", 0.50))
VOL_ATR_TREND_ADX = float(os.getenv("VOL_ATR_TREND_ADX", 25))
VOL_ATR_MEANREV_ADX_MAX = float(os.getenv("VOL_ATR_MEANREV_ADX_MAX", 18))
VOL_ATR_SL_MULT = float(os.getenv("VOL_ATR_SL_MULT", 1.5))
VOL_ATR_TP_MULT = float(os.getenv("VOL_ATR_TP_MULT", 2.5))

# v5 momentum short-only profile (used when ACTIVE_STRATEGY="momentum_short_v5")
V5_RET12_THRESHOLD = float(os.getenv("V5_RET12_THRESHOLD", 0.014))
V5_VOLUME_Z_THRESHOLD = float(os.getenv("V5_VOLUME_Z_THRESHOLD", 1.0))
V5_SL_ATR_MULT = float(os.getenv("V5_SL_ATR_MULT", 1.2))
V5_TP_ATR_MULT = float(os.getenv("V5_TP_ATR_MULT", 2.4))
V5_UNIVERSE = [s.strip().upper() for s in os.getenv("V5_UNIVERSE", "XRPUSDT,LINKUSDT,AVAXUSDT,FILUSDT").split(",") if s.strip()]

# v4+ momentum short-only profile
# Quality 8: profitable OOS AND IS after fees+slippage+funding at 15x
# OOS: 502 trades, +2254% net, all coins PF>=1.15
V4_PLUS_UNIVERSE = [s.strip().upper() for s in os.getenv("V4_PLUS_UNIVERSE", "ONDOUSDT,XRPUSDT,IMXUSDT,FILUSDT,DOGEUSDT,LDOUSDT,SOLUSDT,MANAUSDT").split(",") if s.strip()]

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
USE_MARKET_ORDERS = False  # Always use limit orders
USE_POST_ONLY_ORDERS = True  # v3.1.0: GTX (post-only) for maker fee on entries
LIMIT_ORDER_OFFSET_PCT = 0.15  # 0.15% offset - requires price confirmation before fill
CONFIRMATION_ENTRY_ENABLED = True  # Wait for price to move in our direction
CONFIRMATION_TIMEOUT_SECONDS = 300  # Cancel unfilled orders after 5 minutes

# =============================================================================
# MARKET REGIME DETECTION - Auto-adapts to bull/bear/sideways using BTC daily
# Replaces hardcoded SHORTS_ONLY with intelligent direction switching
# =============================================================================
REGIME_DETECTION_ENABLED = False  # v3.3.0 tune: disable macro gate; use direct signal direction filtering
REGIME_BULL_ACTION = 'pause'      # What to do in bull markets:
                                   #   'pause'          = stop all trading (safest)
                                   #   'longs_only'     = switch to longs (risky - our longs historically lose)
                                   #   'reduced_shorts' = keep shorting at 30% size (counter-trend)

# Legacy fallback — only used when REGIME_DETECTION_ENABLED = False
SHORTS_ONLY_MODE = False  # v3.3.0 tune: allow both LONG and SHORT when regime detection is disabled

# Trading Hours Filter (UTC) - Skip hours with negative PnL (90-day confirmed)
# REMOVED: Allow 24/7 trading for GPT v2.2.0 testing
TRADING_HOURS_ENABLED = True
BAD_TRADING_HOURS = []  # Empty = trade 24/7 (was: [0, 3, 4, 8, 9, 10, 11, 12, 13, 14, 18, 20, 21])

# Day of Week Filter (UTC) — v3.1.0: DISABLED (backtest showed no edge from blocking 4/7 days)
# Was blocking Mon/Wed/Fri/Sun = missing 57% of trading opportunities for zero benefit
TRADING_DAYS_ENABLED = False
BAD_TRADING_DAYS = []  # v3.1.0: removed all day filters (COMBO_B winner uses no bad days)

# Cooldown between trades on same pair
TRADE_COOLDOWN_MINUTES = 30  # v4.0.0: 30 min cooldown (was 60, allows more re-entries on good setups)

# Max trades per day (set to 0 to disable global cap)
MAX_DAILY_TRADES = int(os.getenv("MAX_DAILY_TRADES", 0))
MAX_TRADES_PER_SYMBOL_PER_DAY = int(os.getenv("MAX_TRADES_PER_SYMBOL_PER_DAY", 1))

# Time-based exit parity with backtest profile (96 x 15m = 24h)
MAX_HOLD_ENABLED = os.getenv("MAX_HOLD_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"}
MAX_HOLD_BARS = int(os.getenv("MAX_HOLD_BARS", 96))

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
