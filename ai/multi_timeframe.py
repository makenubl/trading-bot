"""
Multi-Timeframe Confirmation Engine v4.0
=========================================
Requires alignment across 3 timeframes before entry:
- 15m (primary): Signal generation + entry timing
- 1h (secondary): Trend confirmation + momentum check
- 4h (higher): Major trend direction filter

Key rule: NEVER trade counter-trend on HTF unless regime allows mean-reversion.

From analysis:
- Shorts against HTF uptrend had 29% WR (most losses)
- Longs WITH HTF trend had 81% WR (most wins)
"""
import math
import numpy as np
import pandas as pd
from typing import Optional, Dict, Tuple
from dataclasses import dataclass
from enum import Enum

from config import settings
from indicators import TechnicalIndicators
from utils.logger import get_logger

logger = get_logger(__name__)


class TimeframeAlignment(Enum):
    """Alignment state across timeframes"""
    STRONG_BULLISH = "strong_bullish"    # All TFs aligned up
    WEAK_BULLISH = "weak_bullish"        # Primary up, HTF neutral
    NEUTRAL = "neutral"                   # No alignment
    WEAK_BEARISH = "weak_bearish"        # Primary down, HTF neutral
    STRONG_BEARISH = "strong_bearish"    # All TFs aligned down
    CONFLICTING = "conflicting"          # TFs disagree


@dataclass
class MTFAnalysis:
    """Multi-timeframe analysis result"""
    alignment: TimeframeAlignment
    primary_trend: int       # -1, 0, 1
    secondary_trend: int     # -1, 0, 1
    higher_trend: int        # -1, 0, 1
    primary_momentum: float  # -1 to 1
    secondary_momentum: float
    higher_momentum: float
    allow_long: bool
    allow_short: bool
    confidence_boost: float  # 0.0 - 0.3 added to signal strength
    notes: str = ""


class MultiTimeframeEngine:
    """
    Multi-timeframe confirmation system.
    
    Analyzes trend, momentum, and structure across 3 timeframes
    to validate or reject primary timeframe signals.
    """
    
    def __init__(self):
        self._cached_analysis: Dict[str, MTFAnalysis] = {}
    
    def analyze(
        self,
        df_15m: pd.DataFrame,
        df_1h: Optional[pd.DataFrame],
        df_4h: Optional[pd.DataFrame],
        symbol: str = "",
        regime_state=None,
    ) -> MTFAnalysis:
        """
        Analyze multi-timeframe alignment.
        
        Args:
            df_15m: Primary timeframe data (15m)
            df_1h: Secondary timeframe data (1h)
            df_4h: Higher timeframe data (4h)
            symbol: Symbol name
            regime_state: Current market regime
            
        Returns:
            MTFAnalysis with alignment state and permissions
        """
        # Ensure indicators on all timeframes
        if len(df_15m) >= 50 and 'ema_fast' not in df_15m.columns:
            df_15m = TechnicalIndicators.add_all_indicators(df_15m)
        
        if df_1h is not None and len(df_1h) >= 50 and 'ema_fast' not in df_1h.columns:
            df_1h = TechnicalIndicators.add_all_indicators(df_1h)
        
        if df_4h is not None and len(df_4h) >= 50 and 'ema_fast' not in df_4h.columns:
            df_4h = TechnicalIndicators.add_all_indicators(df_4h)
        
        # Get trend and momentum for each timeframe
        p_trend, p_mom = self._analyze_timeframe(df_15m)
        
        if df_1h is not None and len(df_1h) >= 30:
            s_trend, s_mom = self._analyze_timeframe(df_1h)
        else:
            s_trend, s_mom = 0, 0.0
        
        if df_4h is not None and len(df_4h) >= 30:
            h_trend, h_mom = self._analyze_timeframe(df_4h)
        else:
            h_trend, h_mom = 0, 0.0
        
        # Determine alignment
        alignment = self._compute_alignment(p_trend, s_trend, h_trend)
        
        # Determine permissions based on alignment + regime
        allow_long, allow_short, confidence_boost = self._compute_permissions(
            alignment, p_trend, s_trend, h_trend, p_mom, s_mom, h_mom, regime_state
        )
        
        notes_parts = []
        if alignment in [TimeframeAlignment.STRONG_BULLISH, TimeframeAlignment.STRONG_BEARISH]:
            notes_parts.append("All TFs aligned")
        elif alignment == TimeframeAlignment.CONFLICTING:
            notes_parts.append("TFs conflicting")
        
        result = MTFAnalysis(
            alignment=alignment,
            primary_trend=p_trend,
            secondary_trend=s_trend,
            higher_trend=h_trend,
            primary_momentum=p_mom,
            secondary_momentum=s_mom,
            higher_momentum=h_mom,
            allow_long=allow_long,
            allow_short=allow_short,
            confidence_boost=confidence_boost,
            notes=" | ".join(notes_parts),
        )
        
        self._cached_analysis[symbol] = result
        return result
    
    def validate_signal_direction(
        self,
        signal_type: str,  # 'LONG' or 'SHORT'
        mtf: MTFAnalysis,
        regime_state=None,
    ) -> Tuple[bool, str]:
        """
        Validate a signal direction against MTF analysis.
        
        Returns:
            (approved, reason)
        """
        if signal_type == 'LONG':
            if not mtf.allow_long:
                return False, f"Long blocked: alignment={mtf.alignment.value} HTF_trend={mtf.higher_trend}"
            # v5.1: Removed extra HTF veto — alignment system already handles
            # direction filtering. The old check re-blocked trades that
            # CONFLICTING alignment had intentionally allowed.
            return True, "Long approved"
        
        else:  # SHORT
            if not mtf.allow_short:
                return False, f"Short blocked: alignment={mtf.alignment.value} HTF_trend={mtf.higher_trend}"
            # v5.1: Same as above — let alignment decide, don't double-block
            return True, "Short approved"
    
    def get_cached(self, symbol: str) -> Optional[MTFAnalysis]:
        """Get cached MTF analysis for a symbol."""
        return self._cached_analysis.get(symbol)
    
    # =========================================================================
    # INTERNAL METHODS
    # =========================================================================
    
    def _analyze_timeframe(self, df: pd.DataFrame) -> Tuple[int, float]:
        """
        Analyze a single timeframe for trend and momentum.
        
        Returns:
            (trend: -1/0/1, momentum: -1.0 to 1.0)
        """
        if len(df) < 20:
            return 0, 0.0
        
        latest = df.iloc[-1]
        prev = df.iloc[-2]
        
        # Trend from EMA structure
        trend = 0
        if 'trend' in df.columns:
            trend = int(latest['trend'])
        
        # Momentum composite: RSI + MACD direction + price momentum
        momentum = 0.0
        n_factors = 0
        
        # RSI momentum
        if 'rsi' in df.columns:
            rsi = latest['rsi']
            if not math.isnan(rsi):
                rsi_mom = (rsi - 50) / 50  # -1 to 1
                momentum += rsi_mom
                n_factors += 1
        
        # MACD momentum
        if 'macd_hist' in df.columns:
            macd = latest['macd_hist']
            prev_macd = prev['macd_hist']
            if not math.isnan(macd) and not math.isnan(prev_macd):
                if macd > 0 and macd > prev_macd:
                    momentum += 0.5
                elif macd < 0 and macd < prev_macd:
                    momentum -= 0.5
                n_factors += 1
        
        # Price momentum (5-period change)
        if 'price_change_5' in df.columns:
            pc5 = latest['price_change_5']
            if not math.isnan(pc5):
                momentum += np.clip(pc5 / 2.0, -1.0, 1.0)
                n_factors += 1
        
        if n_factors > 0:
            momentum /= n_factors
        
        return trend, round(momentum, 3)
    
    def _compute_alignment(self, p_trend: int, s_trend: int, h_trend: int) -> TimeframeAlignment:
        """Classify alignment state from 3 trend readings."""
        if p_trend == 1 and s_trend >= 0 and h_trend >= 0:
            if s_trend == 1 and h_trend == 1:
                return TimeframeAlignment.STRONG_BULLISH
            return TimeframeAlignment.WEAK_BULLISH
        
        if p_trend == -1 and s_trend <= 0 and h_trend <= 0:
            if s_trend == -1 and h_trend == -1:
                return TimeframeAlignment.STRONG_BEARISH
            return TimeframeAlignment.WEAK_BEARISH
        
        if (p_trend == 1 and h_trend == -1) or (p_trend == -1 and h_trend == 1):
            return TimeframeAlignment.CONFLICTING
        
        return TimeframeAlignment.NEUTRAL
    
    def _compute_permissions(
        self,
        alignment: TimeframeAlignment,
        p_trend: int, s_trend: int, h_trend: int,
        p_mom: float, s_mom: float, h_mom: float,
        regime_state=None,
    ) -> Tuple[bool, bool, float]:
        """
        Determine what's allowed based on alignment.
        
        Returns: (allow_long, allow_short, confidence_boost)
        """
        allow_mean_reversion = regime_state and regime_state.allow_mean_reversion if regime_state else False
        
        rules = {
            TimeframeAlignment.STRONG_BULLISH: (True, False, 0.20),
            TimeframeAlignment.WEAK_BULLISH: (True, allow_mean_reversion, 0.10),
            TimeframeAlignment.NEUTRAL: (True, True, 0.0),
            TimeframeAlignment.WEAK_BEARISH: (allow_mean_reversion, True, 0.10),
            TimeframeAlignment.STRONG_BEARISH: (False, True, 0.20),
            TimeframeAlignment.CONFLICTING: (False, False, -0.20),  # v6.0: Block BOTH directions when TFs conflict. No edge = no trade.
        }
        
        allow_long, allow_short, boost = rules.get(alignment, (True, True, 0.0))
        
        # If all momentums agree, extra boost
        all_bullish = p_mom > 0 and s_mom > 0 and h_mom > 0
        all_bearish = p_mom < 0 and s_mom < 0 and h_mom < 0
        
        if all_bullish or all_bearish:
            boost += 0.10
        
        return allow_long, allow_short, round(boost, 2)
