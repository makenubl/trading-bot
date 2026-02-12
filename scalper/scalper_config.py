"""
Scalper v3.0 Configuration — Research-Driven MR Engine
========================================================
Built entirely on empirical data from 30-day 1m backtest (research_scalper.py):

RESEARCH FINDINGS:
  - MOM mode: 6,630 signals, 45.4% WR, NEGATIVE PnL → NO EDGE → REMOVED
  - MR mode:  1,197 signals, 53.8% WR, POSITIVE PnL → REAL EDGE → PRIMARY
  - No SL/TP combo makes MOM profitable (tested 100+ combinations)
  - Signal strength score doesn't correlate with outcome
  - Time-of-day has clear profitable/unprofitable hours
  - MFE ≈ MAE at all horizons for MOM (random walk)
  - MR signals: MFE > MAE within 3-10 candles
  - Optimal hold time: 3-5 minutes (degrades after 10)

v3.0 DESIGN:
  1. MEAN-REVERSION ONLY — the only mode with proven edge
  2. TIGHT TP, WIDE SL — match MR reality: small frequent wins
  3. FEWER, BETTER SIGNALS — quality > quantity (aim ~40/day not 109)
  4. TIME-OF-DAY FILTER — skip hours with proven negative expectancy
  5. FAST EXITS — MR resolves in 3-10 candles, max hold 10min
  6. BOLLINGER BANDS — additional MR confirmation layer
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

# Scan interval — slightly slower, fewer API calls
SCAN_INTERVAL = 5

# =============================================================================
# RISK MANAGEMENT
# =============================================================================
RISK_PER_TRADE = 0.5           # 0.5% per trade (fewer trades = can risk more)
MAX_POSITION_SIZE_PCT = 12     # Max 12% of capital per position
MAX_OPEN_POSITIONS = 1         # 1 position at a time (focus)
TRADING_FEE_PCT = 0.04         # Binance futures taker fee

# =============================================================================
# SL/TP — RESEARCH-DRIVEN (tight TP, wide SL)
# =============================================================================
# Research: MR signals have MFE@3m~0.13%, MFE@5m~0.13%
# Edge: price DOES revert, but needs room. Take profit fast.
#   - WIDE SL: give room to breathe (avoid noise stops)
#   - TIGHT TP: capture the reversion quickly
#   - TIME EXIT: if no reversion in 10min, it's not coming

ATR_SL_MULTIPLIER = 2.5       # WIDE SL: 2.5x ATR
ATR_TP_MULTIPLIER = 1.0       # TIGHT TP: 1.0x ATR

# Percentage floors/caps
MIN_SL_PCT = 0.20             # Never less than 0.20% SL
MAX_SL_PCT = 0.80             # Never more than 0.80% SL
MIN_TP_PCT = 0.08             # Never less than 0.08% TP (cover fees)
MAX_TP_PCT = 0.35             # Never more than 0.35% TP

# Trailing stop — aggressive for scalping
TRAILING_STOP_ENABLED = True
TRAILING_ACTIVATION_ATR = 0.8  # Activate trailing at just 0.8x ATR profit
TRAILING_DISTANCE_ATR = 0.4    # Trail tight: 0.4x ATR

# Time-based exit — fast
MAX_HOLD_MINUTES = 10          # Research: MR resolves in 3-10 candles
STALE_SIGNAL_MINUTES = 1       # Signals expire fast on 1m

# Cooldown — slower re-entry for quality
TRADE_COOLDOWN_SECONDS = 60

# =============================================================================
# MEAN-REVERSION ENGINE (the ONLY signal mode)
# =============================================================================
# Core: price stretches from VWAP → RSI extreme → volume/momentum decelerate
#        → price snaps back to VWAP
# Research: 53.8% WR@10m, +0.017% avg PnL per signal

# VWAP deviation (in ATR units) — how far price must stretch
VWAP_DEVIATION_ENTRY = 1.2     # Min deviation for entry (ATR units)
VWAP_DEVIATION_STRONG = 2.0    # High confidence (ATR units)

# RSI thresholds for MR
RSI_MR_OVERSOLD = 28           # RSI < 28 for MR long
RSI_MR_OVERBOUGHT = 72         # RSI > 72 for MR short
RSI_MR_EXTREME_LOW = 20        # Extreme = high confidence
RSI_MR_EXTREME_HIGH = 80       # Extreme = high confidence

# Bollinger Bands (new in v3.0)
BB_PERIOD = 20
BB_STD = 2.0                   # Standard 2-sigma bands

# Volume conditions for MR
# For MR, we want FADING volume (exhaustion), not acceleration
MR_VOLUME_FADE_MAX = 0.90     # Volume must be < 90% of MA (fading)
MR_VOLUME_SPIKE_REJECT = 2.0  # Reject if volume > 2x MA (breakout, not reversion)

# Momentum deceleration
MR_REQUIRE_DECELERATION = True  # Price acceleration must be negative

# Candle structure for MR
MR_REJECTION_WICK_MIN = 0.5   # Wick > 50% of range = rejection candle
MR_DOJI_MAX_BODY = 0.30       # Body < 30% of range = indecision/reversal

# =============================================================================
# ORDER FLOW (kept — marginal edge for MR)
# =============================================================================
# For MR: we want flow showing exhaustion (opposing flow fading)
MIN_TAKER_IMBALANCE = 0.54

# =============================================================================
# SIGNAL QUALITY
# =============================================================================
MIN_SIGNAL_STRENGTH = 0.55     # Raised from 0.45 — quality over quantity

# =============================================================================
# REGIME DETECTION — MR only works in ranging markets
# =============================================================================
ADX_MAX_FOR_MR = 22            # Only trade when ADX < 22 (ranging)
ADX_STRONG_TREND = 30          # If ADX > 30 = strong trend → SKIP ALL

EMA_SPREAD_RANGING = 0.06      # EMA5-EMA21 spread < 0.06% = ranging

# Exhaustion filter (don't enter if already at target)
RSI_EXHAUSTION_LONG = 65       # Don't long if RSI already > 65
RSI_EXHAUSTION_SHORT = 35      # Don't short if RSI already < 35

# =============================================================================
# TIME-OF-DAY FILTER (from research_scalper.py)
# =============================================================================
# PnL@10m by hour (UTC):
#   GREEN: 0h(+0.115%), 1h(+0.053%), 5h(+0.047%), 14h(+0.019%),
#          17h(+0.017%), 20h(+0.053%), 23h(+0.051%)
#   RED:   2h(-0.051%), 3h(-0.022%), 4h(-0.038%), 6h(-0.053%),
#          8h(-0.028%), 9h(-0.005%), 11h(-0.027%), 15h(-0.050%),
#          16h(-0.053%), 18h(-0.014%), 21h(-0.083%)

TIME_FILTER_ENABLED = True
BAD_HOURS = {2, 3, 4, 6, 8, 9, 11, 15, 16, 21}  # Skip these (UTC)
GOOD_HOURS = {0, 1, 5, 14, 17, 20, 23}            # Boost these (UTC)

# =============================================================================
# COIN SELECTION
# =============================================================================
# Research PnL@10m: XRP(+0.009%), SOL(+0.003%), DOGE(-0.007%),
#                   PEPE(-0.005%), WIF(-0.009%)
# Priority order by research edge:
SCALPER_COINS = [
    'XRPUSDT',      # Best PnL in research
    'SOLUSDT',       # Second best
    'DOGEUSDT',      # Neutral
    '1000PEPEUSDT',  # Neutral
    'WIFUSDT',       # Weakest — may drop later
]

VOLATILE_COINS = ['DOGE', 'PEPE', 'WIF', 'FLOKI', 'BONK']
VOLATILE_ATR_BOOST = 1.15     # Slightly less than v2.0's 1.2

# =============================================================================
# DAILY LIMITS — conservative (fewer trades expected)
# =============================================================================
MAX_DAILY_TRADES = 15          # Fewer but higher quality
MAX_DAILY_LOSS_PCT = 1.5       # 1.5% daily loss limit
MAX_CONSECUTIVE_LOSSES = 4     # More patience (MR can have short streaks)
LOSS_STREAK_COOLDOWN_MINS = 30 # Longer cooldown

# =============================================================================
# SMART ENTRY TIMING
# =============================================================================
CANDLE_OPEN_AVOID_SECS = 10
PREFER_LATE_CANDLE = True
ROUND_NUMBER_PROXIMITY_PCT = 0.05

# =============================================================================
# 5M CONFIRMATION (for MR: 5m RSI extreme helps confirm exhaustion)
# =============================================================================
REQUIRE_5M_RSI_EXTREME = False  # Don't require — but boost if present
FIVEM_RSI_OVERSOLD = 35
FIVEM_RSI_OVERBOUGHT = 65

# =============================================================================
# LOGGING
# =============================================================================
LOG_FILE = "scalper.log"
LOG_LEVEL = "INFO"
