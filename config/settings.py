"""
Trading Bot Configuration Settings - ULTRA LOW RISK + CONTINUOUS LEARNING
"""
import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int_list(name: str, default: list[int]) -> list[int]:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    out = []
    for part in raw.split(','):
        part = part.strip()
        if not part:
            continue
        try:
            val = int(part)
            if 0 <= val <= 23:
                out.append(val)
        except ValueError:
            continue
    return out if out else default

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
LEVERAGE = int(os.getenv("LEVERAGE", 5))  # v7.0: Reduced 10x→5x. 10x was causing 12%+ losses per trade on SL hits

# Timeframes for analysis
PRIMARY_TIMEFRAME = "15m"  # Main trading timeframe
SECONDARY_TIMEFRAME = "1h"  # Trend confirmation
HIGHER_TIMEFRAME = "4h"    # Major trend direction

# =============================================================================
# RISK MANAGEMENT - DOUBLE-DAILY MODE
# =============================================================================
# Per-trade risk (% of capital) — v7.0: Reduced from 2.5%→1.5%. With $4.58 balance,
# 2.5% risk = $0.11 per trade, too thin with fees. 1.5% with 5x leverage is safer.
RISK_PER_TRADE = 1.5  # 1.5% risk per trade — preservation mode

# Maximum positions — v6.1: 1 position only. Multiple positions compound losses.
# Backtest showed 78% DD from concurrent losing positions. 1 at a time = controlled risk.
MAX_OPEN_POSITIONS = int(os.getenv("MAX_OPEN_POSITIONS", 1))  # 1 concurrent position by default — no compounding losses
ENFORCE_MAX_OPEN_POSITIONS = _env_bool("ENFORCE_MAX_OPEN_POSITIONS", True)  # True = block trades when max positions reached for risk control
ENFORCE_CORRELATION_BLOCK = _env_bool("ENFORCE_CORRELATION_BLOCK", True)  # True = block trades for correlated symbols to diversify risk
ENFORCE_SYMBOL_COOLDOWN = _env_bool("ENFORCE_SYMBOL_COOLDOWN", True)  # True = enforce cooldown periods to prevent overtrading
ENFORCE_MAX_TRADES_PER_HOUR = _env_bool("ENFORCE_MAX_TRADES_PER_HOUR", True)  # True = limit hourly trade count to prevent overtrading
ENFORCE_CONSECUTIVE_LOSS_PROTECTION = _env_bool("ENFORCE_CONSECUTIVE_LOSS_PROTECTION", True)  # True = protect against loss streaks
MAX_TRADES_PER_HOUR = int(os.getenv("MAX_TRADES_PER_HOUR", 4))
MAX_POSITION_SIZE_PCT = 50  # 50% of capital per position (leveraged) — tighter control

# Daily limits — USD-only blocker (percentage limit disabled)
DAILY_LOSS_LIMIT_PCT = 0.0  # Deprecated in live risk gate; kept for compatibility/UI only
DAILY_LOSS_LIMIT_USD = 2.00  # Hard stop: $2.00 daily loss limit (active blocker)
DAILY_PROFIT_TARGET_PCT = 999.0  # No profit cap — never stop when winning

# Stop loss and take profit — v5.1: WIDENED to reduce premature stopouts
DEFAULT_STOP_LOSS_PCT = 1.5  # 1.5% SL (7.5% with 5x lev) — wider to avoid noise stopouts
DEFAULT_TAKE_PROFIT_PCT = 3.5  # 3.5% TP (17.5% with 5x lev) — 2.3:1 reward:risk ratio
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
    # v7.0: Recalibrated for 5x leverage — wider % but lower $ impact
    (0.0, 0.8, 1.0),   # Calm: ATR < 0.8% -> 1.0% SL (5% w/ 5x)
    (0.8, 1.5, 1.5),   # Normal: ATR 0.8-1.5% -> 1.5% SL (7.5% w/ 5x)
    (1.5, 99.0, 2.0),  # Volatile: ATR > 1.5% -> 2.0% SL (10% w/ 5x)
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
# v8.1: Balanced-aggressive tune for low-cap live mode — increase eligible setups
MIN_SIGNAL_STRENGTH = float(os.getenv("MIN_SIGNAL_STRENGTH", 0.42))
MIN_SIGNAL_STRENGTH_VOLATILE = float(os.getenv("MIN_SIGNAL_STRENGTH_VOLATILE", 0.38))
MIN_VOLUME_RATIO = 1.0  # v7.0: Raised — need ABOVE average volume, not below
MIN_ADX_THRESHOLD = int(os.getenv("MIN_ADX_THRESHOLD", 16))  # Layer4 micro-tune: reduce hard zeroing in moderate-trend markets
SMART_MIN_CONFIRMATIONS = int(os.getenv("SMART_MIN_CONFIRMATIONS", 2))
SMART_RSI_SHORT_MIN = float(os.getenv("SMART_RSI_SHORT_MIN", 52))
SMART_RSI_LONG_MAX = float(os.getenv("SMART_RSI_LONG_MAX", 48))
SMART_VOLUME_CONFIRM_RATIO = float(os.getenv("SMART_VOLUME_CONFIRM_RATIO", 1.05))
SMART_CHOPPY_RESET_MULT = float(os.getenv("SMART_CHOPPY_RESET_MULT", 0.55))

# Master Engine gate tuning (v8.1): keep quality controls, reduce over-filtering
MASTER_MIN_AGREEMENT_SCORE = float(os.getenv("MASTER_MIN_AGREEMENT_SCORE", 0.48))
MASTER_MIN_SETUP_SCORE = int(os.getenv("MASTER_MIN_SETUP_SCORE", 60))
MASTER_MIN_RR = float(os.getenv("MASTER_MIN_RR", 1.20))
MASTER_ML_VETO_CONFIDENCE = float(os.getenv("MASTER_ML_VETO_CONFIDENCE", 0.70))
MASTER_EXHAUSTION_ATR_MULT = float(os.getenv("MASTER_EXHAUSTION_ATR_MULT", 2.5))

# Bear Market Protection — v7.0: Data shows longs at 70% WR vs shorts at 27% WR
# The "bear" regime detection was pushing shorts that lost massively.
# Reduce short size in bear, but ALLOW longs since they're actually profitable.
BEAR_MARKET_PROTECTION = True
BEAR_MARKET_MIN_STRENGTH = 0.55  # v7.0: Require strong signals in bear
BEAR_MARKET_RISK_REDUCTION = 0.6  # v7.0: 60% size for shorts in bear (was 50% for everything)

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

# Approved-trade-history adaptive learner (self-improving symbol/hour selection)
APPROVED_LEARNING_ENABLED = _env_bool("APPROVED_LEARNING_ENABLED", True)
APPROVED_LEARNING_LOOKBACK = int(os.getenv("APPROVED_LEARNING_LOOKBACK", 1200))
APPROVED_LEARNING_REFRESH_SECONDS = int(os.getenv("APPROVED_LEARNING_REFRESH_SECONDS", 90))
APPROVED_LEARNING_MIN_SYMBOL_SAMPLES = int(os.getenv("APPROVED_LEARNING_MIN_SYMBOL_SAMPLES", 8))
APPROVED_LEARNING_MIN_HOUR_SAMPLES = int(os.getenv("APPROVED_LEARNING_MIN_HOUR_SAMPLES", 24))
APPROVED_LEARNING_HOUR_GATE = _env_bool("APPROVED_LEARNING_HOUR_GATE", True)

# Continuous self-learning runtime (Layer 1-4)
CONTINUOUS_AI_ENABLED = _env_bool("CONTINUOUS_AI_ENABLED", True)
CONTINUOUS_AI_LAYER1_ENABLED = _env_bool("CONTINUOUS_AI_LAYER1_ENABLED", True)
CONTINUOUS_AI_LAYER2_ENABLED = _env_bool("CONTINUOUS_AI_LAYER2_ENABLED", True)
CONTINUOUS_AI_LAYER3_ENABLED = _env_bool("CONTINUOUS_AI_LAYER3_ENABLED", True)
CONTINUOUS_AI_AGGRESSIVENESS = float(os.getenv("CONTINUOUS_AI_AGGRESSIVENESS", 0.55))

# Layer 1 (fast adaptive control)
CONTINUOUS_AI_FAST_WINDOW = int(os.getenv("CONTINUOUS_AI_FAST_WINDOW", 200))
CONTINUOUS_AI_FAST_MIN_SAMPLES = int(os.getenv("CONTINUOUS_AI_FAST_MIN_SAMPLES", 8))

# Layer 2 (online symbol-hour learner + contextual bandit)
CONTINUOUS_AI_MIN_SYMBOL_SAMPLES = int(os.getenv("CONTINUOUS_AI_MIN_SYMBOL_SAMPLES", 12))
CONTINUOUS_AI_MIN_HOUR_SAMPLES = int(os.getenv("CONTINUOUS_AI_MIN_HOUR_SAMPLES", 20))
CONTINUOUS_AI_BANDIT_METHOD = os.getenv("CONTINUOUS_AI_BANDIT_METHOD", "thompson")

# Layer 3 (bounded leverage intelligence)
CONTINUOUS_AI_MIN_LEVERAGE = int(os.getenv("CONTINUOUS_AI_MIN_LEVERAGE", 2))
CONTINUOUS_AI_MAX_LEVERAGE = int(os.getenv("CONTINUOUS_AI_MAX_LEVERAGE", 8))
CONTINUOUS_AI_DD_REDUCE_START = float(os.getenv("CONTINUOUS_AI_DD_REDUCE_START", 0.06))
CONTINUOUS_AI_DD_HARD_CAP = float(os.getenv("CONTINUOUS_AI_DD_HARD_CAP", 0.12))

# Layer 4 (safety & governance)
CONTINUOUS_AI_FREEZE_DRAWDOWN = float(os.getenv("CONTINUOUS_AI_FREEZE_DRAWDOWN", 0.09))

# =============================================================================
# FUTURES RISK ENGINE v2.0
# =============================================================================
DEFAULT_MARGIN_TYPE = os.getenv("DEFAULT_MARGIN_TYPE", "ISOLATED")  # ISOLATED safer for small accounts
MAX_POSITION_SIZE_PCT = float(os.getenv("MAX_POSITION_SIZE_PCT", 30.0))  # Max 30% of account per position
MAX_CONSECUTIVE_LOSSES = int(os.getenv("MAX_CONSECUTIVE_LOSSES", 3))  # Cooldown after N consecutive losses
MAX_TRADES_PER_HOUR = int(os.getenv("MAX_TRADES_PER_HOUR", 4))
ENFORCE_CORRELATION_BLOCK = _env_bool("ENFORCE_CORRELATION_BLOCK", True)  # Block correlated pairs
ENFORCE_SYMBOL_COOLDOWN = _env_bool("ENFORCE_SYMBOL_COOLDOWN", True)  # Per-symbol cooldown

# Strategy Orchestrator
STRATEGY_ORCHESTRATOR_ENABLED = _env_bool("STRATEGY_ORCHESTRATOR_ENABLED", True)
STRATEGY_ORCHESTRATOR_AUTO_SWITCH = _env_bool("STRATEGY_ORCHESTRATOR_AUTO_SWITCH", True)

# =============================================================================
# OPERATIONAL SETTINGS
# =============================================================================
# Candle fetch limits
CANDLE_LIMIT = 200  # Number of candles to fetch for analysis
SCAN_TIMEOUT_SECONDS = int(os.getenv("SCAN_TIMEOUT_SECONDS", 60))

# Pair-universe controls
DYNAMIC_PAIRS_ENABLED = _env_bool("DYNAMIC_PAIRS_ENABLED", True)
ACTIVE_PAIRS_TARGET = int(os.getenv("ACTIVE_PAIRS_TARGET", 50))
MARKET_WATCH_TOP_N = int(os.getenv("MARKET_WATCH_TOP_N", 50))
MARKET_WATCH_REFRESH_SECONDS = int(os.getenv("MARKET_WATCH_REFRESH_SECONDS", 120))

# AI pattern learning / leverage optimization
AI_MIN_SYMBOL_SAMPLES = int(os.getenv("AI_MIN_SYMBOL_SAMPLES", 8))
AI_MIN_HOUR_SAMPLES = int(os.getenv("AI_MIN_HOUR_SAMPLES", 4))
AI_MIN_LEVERAGE_SAMPLES = int(os.getenv("AI_MIN_LEVERAGE_SAMPLES", 4))
AI_MIN_OPT_LEVERAGE = int(os.getenv("AI_MIN_OPT_LEVERAGE", 2))
AI_MAX_OPT_LEVERAGE = int(os.getenv("AI_MAX_OPT_LEVERAGE", 10))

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
TRADING_HOURS_ENABLED = _env_bool("TRADING_HOURS_ENABLED", True)  # True = filter out historically bad trading hours
BAD_TRADING_HOURS = _env_int_list("BAD_TRADING_HOURS", [0, 1, 3, 4, 5, 12, 13])  # UTC hours to avoid based on historical performance

# Day of Week Filter (UTC) — v3.1.0: DISABLED (backtest showed no edge from blocking 4/7 days)
# Was blocking Mon/Wed/Fri/Sun = missing 57% of trading opportunities for zero benefit
TRADING_DAYS_ENABLED = False
BAD_TRADING_DAYS = []  # v3.1.0: removed all day filters (COMBO_B winner uses no bad days)

# Cooldown between trades on same pair — v6.0: Increased to prevent revenge trading
TRADE_COOLDOWN_MINUTES = 45  # v7.0: 45 min cooldown. Was 30 — bot was still overtrading

# Max trades per day — v7.0: Reduced from 10→5. Quality >> quantity.
# With ML-driven entries, should naturally be 2-5 trades/day.
MAX_DAILY_TRADES = int(os.getenv("MAX_DAILY_TRADES", 5))  # v7.0 default: 5 trades/day — fewer but better
ENFORCE_MAX_DAILY_TRADES = _env_bool("ENFORCE_MAX_DAILY_TRADES", True)  # True = pause trading when daily limit reached to prevent overtrading

# Logging
LOG_LEVEL = "INFO"
LOG_TO_FILE = True  # Disabled to save disk space
LOG_FILE_PATH = "logs/trading_bot.log"

# =============================================================================
# BTC-LED DYNAMIC STRATEGY — Professional Trader Mode
# BTC is the primary decision authority. If BTC is unclear, no trade.
# =============================================================================
BTC_LED_STRATEGY_ENABLED = _env_bool("BTC_LED_STRATEGY_ENABLED", True)

# Alt Permission Gate thresholds
ALT_GATE_MAX_ATR_RATIO = float(os.getenv("ALT_GATE_MAX_ATR_RATIO", "1.5"))    # Max BTC ATR ratio for alts
ALT_GATE_MAX_FUNDING = float(os.getenv("ALT_GATE_MAX_FUNDING", "0.0003"))      # Max |funding| for alts

# Capital Flow tracker refresh interval (seconds)
CAPITAL_FLOW_REFRESH_SEC = int(os.getenv("CAPITAL_FLOW_REFRESH_SEC", "300"))    # 5 min default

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

    # Check consistency between order type settings
    if USE_MARKET_ORDERS and USE_POST_ONLY_ORDERS:
        errors.append("USE_MARKET_ORDERS and USE_POST_ONLY_ORDERS cannot both be True")

    # Check that risk management features are enabled for production use
    if not ENFORCE_MAX_OPEN_POSITIONS:
        errors.append("ENFORCE_MAX_OPEN_POSITIONS should be True for proper risk management")

    if MAX_OPEN_POSITIONS < 1:
        errors.append("MAX_OPEN_POSITIONS should be at least 1")

    # Validate trading hour settings
    if TRADING_HOURS_ENABLED:
        for hour in BAD_TRADING_HOURS:
            if not (0 <= hour <= 23):
                errors.append(f"Invalid hour {hour} in BAD_TRADING_HOURS - must be 0-23")

    return errors
