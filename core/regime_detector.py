"""
Market Regime Detection Module
Uses BTC daily chart as macro market proxy to classify regime:
  - BEAR:     EMA50 < EMA200, price below EMA200 → shorts only
  - BULL:     EMA50 > EMA200, price above EMA200 → pause or longs only
  - SIDEWAYS: EMAs close together, low ADX       → reduced size, shorts preferred
  - VOLATILE: High ATR ratio, high ADX           → wider stops, reduced size

Updates every 4 hours (6x/day). Caches state to avoid API spam.
"""
import time
import math
from enum import Enum
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional, Dict

import pandas as pd
import numpy as np

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)


class MarketRegime(Enum):
    BEAR = "BEAR"
    BULL = "BULL"
    SIDEWAYS = "SIDEWAYS"
    VOLATILE = "VOLATILE"
    UNKNOWN = "UNKNOWN"


@dataclass
class RegimeState:
    """Current market regime with metadata"""
    regime: MarketRegime = MarketRegime.UNKNOWN
    confidence: float = 0.0          # 0-1 how confident we are
    btc_price: float = 0.0
    ema50: float = 0.0
    ema200: float = 0.0
    adx: float = 0.0
    atr_ratio: float = 0.0          # Current ATR / 20-period avg ATR
    price_vs_ema200_pct: float = 0.0 # How far price is from EMA200
    trend_strength: float = 0.0     # -1 to +1 (bear to bull)
    last_updated: Optional[datetime] = None
    update_count: int = 0
    
    # Direction permissions based on regime
    allow_longs: bool = False
    allow_shorts: bool = True
    position_size_multiplier: float = 1.0
    
    def __str__(self):
        return (
            f"Regime: {self.regime.value} (conf={self.confidence:.0%}) | "
            f"BTC=${self.btc_price:.0f} | EMA50={self.ema50:.0f} EMA200={self.ema200:.0f} | "
            f"ADX={self.adx:.1f} | Longs={'✓' if self.allow_longs else '✗'} "
            f"Shorts={'✓' if self.allow_shorts else '✗'} | "
            f"Size={self.position_size_multiplier:.0%}"
        )


class RegimeDetector:
    """
    Detects market regime using BTC as macro proxy.
    
    Logic:
    - Fetches BTC/USDT daily candles (200 bars for EMA200)
    - Classifies using EMA crossover + price position + ADX
    - Caches for 4 hours to minimize API calls
    - Falls back to BEAR (safest) on any error
    """
    
    # How often to refresh (seconds) — 4 hours
    REFRESH_INTERVAL = 4 * 60 * 60
    
    # BTC symbol for regime detection
    REGIME_SYMBOL = "BTCUSDT"
    REGIME_TIMEFRAME = "1d"  # Daily candles for macro view
    REGIME_CANDLES = 250      # Need 200+ for EMA200
    
    def __init__(self, exchange=None):
        self.exchange = exchange
        self.state = RegimeState()
        self._last_fetch_time = 0
        
        logger.info("Regime Detector initialized")
    
    def set_exchange(self, exchange):
        """Set exchange after initialization"""
        self.exchange = exchange
    
    def get_regime(self, force_refresh: bool = False) -> RegimeState:
        """
        Get current market regime. Refreshes if stale.
        
        Args:
            force_refresh: Force a new analysis regardless of cache
            
        Returns:
            RegimeState with current regime and trading permissions
        """
        now = time.time()
        
        # Check if we need to refresh
        if not force_refresh and (now - self._last_fetch_time) < self.REFRESH_INTERVAL:
            return self.state
        
        # If regime detection is disabled, return default bear state
        if not getattr(settings, 'REGIME_DETECTION_ENABLED', False):
            self.state.regime = MarketRegime.BEAR
            self.state.allow_longs = False
            self.state.allow_shorts = True
            self.state.position_size_multiplier = 1.0
            return self.state
        
        if not self.exchange:
            logger.warning("Regime Detector: no exchange, defaulting to BEAR")
            self.state.regime = MarketRegime.BEAR
            return self.state
        
        try:
            self._analyze_regime()
            self._last_fetch_time = now
        except Exception as e:
            logger.error(f"Regime detection failed: {e} — keeping {self.state.regime.value}")
            # On error, don't update — keep last known regime
            # If first run, default to BEAR (safest)
            if self.state.regime == MarketRegime.UNKNOWN:
                self.state.regime = MarketRegime.BEAR
                self.state.allow_longs = False
                self.state.allow_shorts = True
                self.state.position_size_multiplier = 1.0
        
        return self.state
    
    def _analyze_regime(self):
        """Core regime analysis using BTC daily chart"""
        
        # Fetch BTC daily candles
        df = self.exchange.get_klines(
            self.REGIME_SYMBOL,
            self.REGIME_TIMEFRAME,
            self.REGIME_CANDLES
        )
        
        if df is None or len(df) < 200:
            logger.warning(f"Insufficient BTC data ({len(df) if df is not None else 0} candles)")
            return
        
        # Calculate indicators
        df['ema50'] = df['close'].ewm(span=50, adjust=False).mean()
        df['ema200'] = df['close'].ewm(span=200, adjust=False).mean()
        df['ema21'] = df['close'].ewm(span=21, adjust=False).mean()
        
        # ATR for volatility
        import ta
        df['atr'] = ta.volatility.average_true_range(df['high'], df['low'], df['close'], window=14)
        df['adx'] = ta.trend.adx(df['high'], df['low'], df['close'], window=14)
        
        latest = df.iloc[-1]
        prev = df.iloc[-2]
        
        btc_price = latest['close']
        ema50 = latest['ema50']
        ema200 = latest['ema200']
        ema21 = latest['ema21']
        adx = latest['adx'] if not math.isnan(latest['adx']) else 20.0
        atr = latest['atr'] if not math.isnan(latest['atr']) else btc_price * 0.02
        
        # ATR ratio (current vs 20-day average)
        avg_atr = df['atr'].rolling(20).mean().iloc[-1]
        atr_ratio = atr / avg_atr if avg_atr > 0 and not math.isnan(avg_atr) else 1.0
        
        # Price position relative to EMA200
        price_vs_ema200 = ((btc_price - ema200) / ema200) * 100
        
        # EMA50/EMA200 gap percentage
        ema_gap_pct = ((ema50 - ema200) / ema200) * 100
        
        # Trend strength: -1 (strong bear) to +1 (strong bull)
        # Based on price position, EMA alignment, and momentum
        trend_strength = 0.0
        
        # Price vs EMA200 component (-0.4 to +0.4)
        trend_strength += max(-0.4, min(0.4, price_vs_ema200 / 20))
        
        # EMA50 vs EMA200 component (-0.3 to +0.3)
        trend_strength += max(-0.3, min(0.3, ema_gap_pct / 10))
        
        # Short-term momentum: price vs EMA21 (-0.3 to +0.3)
        price_vs_ema21 = ((btc_price - ema21) / ema21) * 100
        trend_strength += max(-0.3, min(0.3, price_vs_ema21 / 5))
        
        # Clamp
        trend_strength = max(-1.0, min(1.0, trend_strength))
        
        # =====================================================================
        # REGIME CLASSIFICATION
        # =====================================================================
        
        old_regime = self.state.regime
        confidence = 0.0
        
        # Check for VOLATILE first (overrides trend-based classification)
        if atr_ratio > 1.8 and adx > 30:
            regime = MarketRegime.VOLATILE
            confidence = min(1.0, (atr_ratio - 1.5) / 1.0)
        
        # BULL: EMA50 > EMA200 AND price above EMA200
        elif ema50 > ema200 and btc_price > ema200:
            regime = MarketRegime.BULL
            # Confidence based on how clearly bullish
            confidence = min(1.0, max(0.3,
                (ema_gap_pct / 5) * 0.4 +          # EMA separation
                (price_vs_ema200 / 10) * 0.3 +      # Price above EMA200
                (adx / 40) * 0.3                     # Trend strength
            ))
        
        # BEAR: EMA50 < EMA200 AND price below EMA200
        elif ema50 < ema200 and btc_price < ema200:
            regime = MarketRegime.BEAR
            confidence = min(1.0, max(0.3,
                (abs(ema_gap_pct) / 5) * 0.4 +
                (abs(price_vs_ema200) / 10) * 0.3 +
                (adx / 40) * 0.3
            ))
        
        # SIDEWAYS: EMAs close together or mixed signals
        else:
            regime = MarketRegime.SIDEWAYS
            # Higher confidence when EMAs are very close
            ema_closeness = max(0, 1 - abs(ema_gap_pct) / 3)
            confidence = min(1.0, max(0.3, ema_closeness * 0.5 + (1 - adx / 40) * 0.5))
        
        # =====================================================================
        # TRADING PERMISSIONS based on regime
        # =====================================================================
        
        allow_longs = False
        allow_shorts = True
        size_multiplier = 1.0
        
        if regime == MarketRegime.BEAR:
            # v5.1: Allow BOTH directions in BEAR — let Master Engine's
            # 7-layer pipeline (MTF + Quality + AI) decide per-coin direction.
            # BTC bearish != all altcoins bearish. Blocking all longs killed
            # profitable altcoin long signals (HBAR, ONDO, DOGE, HYPE).
            allow_longs = True
            allow_shorts = True
            size_multiplier = 0.7  # Slightly reduced size for counter-trend longs
            
        elif regime == MarketRegime.BULL:
            # Bull market — shorts are dangerous
            bull_action = getattr(settings, 'REGIME_BULL_ACTION', 'pause')
            
            if bull_action == 'pause':
                # Safest: stop trading entirely in bull markets
                allow_longs = False
                allow_shorts = False
                size_multiplier = 0.0
            elif bull_action == 'longs_only':
                # Switch to longs (risky — our longs historically lose)
                allow_longs = True
                allow_shorts = False
                size_multiplier = 0.5  # Half size since longs are weaker
            elif bull_action == 'reduced_shorts':
                # Keep shorting but with much smaller size
                allow_longs = False
                allow_shorts = True
                size_multiplier = 0.3  # 30% size — counter-trend is risky
            
        elif regime == MarketRegime.SIDEWAYS:
            # v5.1: Allow both directions — Master Engine decides per-coin
            allow_longs = True
            allow_shorts = True
            size_multiplier = 0.8  # Slightly reduced in sideways
            
        elif regime == MarketRegime.VOLATILE:
            # High volatility — trade both directions with caution
            allow_longs = True
            allow_shorts = True
            size_multiplier = 0.5  # Half size during extreme vol
        
        # =====================================================================
        # UPDATE STATE
        # =====================================================================
        
        self.state = RegimeState(
            regime=regime,
            confidence=confidence,
            btc_price=btc_price,
            ema50=ema50,
            ema200=ema200,
            adx=adx,
            atr_ratio=atr_ratio,
            price_vs_ema200_pct=price_vs_ema200,
            trend_strength=trend_strength,
            last_updated=datetime.now(timezone.utc),
            update_count=self.state.update_count + 1,
            allow_longs=allow_longs,
            allow_shorts=allow_shorts,
            position_size_multiplier=size_multiplier,
        )
        
        # Log regime change
        if old_regime != regime:
            logger.warning(
                f"🔄 REGIME CHANGE: {old_regime.value} → {regime.value} | "
                f"BTC=${btc_price:.0f} | EMA50={ema50:.0f} EMA200={ema200:.0f} | "
                f"Longs={'✓' if allow_longs else '✗'} Shorts={'✓' if allow_shorts else '✗'} | "
                f"Size={size_multiplier:.0%}"
            )
        else:
            logger.info(f"Regime: {self.state}")
    
    def should_allow_trade(self, signal_type: str) -> tuple[bool, str]:
        """
        Check if a trade direction is allowed under current regime.
        
        Args:
            signal_type: "LONG" or "SHORT"
            
        Returns:
            (allowed: bool, reason: str)
        """
        state = self.get_regime()
        
        if signal_type == "LONG" and not state.allow_longs:
            return False, f"Longs blocked in {state.regime.value} regime (BTC=${state.btc_price:.0f})"
        
        if signal_type == "SHORT" and not state.allow_shorts:
            return False, f"Shorts blocked in {state.regime.value} regime (BTC=${state.btc_price:.0f})"
        
        return True, f"OK ({state.regime.value} regime)"
    
    def get_position_size_multiplier(self) -> float:
        """Get regime-adjusted position size multiplier (0.0 to 1.0)"""
        state = self.get_regime()
        return state.position_size_multiplier
