"""
Volatility-Adaptive Risk Engine v4.0
=====================================
Replaces fixed SL/TP with ATR-normalized, regime-aware risk parameters.

Root cause from analysis: 68% of losses are premature stop-outs in <10 minutes.
The old fixed 0.4-0.8% SL was too tight for most coins.

This engine provides:
- ATR-multiplier based SL (adapts to each coin's volatility)
- Volatility-normalized TP (wider in trends, tighter in ranges)
- Time-based decay stops (kill losers that stagnate)
- Dynamic trailing with ATR callback
- Coin-specific volatility profiles
"""
import math
import numpy as np
import pandas as pd
from typing import Dict, Optional, Tuple
from dataclasses import dataclass
from datetime import datetime, timedelta

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class RiskParameters:
    """Computed risk parameters for a specific trade"""
    stop_loss_price: float
    take_profit_price: float
    stop_loss_pct: float
    take_profit_pct: float
    position_size_multiplier: float  # 0.1 - 1.5
    trailing_activation_pct: float
    trailing_callback_pct: float
    max_hold_minutes: int  # Time-based stop
    atr_multiplier_sl: float
    atr_multiplier_tp: float
    risk_reward_ratio: float
    notes: str = ""


class VolatilityRiskEngine:
    """
    Volatility-adaptive risk management.
    
    Computes per-trade SL/TP/sizing based on:
    - Current ATR and historical ATR percentile
    - Regime state (trending vs ranging vs breakout)
    - Coin volatility profile
    - Trade direction quality (longs 81% WR vs shorts 29%)
    """
    
    # ATR multipliers for SL computation
    # Higher = wider SL (more room for noise)
    # Based on analysis: winners need avg 18.5min, losers stop in 3.5min median
    DEFAULT_SL_ATR_MULT = 2.0    # 2x ATR for stop loss
    DEFAULT_TP_ATR_MULT = 4.0    # 4x ATR for take profit (2:1 R:R minimum)
    
    # Time-based stops (minutes) — kill stagnating trades
    MAX_HOLD_TRENDING = 180     # 3 hours in trend
    MAX_HOLD_RANGING = 60       # 1 hour in range
    MAX_HOLD_BREAKOUT = 120     # 2 hours in breakout
    
    # Coin volatility memory
    _coin_profiles: Dict[str, dict] = {}
    
    def __init__(self):
        self._trade_entry_times: Dict[str, datetime] = {}
    
    def compute_risk_params(
        self,
        entry_price: float,
        side: str,  # 'LONG' or 'SHORT'
        atr: float,
        df: pd.DataFrame,
        symbol: str = "",
        regime_state=None,
    ) -> RiskParameters:
        """
        Compute adaptive SL/TP/sizing for a trade.
        
        Args:
            entry_price: Trade entry price
            side: 'LONG' or 'SHORT'
            atr: Current ATR value
            df: Recent OHLCV data for volatility analysis
            symbol: Trading symbol
            regime_state: RegimeState from AdvancedRegimeClassifier
            
        Returns:
            RiskParameters with all computed values
        """
        if atr <= 0 or math.isnan(atr):
            atr = entry_price * 0.01  # Fallback: 1% ATR
        
        atr_pct = (atr / entry_price) * 100
        
        # =====================================================================
        # STEP 1: Get base ATR multipliers
        # =====================================================================
        sl_mult, tp_mult = self._get_atr_multipliers(atr_pct, regime_state)
        
        # =====================================================================
        # STEP 2: Adjust for volatility percentile (is current vol unusual?)
        # =====================================================================
        vol_adjust = self._volatility_adjustment(df, atr)
        sl_mult *= vol_adjust['sl_factor']
        tp_mult *= vol_adjust['tp_factor']
        
        # =====================================================================
        # STEP 3: Direction quality adjustment
        # From analysis: Longs WR=81%, Shorts WR=29%
        # =====================================================================
        direction_adjust = self._direction_adjustment(side)
        position_size_mult = direction_adjust['size_multiplier']
        
        # =====================================================================
        # STEP 4: Coin-specific adjustment
        # =====================================================================
        coin_adjust = self._coin_adjustment(symbol, atr_pct)
        sl_mult *= coin_adjust['sl_factor']
        tp_mult *= coin_adjust['tp_factor']
        position_size_mult *= coin_adjust['size_factor']
        
        # =====================================================================
        # STEP 5: Regime adjustment
        # =====================================================================
        if regime_state:
            sl_mult *= regime_state.recommended_sl_multiplier
            tp_mult *= regime_state.recommended_tp_multiplier
            position_size_mult *= regime_state.recommended_position_size_mult
        
        # =====================================================================
        # STEP 6: Structure-based refinement — widen SL to nearest swing
        # =====================================================================
        structure_sl = self._structure_based_sl(entry_price, side, df)
        atr_sl_distance = atr * sl_mult
        
        # Use the wider of ATR-based or structure-based SL
        sl_distance = max(atr_sl_distance, structure_sl)
        
        # Enforce minimum SL: at least 0.6% (avoids noise stops)
        min_sl_distance = entry_price * 0.006
        sl_distance = max(sl_distance, min_sl_distance)
        
        # Enforce maximum SL: no more than 2% (capital protection)
        max_sl_distance = entry_price * 0.02
        sl_distance = min(sl_distance, max_sl_distance)
        
        # TP distance
        tp_distance = atr * tp_mult
        # Minimum TP: at least 2x SL distance (maintain R:R)
        tp_distance = max(tp_distance, sl_distance * 2.0)
        
        # =====================================================================
        # STEP 7: Compute prices
        # =====================================================================
        if side == 'LONG':
            sl_price = entry_price - sl_distance
            tp_price = entry_price + tp_distance
        else:
            sl_price = entry_price + sl_distance
            tp_price = entry_price - tp_distance
        
        sl_pct = (sl_distance / entry_price) * 100
        tp_pct = (tp_distance / entry_price) * 100
        rr = tp_pct / sl_pct if sl_pct > 0 else 2.0
        
        # =====================================================================
        # STEP 8: Trailing stop parameters (ATR-adaptive)
        # =====================================================================
        trailing_activation = atr_pct * 2.0  # Activate trail after 2x ATR profit
        trailing_activation = max(trailing_activation, 0.8)  # Min 0.8%
        trailing_activation = min(trailing_activation, 3.0)  # Max 3.0%
        
        trailing_callback = atr_pct * 0.8  # Callback = 0.8x ATR
        trailing_callback = max(trailing_callback, 0.3)  # Min 0.3%
        trailing_callback = min(trailing_callback, 1.5)  # Max 1.5%
        
        # =====================================================================
        # STEP 9: Time-based stop
        # =====================================================================
        if regime_state:
            regime_name = regime_state.regime.value
            if 'trending' in regime_name:
                max_hold = self.MAX_HOLD_TRENDING
            elif 'breakout' in regime_name:
                max_hold = self.MAX_HOLD_BREAKOUT
            else:
                max_hold = self.MAX_HOLD_RANGING
        else:
            max_hold = self.MAX_HOLD_RANGING
        
        # Clamp size multiplier
        position_size_mult = max(0.1, min(1.5, position_size_mult))
        
        notes = (f"ATR%={atr_pct:.2f} SL_mult={sl_mult:.2f} TP_mult={tp_mult:.2f} "
                 f"vol_adj={vol_adjust['sl_factor']:.2f} dir={direction_adjust['label']}")
        
        return RiskParameters(
            stop_loss_price=sl_price,
            take_profit_price=tp_price,
            stop_loss_pct=sl_pct,
            take_profit_pct=tp_pct,
            position_size_multiplier=position_size_mult,
            trailing_activation_pct=trailing_activation,
            trailing_callback_pct=trailing_callback,
            max_hold_minutes=max_hold,
            atr_multiplier_sl=sl_mult,
            atr_multiplier_tp=tp_mult,
            risk_reward_ratio=rr,
            notes=notes,
        )
    
    def check_time_stop(self, symbol: str, entry_time: datetime, max_hold_minutes: int) -> bool:
        """Check if trade has exceeded max hold time without significant movement."""
        elapsed = (datetime.now() - entry_time).total_seconds() / 60
        if elapsed > max_hold_minutes:
            logger.info(f"{symbol}: Time stop triggered ({elapsed:.0f} min > {max_hold_minutes} min limit)")
            return True
        return False
    
    def compute_dynamic_trailing(
        self,
        entry_price: float,
        current_price: float,
        atr: float,
        side: str,
        current_sl: float,
    ) -> Optional[float]:
        """
        Compute ATR-adaptive trailing stop.
        
        Returns new SL price if it should be moved, None otherwise.
        """
        if atr <= 0 or math.isnan(atr):
            return None
        
        atr_pct = (atr / current_price) * 100
        
        # Trailing callback = 1.5x ATR
        trail_distance = atr * 1.5
        
        if side == 'LONG':
            profit_pct = ((current_price - entry_price) / entry_price) * 100
            # Only trail after 2x ATR profit
            if profit_pct > atr_pct * 2:
                new_sl = current_price - trail_distance
                # Only move SL up, never down
                if new_sl > current_sl:
                    return new_sl
        else:  # SHORT
            profit_pct = ((entry_price - current_price) / entry_price) * 100
            if profit_pct > atr_pct * 2:
                new_sl = current_price + trail_distance
                if new_sl < current_sl:
                    return new_sl
        
        return None
    
    # =========================================================================
    # INTERNAL COMPUTATION HELPERS
    # =========================================================================
    
    def _get_atr_multipliers(self, atr_pct: float, regime_state=None) -> Tuple[float, float]:
        """Get ATR multipliers based on current volatility and regime."""
        # Base multipliers
        if atr_pct < 0.5:
            # Very low volatility — use tighter stops
            sl_mult = 2.5
            tp_mult = 5.0
        elif atr_pct < 1.0:
            # Normal volatility
            sl_mult = 2.0
            tp_mult = 4.0
        elif atr_pct < 2.0:
            # High volatility
            sl_mult = 1.8
            tp_mult = 3.5
        else:
            # Very high volatility — reduce exposure
            sl_mult = 1.5
            tp_mult = 3.0
        
        return sl_mult, tp_mult
    
    def _volatility_adjustment(self, df: pd.DataFrame, current_atr: float) -> dict:
        """Adjust based on where current ATR sits in recent history."""
        if 'atr' not in df.columns or len(df) < 30:
            return {'sl_factor': 1.0, 'tp_factor': 1.0}
        
        atr_series = df['atr'].dropna().iloc[-50:]
        if len(atr_series) < 10:
            return {'sl_factor': 1.0, 'tp_factor': 1.0}
        
        percentile = (atr_series < current_atr).sum() / len(atr_series) * 100
        
        if percentile > 90:
            # Extremely high vol — widen SL significantly
            return {'sl_factor': 1.4, 'tp_factor': 1.2}
        elif percentile > 70:
            return {'sl_factor': 1.2, 'tp_factor': 1.1}
        elif percentile < 10:
            # Very low vol — tighten slightly
            return {'sl_factor': 0.8, 'tp_factor': 0.9}
        elif percentile < 30:
            return {'sl_factor': 0.9, 'tp_factor': 0.95}
        
        return {'sl_factor': 1.0, 'tp_factor': 1.0}
    
    def _direction_adjustment(self, side: str) -> dict:
        """
        Adjust sizing based on direction quality.
        From live analysis: Longs WR=81%, Shorts WR=29%.
        """
        if side == 'LONG':
            return {
                'size_multiplier': 1.2,  # Larger size for longs (proven edge)
                'label': 'long_boost'
            }
        else:
            return {
                'size_multiplier': 0.6,  # Smaller size for shorts (unproven)
                'label': 'short_reduce'
            }
    
    def _coin_adjustment(self, symbol: str, atr_pct: float) -> dict:
        """
        Coin-specific adjustments based on observed behavior.
        Updates the coin volatility profile over time.
        """
        # Update profile
        if symbol not in self._coin_profiles:
            self._coin_profiles[symbol] = {
                'atr_samples': [],
                'avg_atr': atr_pct,
            }
        
        profile = self._coin_profiles[symbol]
        profile['atr_samples'].append(atr_pct)
        if len(profile['atr_samples']) > 100:
            profile['atr_samples'] = profile['atr_samples'][-100:]
        profile['avg_atr'] = np.mean(profile['atr_samples'])
        
        # Known good coins get boosted, known bad get reduced
        # From live data: HYPE profitable, BONK/PEPE/XRP all 0% WR
        good_coins = ['HYPE']
        bad_coins = ['BONK', 'PEPE', 'XRP', 'DOGE', 'SHIB', 'WIF', 'FLOKI']
        
        if any(c in symbol for c in good_coins):
            return {'sl_factor': 1.0, 'tp_factor': 1.0, 'size_factor': 1.3}
        elif any(c in symbol for c in bad_coins):
            return {'sl_factor': 1.2, 'tp_factor': 0.8, 'size_factor': 0.4}
        
        # High-volatility coins need wider stops
        if atr_pct > 2.0:
            return {'sl_factor': 1.3, 'tp_factor': 1.0, 'size_factor': 0.5}
        
        return {'sl_factor': 1.0, 'tp_factor': 1.0, 'size_factor': 1.0}
    
    def _structure_based_sl(self, entry_price: float, side: str, df: pd.DataFrame) -> float:
        """
        Find the nearest swing high/low and place SL behind it.
        Returns SL distance in absolute price terms.
        """
        if len(df) < 12:
            return entry_price * 0.008  # 0.8% fallback
        
        lookback = min(20, len(df))
        recent = df.tail(lookback)
        
        if side == 'LONG':
            # SL below recent swing low + buffer
            swing_low = recent['low'].min()
            buffer = entry_price * 0.001  # 0.1% buffer
            sl_distance = (entry_price - swing_low) + buffer
        else:
            # SL above recent swing high + buffer
            swing_high = recent['high'].max()
            buffer = entry_price * 0.001
            sl_distance = (swing_high - entry_price) + buffer
        
        return max(sl_distance, 0)
