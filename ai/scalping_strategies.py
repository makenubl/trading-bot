"""
Algorithmic Scalping Strategy Module.

Contains four production-grade scalping strategies:
  1. GridScalper        — Dynamic grid trading with ATR-based spacing
  2. MarketMaker        — Spread capture via bid/ask imbalance
  3. MomentumScalper    — Short-burst momentum breakout
  4. MeanReversionScalper — Bollinger / RSI mean-reversion entries

All strategies expose a unified ``generate_signal(df, symbol)`` interface
returning a dict with direction, strength, sl, tp, and reason.
"""
import numpy as np
import pandas as pd
from typing import Dict, Optional, List
from dataclasses import dataclass

from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class ScalpSignal:
    """Unified signal output from any scalping strategy."""
    strategy: str
    direction: str       # 'LONG', 'SHORT', or 'NEUTRAL'
    strength: float      # 0.0 – 1.0
    entry_price: float
    stop_loss: float
    take_profit: float
    reasons: List[str]

    @property
    def is_valid(self) -> bool:
        return self.direction in ('LONG', 'SHORT') and self.strength > 0


# ════════════════════════════════════════════════════════════════════════════
#  1. GRID SCALPER
# ════════════════════════════════════════════════════════════════════════════

class GridScalper:
    """
    Dynamic grid trading strategy.
    
    Places virtual limit orders at ATR-spaced grid levels.
    When price reaches a grid level, generates a mean-reversion signal
    back toward the grid centre.
    
    Works best in ranging / low-volatility environments.
    """

    def __init__(
        self,
        grid_lines: int = 5,
        atr_multiplier: float = 0.5,
        min_adx: float = 30,       # ADX *below* this = ranging → grid works
        profit_target_atr: float = 0.3,
        stop_loss_atr: float = 0.8,
    ):
        self.grid_lines = grid_lines
        self.atr_multiplier = atr_multiplier
        self.min_adx = min_adx
        self.profit_target_atr = profit_target_atr
        self.stop_loss_atr = stop_loss_atr

    def generate_signal(self, df: pd.DataFrame, symbol: str = "") -> Optional[ScalpSignal]:
        if len(df) < 50:
            return None

        latest = df.iloc[-1]
        close = float(latest['close'])
        atr = float(latest.get('atr', close * 0.01))
        adx = float(latest.get('adx', 25))
        bb_position = float(latest.get('bb_position', 0.5))

        # Grid only works in ranging markets (low ADX)
        if adx > self.min_adx:
            return None

        spacing = atr * self.atr_multiplier
        reasons = []

        # Calculate grid centre (recent VWAP or SMA)
        sma_20 = float(df['close'].tail(20).mean())
        grid_centre = sma_20

        # Grid levels
        grid_upper = [grid_centre + spacing * i for i in range(1, self.grid_lines + 1)]
        grid_lower = [grid_centre - spacing * i for i in range(1, self.grid_lines + 1)]

        direction = 'NEUTRAL'
        strength = 0.0

        # Check if price is at a grid level
        for i, level in enumerate(grid_upper):
            if close >= level:
                direction = 'SHORT'
                strength = min(0.5 + 0.1 * (i + 1), 1.0)
                reasons.append(f"Grid_upper_{i+1} ({level:.2f})")
                break

        if direction == 'NEUTRAL':
            for i, level in enumerate(grid_lower):
                if close <= level:
                    direction = 'LONG'
                    strength = min(0.5 + 0.1 * (i + 1), 1.0)
                    reasons.append(f"Grid_lower_{i+1} ({level:.2f})")
                    break

        if direction == 'NEUTRAL':
            return None

        # Boost strength if BB confirms
        if direction == 'LONG' and bb_position < 0.15:
            strength = min(strength + 0.15, 1.0)
            reasons.append("BB_lower_confirm")
        elif direction == 'SHORT' and bb_position > 0.85:
            strength = min(strength + 0.15, 1.0)
            reasons.append("BB_upper_confirm")

        reasons.append(f"ADX={adx:.1f}_ranging")

        sl = atr * self.stop_loss_atr
        tp = atr * self.profit_target_atr

        if direction == 'LONG':
            stop_loss = close - sl
            take_profit = close + tp
        else:
            stop_loss = close + sl
            take_profit = close - tp

        return ScalpSignal(
            strategy='GridScalper',
            direction=direction,
            strength=strength,
            entry_price=close,
            stop_loss=stop_loss,
            take_profit=take_profit,
            reasons=reasons,
        )


# ════════════════════════════════════════════════════════════════════════════
#  2. MARKET MAKER (Spread Capture)
# ════════════════════════════════════════════════════════════════════════════

class MarketMaker:
    """
    Simulated market-making strategy via spread capture.
    
    Uses bid/ask approximation from high-low and volume imbalance
    to detect favorable spread conditions. 
    Enters when spread widens + volume dries up (fill probability rises).
    
    Note: True HFT market-making requires co-located servers and L2 data.
    This approximates the logic using candle data.
    """

    def __init__(
        self,
        min_spread_atr: float = 0.3,    # Min spread (ATR multiple) to trade
        max_spread_atr: float = 1.5,    # Max spread (too wide = dangerous)
        volume_filter: float = 0.7,     # Volume ratio below which spread widens
        profit_target_bps: float = 5,   # 5 bps target
        stop_loss_bps: float = 15,      # 15 bps stop
    ):
        self.min_spread_atr = min_spread_atr
        self.max_spread_atr = max_spread_atr
        self.volume_filter = volume_filter
        self.profit_target_bps = profit_target_bps
        self.stop_loss_bps = stop_loss_bps

    def generate_signal(self, df: pd.DataFrame, symbol: str = "") -> Optional[ScalpSignal]:
        if len(df) < 30:
            return None

        latest = df.iloc[-1]
        close = float(latest['close'])
        high = float(latest['high'])
        low = float(latest['low'])
        atr = float(latest.get('atr', close * 0.01))
        volume_ratio = float(latest.get('volume_ratio', 1.0))
        rsi = float(latest.get('rsi', 50))

        # Approximate spread from high-low range
        spread = (high - low) / close
        spread_atr = (high - low) / atr if atr > 0 else 1.0

        # Only trade when spread is in the sweet spot
        if spread_atr < self.min_spread_atr or spread_atr > self.max_spread_atr:
            return None

        # Prefer low-volume periods (spread reverts when volume returns)
        if volume_ratio > self.volume_filter:
            return None

        reasons = [f"Spread={spread*10000:.1f}bps", f"Vol_ratio={volume_ratio:.2f}"]

        # Direction based on where close is within the candle
        candle_position = (close - low) / (high - low) if high != low else 0.5

        if candle_position < 0.35:
            direction = 'LONG'
            reasons.append("Close_near_low→buy_dip")
        elif candle_position > 0.65:
            direction = 'SHORT'
            reasons.append("Close_near_high→sell_rip")
        else:
            return None

        # RSI confirmation
        strength = 0.5
        if direction == 'LONG' and rsi < 45:
            strength += 0.15
            reasons.append(f"RSI={rsi:.0f}_confirms")
        elif direction == 'SHORT' and rsi > 55:
            strength += 0.15
            reasons.append(f"RSI={rsi:.0f}_confirms")

        tp_dist = close * self.profit_target_bps / 10_000
        sl_dist = close * self.stop_loss_bps / 10_000

        if direction == 'LONG':
            stop_loss = close - sl_dist
            take_profit = close + tp_dist
        else:
            stop_loss = close + sl_dist
            take_profit = close - tp_dist

        return ScalpSignal(
            strategy='MarketMaker',
            direction=direction,
            strength=min(strength, 1.0),
            entry_price=close,
            stop_loss=stop_loss,
            take_profit=take_profit,
            reasons=reasons,
        )


# ════════════════════════════════════════════════════════════════════════════
#  3. MOMENTUM SCALPER
# ════════════════════════════════════════════════════════════════════════════

class MomentumScalper:
    """
    Short-burst momentum scalping.
    
    Detects sudden directional moves (momentum ignition) and rides them
    for a few bars. Uses volume surge + price acceleration as triggers.
    
    Works best in trending / high-ADX environments.
    """

    def __init__(
        self,
        min_momentum_pct: float = 0.3,    # Min 1-bar price change %
        volume_surge: float = 1.5,         # Volume > 1.5x average
        min_adx: float = 20,              # ADX threshold
        atr_tp_mult: float = 1.5,
        atr_sl_mult: float = 0.8,
    ):
        self.min_momentum_pct = min_momentum_pct
        self.volume_surge = volume_surge
        self.min_adx = min_adx
        self.atr_tp_mult = atr_tp_mult
        self.atr_sl_mult = atr_sl_mult

    def generate_signal(self, df: pd.DataFrame, symbol: str = "") -> Optional[ScalpSignal]:
        if len(df) < 30:
            return None

        latest = df.iloc[-1]
        prev = df.iloc[-2]
        close = float(latest['close'])
        prev_close = float(prev['close'])
        volume_ratio = float(latest.get('volume_ratio', 1.0))
        adx = float(latest.get('adx', 25))
        atr = float(latest.get('atr', close * 0.01))
        macd_hist = float(latest.get('macd_hist', 0))
        ema_9 = float(latest.get('ema_9', close))
        ema_21 = float(latest.get('ema_21', close))

        # Price change
        pct_change = (close - prev_close) / prev_close * 100

        if abs(pct_change) < self.min_momentum_pct:
            return None
        if volume_ratio < self.volume_surge:
            return None
        if adx < self.min_adx:
            return None

        reasons = [f"Momentum={pct_change:+.2f}%", f"Vol_surge={volume_ratio:.1f}x"]

        if pct_change > 0:
            direction = 'LONG'
            reasons.append("Bullish_burst")
        else:
            direction = 'SHORT'
            reasons.append("Bearish_burst")

        strength = 0.5

        # EMA alignment boost
        if direction == 'LONG' and ema_9 > ema_21:
            strength += 0.15
            reasons.append("EMA_aligned↑")
        elif direction == 'SHORT' and ema_9 < ema_21:
            strength += 0.15
            reasons.append("EMA_aligned↓")

        # MACD confirmation
        if direction == 'LONG' and macd_hist > 0:
            strength += 0.10
            reasons.append("MACD+")
        elif direction == 'SHORT' and macd_hist < 0:
            strength += 0.10
            reasons.append("MACD-")

        # ADX strength boost
        if adx > 35:
            strength += 0.10
            reasons.append(f"Strong_trend_adx={adx:.0f}")

        sl_dist = atr * self.atr_sl_mult
        tp_dist = atr * self.atr_tp_mult

        if direction == 'LONG':
            stop_loss = close - sl_dist
            take_profit = close + tp_dist
        else:
            stop_loss = close + sl_dist
            take_profit = close - tp_dist

        return ScalpSignal(
            strategy='MomentumScalper',
            direction=direction,
            strength=min(strength, 1.0),
            entry_price=close,
            stop_loss=stop_loss,
            take_profit=take_profit,
            reasons=reasons,
        )


# ════════════════════════════════════════════════════════════════════════════
#  4. MEAN REVERSION SCALPER
# ════════════════════════════════════════════════════════════════════════════

class MeanReversionScalper:
    """
    Mean-reversion scalping using Bollinger Bands + RSI.
    
    Enters counter-trend when price is at statistical extremes
    and momentum is exhausted (RSI reversal signals).
    
    Works best in ranging / sideways markets (ADX < 25).
    """

    def __init__(
        self,
        rsi_oversold: int = 30,
        rsi_overbought: int = 70,
        bb_extreme: float = 0.05,     # Price within 5% of BB edge
        min_bb_width: float = 0.01,   # Minimum BB width (too tight = no room)
        atr_tp_mult: float = 1.0,
        atr_sl_mult: float = 1.2,
    ):
        self.rsi_oversold = rsi_oversold
        self.rsi_overbought = rsi_overbought
        self.bb_extreme = bb_extreme
        self.min_bb_width = min_bb_width
        self.atr_tp_mult = atr_tp_mult
        self.atr_sl_mult = atr_sl_mult

    def generate_signal(self, df: pd.DataFrame, symbol: str = "") -> Optional[ScalpSignal]:
        if len(df) < 30:
            return None

        latest = df.iloc[-1]
        close = float(latest['close'])
        rsi = float(latest.get('rsi', 50))
        bb_position = float(latest.get('bb_position', 0.5))
        bb_width = float(latest.get('bb_width', 0.02))
        atr = float(latest.get('atr', close * 0.01))
        adx = float(latest.get('adx', 25))
        stoch_k = float(latest.get('stoch_k', 50))
        stoch_d = float(latest.get('stoch_d', 50))

        if bb_width < self.min_bb_width:
            return None

        reasons = []
        direction = 'NEUTRAL'
        strength = 0.0

        # ── Oversold Bounce ──
        if rsi < self.rsi_oversold and bb_position < self.bb_extreme:
            direction = 'LONG'
            strength = 0.5
            reasons.append(f"RSI_oversold={rsi:.0f}")
            reasons.append(f"BB_lower={bb_position:.2f}")

            # Stochastic confirmation
            if stoch_k < 20 and stoch_k > stoch_d:
                strength += 0.20
                reasons.append("Stoch_cross_up")
            elif stoch_k < 20:
                strength += 0.10
                reasons.append("Stoch_oversold")

        # ── Overbought Rejection ──
        elif rsi > self.rsi_overbought and bb_position > (1 - self.bb_extreme):
            direction = 'SHORT'
            strength = 0.5
            reasons.append(f"RSI_overbought={rsi:.0f}")
            reasons.append(f"BB_upper={bb_position:.2f}")

            if stoch_k > 80 and stoch_k < stoch_d:
                strength += 0.20
                reasons.append("Stoch_cross_down")
            elif stoch_k > 80:
                strength += 0.10
                reasons.append("Stoch_overbought")

        if direction == 'NEUTRAL':
            return None

        # Ranging market bonus
        if adx < 25:
            strength += 0.10
            reasons.append(f"Ranging_ADX={adx:.0f}")

        sl_dist = atr * self.atr_sl_mult
        tp_dist = atr * self.atr_tp_mult

        if direction == 'LONG':
            stop_loss = close - sl_dist
            take_profit = close + tp_dist
        else:
            stop_loss = close + sl_dist
            take_profit = close - tp_dist

        return ScalpSignal(
            strategy='MeanReversion',
            direction=direction,
            strength=min(strength, 1.0),
            entry_price=close,
            stop_loss=stop_loss,
            take_profit=take_profit,
            reasons=reasons,
        )


# ════════════════════════════════════════════════════════════════════════════
#  STRATEGY REGISTRY — convenience access
# ════════════════════════════════════════════════════════════════════════════

ALL_SCALPING_STRATEGIES = {
    'grid': GridScalper,
    'market_maker': MarketMaker,
    'momentum': MomentumScalper,
    'mean_reversion': MeanReversionScalper,
}


def get_all_signals(df: pd.DataFrame, symbol: str = "") -> List[ScalpSignal]:
    """Run all scalping strategies and collect signals."""
    signals = []
    for name, cls in ALL_SCALPING_STRATEGIES.items():
        try:
            strategy = cls()
            signal = strategy.generate_signal(df, symbol)
            if signal and signal.is_valid:
                signals.append(signal)
        except Exception as e:
            logger.debug(f"Strategy {name} error: {e}")
    return signals
