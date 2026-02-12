"""
Scalper v3.0 Configuration — Research-Driven Design
=====================================================
Built from 7,827-signal deep research on 30 days of 1m data.

KEY FINDINGS FROM RESEARCH:
- v2.0 momentum signals = pure noise (45.4% WR, negative PnL)
- v2.0 mean-reversion signals = real edge (53.8% WR, +0.017% PnL@10m)
- NO SL/TP combo makes momentum profitable → kill it
- Time-of-day patterns exist: hours 0,1,5,14,17,20,23 are profitable
- Signal strength scoring was meaningless → rebuild from scratch
- 3270 trades in 30 days was too many → quality over quantity

v3.0 PHILOSOPHY:
- Mean-reversion ONLY (the only mode with proven edge)
- Tight TP, wide SL (align with MR high-WR nature)
- Extreme selectivity (fewer, higher-quality entries)
- Time-aware (trade profitable hours, skip dead hours)
- Multi-confluence required (VWAP + RSI + volume exhaustion + wick)
"""
import os
from dotenv import load_dotenv

load_dotenv()

# =============================================================================
# API (shared with main bot)
# =============================================================================
BINANCE_API_KEY = os.getenv("BINANCE_API_KEY", "")
BINANCE_API_SECRET = os.getenv("BINANCE_API_SECRET", "")

# =============================================================================
# TELEGRAM (shared)
# =============================================================================
TELEGRAM_ENABLED = bool(os.getenv("TELEGRAM_BOT_TOKEN"))
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# =============================================================================
# CORE SETTINGS
# =============================================================================
LEVERAGE = 5
SCALPER_VERSION = "3.0.0"

# Timeframes
PRIMARY_TIMEFRAME = "1m"
CONFIRM_TIMEFRAME = "5m"
CANDLE_LIMIT = 100

# Scan interval (seconds)
SCAN_INTERVAL = 3

# =============================================================================
# RISK MANAGEMENT
# =============================================================================
RISK_PER_TRADE = 0.5           # 0.5% of capital per trade
MAX_POSITION_SIZE_PCT = 15     # Max 15% of capital per position
MAX_OPEN_POSITIONS = 2         # Up to 2 positions
TRADING_FEE_PCT = 0.04         # Binance futures taker fee

# --- SL/TP: TIGHT TP, WIDER SL (mean-reversion R/R) ---
# Research showed MR works with high WR + small wins
# SL = wider to give MR trades room to breathe
# TP = tight to bank profits fast (price snaps back to VWAP)
ATR_SL_MULTIPLIER = 2.5       # SL at 2.5x ATR — wide, let it breathe
ATR_TP_MULTIPLIER = 1.0       # TP at 1.0x ATR — take quick VWAP revert

# Absolute SL/TP floors/caps
MIN_SL_PCT = 0.15             # Min 0.15% SL
MAX_SL_PCT = 0.80             # Max 0.80% SL
MIN_TP_PCT = 0.06             # Min 0.06% TP (must beat 0.08% fees)
MAX_TP_PCT = 0.40             # Max 0.40% TP

# R/R constraints
MIN_RR_RATIO = 0.3            # Min TP/SL ratio (we accept asymmetric)
MAX_RR_RATIO = 1.5            # Don't let TP get too far

# Trailing stop (gentler for MR)
TRAILING_STOP_ENABLED = True
TRAILING_ACTIVATION_ATR = 1.0  # Activate earlier (1.0x ATR profit)
TRAILING_DISTANCE_ATR = 0.4    # Trail tightly (0.4x ATR)

# Time-based exit
MAX_HOLD_MINUTES = 10          # MR should resolve in <10min
STALE_SIGNAL_MINUTES = 1

# Cooldown
TRADE_COOLDOWN_SECONDS = 60    # Longer cooldown — quality over quantity

# =============================================================================
# MEAN-REVERSION ENGINE (the ONLY mode now)
# =============================================================================
# Research: MR signals had 53.8% WR@10m and +0.017% avg PnL
# Triggered when price stretches from VWAP with exhaustion signs
#
# Required confluence (ALL must be true):
#   1. VWAP deviation > threshold ATR
#   2. RSI extreme (OS/OB)
#   3. Volume exhaustion (volume fading, not surging)
#   4. Momentum decelerating (price_accel < 0)
#   5. Candle reversal pattern (wick rejection or doji)

# --- VWAP ---
VWAP_DEVIATION_ENTRY = 1.8     # Enter when >1.8 ATR from VWAP (stricter than v2's 1.5)
VWAP_DEVIATION_STRONG = 2.5    # >2.5 ATR = strong signal (bonus score)
VWAP_ROLLING_PERIOD = 60       # 60-candle rolling VWAP (1 hour)

# --- RSI ---
RSI_MR_OVERSOLD = 28           # RSI for mean-reversion long
RSI_MR_OVERBOUGHT = 72         # RSI for mean-reversion short
RSI_EXTREME_OS = 20            # Very oversold → strong bonus
RSI_EXTREME_OB = 80            # Very overbought → strong bonus

# --- Volume Exhaustion ---
# For MR, we want volume FADING (move losing steam)
VOLUME_EXHAUST_MAX = 0.9       # Current vol < 90% of prev = exhaustion
VOLUME_SURGE_BLOCK = 1.5       # If vol > 1.5x prev, move is continuing → skip

# --- Momentum Deceleration ---
# MR requires the move to be SLOWING DOWN
DECEL_REQUIRED = True          # price_accel must be < 0
MOM_FADING_CANDLES = 3         # Check momentum over last 3 candles

# --- Candle Pattern ---
WICK_REJECTION_RATIO = 0.35    # Body < 35% of total wick = rejection
DOJI_BODY_RATIO = 0.20         # Body < 20% = doji (indecision)

# --- Order Flow (confirmation, not entry) ---
# For MR: we want to see flow SHIFTING (buyers appearing in oversold)
FLOW_SHIFT_THRESHOLD = 0.48    # Taker buy ratio showing shift
FLOW_CONFIRMING_BONUS = 0.10   # Score bonus if flow confirms

# --- Signal Threshold ---
MIN_SIGNAL_STRENGTH = 0.55     # Raised from 0.45 → fewer, better signals
STRONG_SIGNAL_THRESHOLD = 0.70 # Strong signals get position boost

# =============================================================================
# TIME-OF-DAY FILTER (from research)
# =============================================================================
# Research showed clear profitable/unprofitable hours (UTC)
# Green hours (positive PnL@10m): 0, 1, 5, 7, 10, 12, 13, 14, 17, 20, 23
# Red hours (negative PnL@10m): 2, 3, 4, 6, 8, 9, 11, 15, 16, 18, 19, 21, 22
TIME_FILTER_ENABLED = True
PROFITABLE_HOURS = {0, 1, 5, 7, 10, 12, 13, 14, 17, 20, 23}
AVOID_HOURS = {2, 3, 4, 6, 8, 9, 11, 15, 16, 18, 19, 21, 22}

# =============================================================================
# COIN SELECTION
# =============================================================================
# Research per-coin: SOL & XRP showed positive PnL, WIF worst
SCALPER_COINS = [
    'SOLUSDT',          # +0.003% PnL@10m (best)
    'XRPUSDT',          # +0.009% PnL@10m (best)
    'DOGEUSDT',         # -0.007% (marginal, keep for diversity)
    '1000PEPEUSDT',     # -0.005% (marginal, keep for diversity)
]
# WIF removed: worst performer (-0.009%)

VOLATILE_COINS = ['DOGE', 'PEPE', 'WIF', 'FLOKI', 'BONK']
VOLATILE_ATR_BOOST = 1.15

# =============================================================================
# REGIME DETECTION
# =============================================================================
# MR only trades in ranging/low-vol regimes
ADX_MAX_FOR_MR = 22            # Don't trade MR when ADX > 22 (trending)
EMA_SPREAD_MAX = 0.08          # Don't trade MR when EMAs spread > 0.08%

# =============================================================================
# DAILY LIMITS
# =============================================================================
MAX_DAILY_TRADES = 15          # Fewer trades = quality
MAX_DAILY_LOSS_PCT = 1.5       # Stop at 1.5% daily loss
MAX_CONSECUTIVE_LOSSES = 3     # Pause after 3 losses
LOSS_STREAK_COOLDOWN_MINS = 30 # 30-min cooldown after loss streak

# =============================================================================
# SMART ENTRY TIMING
# =============================================================================
CANDLE_OPEN_AVOID_SECS = 10
PREFER_LATE_CANDLE = True
ROUND_NUMBER_PROXIMITY_PCT = 0.05

# =============================================================================
# LOGGING
# =============================================================================
LOG_FILE = "scalper.log"
LOG_LEVEL = "INFO"
