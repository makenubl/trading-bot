"""
Quick Gains Strategies - Higher risk/reward for small accounts
Target: 2x in hours with calculated risks
"""
import time
from typing import Optional, Dict, List
from dataclasses import dataclass
from enum import Enum
import pandas as pd

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)


class QuickStrategy(Enum):
    MOMENTUM_SCALP = "momentum_scalp"
    BREAKOUT = "breakout"
    FUNDING_FADE = "funding_fade"
    VOLATILITY_SQUEEZE = "volatility_squeeze"


@dataclass
class QuickSignal:
    """Quick trade signal"""
    symbol: str
    strategy: QuickStrategy
    side: str  # LONG or SHORT
    entry_price: float
    stop_loss: float
    take_profit: float
    confidence: float  # 0-1
    reason: str
    leverage: int = 5  # Higher leverage for small accounts
    

class QuickGainsStrategy:
    """
    Aggressive strategies for small accounts to grow quickly.
    Uses higher leverage but tight risk management.
    """
    
    def __init__(self, exchange):
        self.exchange = exchange
        self.active_signals: Dict[str, QuickSignal] = {}
        
    def scan_momentum_scalp(self, symbol: str, df: pd.DataFrame) -> Optional[QuickSignal]:
        """
        Momentum scalping - ride strong moves for quick profits
        
        Entry: Strong momentum with volume confirmation
        Target: 1-2% profit
        Stop: 0.5% loss
        """
        if len(df) < 20:
            return None
            
        latest = df.iloc[-1]
        prev = df.iloc[-2]
        
        # Calculate momentum
        price_change_5m = ((latest['close'] - df.iloc[-5]['close']) / df.iloc[-5]['close']) * 100
        price_change_1m = ((latest['close'] - prev['close']) / prev['close']) * 100
        
        # Volume spike detection
        avg_volume = df['volume'].rolling(20).mean().iloc[-1]
        volume_ratio = latest['volume'] / avg_volume if avg_volume > 0 else 0
        
        # Strong upward momentum with volume
        if price_change_5m > 0.8 and price_change_1m > 0.2 and volume_ratio > 2:
            entry = latest['close']
            stop_loss = entry * 0.995  # 0.5% stop
            take_profit = entry * 1.015  # 1.5% target
            
            return QuickSignal(
                symbol=symbol,
                strategy=QuickStrategy.MOMENTUM_SCALP,
                side="LONG",
                entry_price=entry,
                stop_loss=stop_loss,
                take_profit=take_profit,
                confidence=min(0.9, volume_ratio / 3),
                reason=f"Strong momentum +{price_change_5m:.2f}% with {volume_ratio:.1f}x volume",
                leverage=5
            )
        
        # Strong downward momentum with volume
        elif price_change_5m < -0.8 and price_change_1m < -0.2 and volume_ratio > 2:
            entry = latest['close']
            stop_loss = entry * 1.005  # 0.5% stop
            take_profit = entry * 0.985  # 1.5% target
            
            return QuickSignal(
                symbol=symbol,
                strategy=QuickStrategy.MOMENTUM_SCALP,
                side="SHORT",
                entry_price=entry,
                stop_loss=stop_loss,
                take_profit=take_profit,
                confidence=min(0.9, volume_ratio / 3),
                reason=f"Strong dump {price_change_5m:.2f}% with {volume_ratio:.1f}x volume",
                leverage=5
            )
            
        return None
    
    def scan_breakout(self, symbol: str, df: pd.DataFrame) -> Optional[QuickSignal]:
        """
        Breakout trading - catch explosive moves
        
        Entry: Price breaks key level with volume
        Target: 2-3% profit
        Stop: Below breakout level
        """
        if len(df) < 50:
            return None
            
        latest = df.iloc[-1]
        
        # Find recent high/low (resistance/support)
        lookback = 20
        recent_high = df['high'].rolling(lookback).max().iloc[-2]
        recent_low = df['low'].rolling(lookback).min().iloc[-2]
        
        # Volume confirmation
        avg_volume = df['volume'].rolling(20).mean().iloc[-1]
        volume_ratio = latest['volume'] / avg_volume if avg_volume > 0 else 0
        
        # Bullish breakout
        if latest['close'] > recent_high and volume_ratio > 1.5:
            entry = latest['close']
            stop_loss = recent_high * 0.995  # Just below breakout
            take_profit = entry * 1.025  # 2.5% target
            
            return QuickSignal(
                symbol=symbol,
                strategy=QuickStrategy.BREAKOUT,
                side="LONG",
                entry_price=entry,
                stop_loss=stop_loss,
                take_profit=take_profit,
                confidence=min(0.85, volume_ratio / 2),
                reason=f"Bullish breakout above {recent_high:.2f} with {volume_ratio:.1f}x volume",
                leverage=4
            )
        
        # Bearish breakdown
        elif latest['close'] < recent_low and volume_ratio > 1.5:
            entry = latest['close']
            stop_loss = recent_low * 1.005  # Just above breakdown
            take_profit = entry * 0.975  # 2.5% target
            
            return QuickSignal(
                symbol=symbol,
                strategy=QuickStrategy.BREAKOUT,
                side="SHORT",
                entry_price=entry,
                stop_loss=stop_loss,
                take_profit=take_profit,
                confidence=min(0.85, volume_ratio / 2),
                reason=f"Bearish breakdown below {recent_low:.2f} with {volume_ratio:.1f}x volume",
                leverage=4
            )
            
        return None
    
    def scan_funding_fade(self, symbol: str, funding_rate: float, df: pd.DataFrame) -> Optional[QuickSignal]:
        """
        Funding rate fade - bet against overcrowded positions
        
        Very high positive funding = too many longs, go short
        Very negative funding = too many shorts, go long
        
        This is a proven strategy that most retail traders don't know about!
        """
        if funding_rate is None:
            return None
            
        latest = df.iloc[-1]
        entry = latest['close']
        
        # Extreme positive funding (>0.1% per 8h = 0.3% daily)
        # Too many longs paying shorts - fade them
        if funding_rate >= 0.001:  # 0.1%
            stop_loss = entry * 1.01  # 1% stop
            take_profit = entry * 0.98  # 2% target
            
            confidence = min(0.9, funding_rate * 500)  # Higher funding = higher confidence
            
            return QuickSignal(
                symbol=symbol,
                strategy=QuickStrategy.FUNDING_FADE,
                side="SHORT",
                entry_price=entry,
                stop_loss=stop_loss,
                take_profit=take_profit,
                confidence=confidence,
                reason=f"Extreme positive funding {funding_rate*100:.3f}% - fading longs",
                leverage=3  # Lower leverage for this strategy
            )
        
        # Extreme negative funding (<-0.1%)
        # Too many shorts paying longs - fade them
        elif funding_rate <= -0.001:  # -0.1%
            stop_loss = entry * 0.99  # 1% stop
            take_profit = entry * 1.02  # 2% target
            
            confidence = min(0.9, abs(funding_rate) * 500)
            
            return QuickSignal(
                symbol=symbol,
                strategy=QuickStrategy.FUNDING_FADE,
                side="LONG",
                entry_price=entry,
                stop_loss=stop_loss,
                take_profit=take_profit,
                confidence=confidence,
                reason=f"Extreme negative funding {funding_rate*100:.3f}% - fading shorts",
                leverage=3
            )
            
        return None
    
    def scan_volatility_squeeze(self, symbol: str, df: pd.DataFrame) -> Optional[QuickSignal]:
        """
        Volatility squeeze - catch explosive moves after consolidation
        
        When Bollinger Bands squeeze tight, a big move is coming.
        Enter on the breakout direction.
        """
        if len(df) < 30:
            return None
        
        latest = df.iloc[-1]
        
        # Check if BB width data exists
        if 'bb_width' not in df.columns:
            return None
            
        # Current BB width vs average
        current_bb_width = latest.get('bb_width', 0)
        avg_bb_width = df['bb_width'].rolling(20).mean().iloc[-1]
        
        if current_bb_width == 0 or avg_bb_width == 0:
            return None
        
        # Squeeze detected (BB width < 70% of average)
        squeeze_ratio = current_bb_width / avg_bb_width
        
        if squeeze_ratio < 0.7:
            # Squeeze is on - wait for breakout direction
            bb_position = latest.get('bb_position', 0.5)
            
            entry = latest['close']
            
            # Breaking upper band
            if bb_position > 0.8:
                stop_loss = entry * 0.99
                take_profit = entry * 1.03  # 3% target after squeeze
                
                return QuickSignal(
                    symbol=symbol,
                    strategy=QuickStrategy.VOLATILITY_SQUEEZE,
                    side="LONG",
                    entry_price=entry,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                    confidence=0.75,
                    reason=f"BB squeeze breakout UP (squeeze ratio: {squeeze_ratio:.2f})",
                    leverage=4
                )
            
            # Breaking lower band
            elif bb_position < 0.2:
                stop_loss = entry * 1.01
                take_profit = entry * 0.97  # 3% target
                
                return QuickSignal(
                    symbol=symbol,
                    strategy=QuickStrategy.VOLATILITY_SQUEEZE,
                    side="SHORT",
                    entry_price=entry,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                    confidence=0.75,
                    reason=f"BB squeeze breakout DOWN (squeeze ratio: {squeeze_ratio:.2f})",
                    leverage=4
                )
                
        return None
    
    def scan_all_strategies(
        self, 
        symbol: str, 
        df: pd.DataFrame, 
        funding_rate: float = None
    ) -> List[QuickSignal]:
        """Scan all quick gain strategies and return valid signals"""
        signals = []
        
        # Momentum scalp (fastest)
        signal = self.scan_momentum_scalp(symbol, df)
        if signal and signal.confidence > 0.6:
            signals.append(signal)
        
        # Breakout
        signal = self.scan_breakout(symbol, df)
        if signal and signal.confidence > 0.6:
            signals.append(signal)
        
        # Funding fade (if funding data available)
        if funding_rate is not None:
            signal = self.scan_funding_fade(symbol, funding_rate, df)
            if signal and signal.confidence > 0.6:
                signals.append(signal)
        
        # Volatility squeeze
        signal = self.scan_volatility_squeeze(symbol, df)
        if signal and signal.confidence > 0.6:
            signals.append(signal)
        
        # Sort by confidence
        signals.sort(key=lambda x: x.confidence, reverse=True)
        
        return signals


# High volatility pairs good for scalping
SCALP_PAIRS = [
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "DOGEUSDT",
    "PEPEUSDT",
    "SHIBUSDT",
    "WIFUSDT",
    "BONKUSDT",
    "FLOKIUSDT",
    "ORDIUSDT",
]

# New/trending pairs (update frequently)
TRENDING_PAIRS = [
    "1000PEPEUSDT",
    "1000SHIBUSDT", 
    "WIFUSDT",
    "JUPUSDT",
    "STRKUSDT",
    "MANTAUSDT",
    "ALTUSDT",
    "PIXELUSDT",
]
