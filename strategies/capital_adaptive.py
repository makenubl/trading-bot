"""
Capital-Adaptive Trading Strategies
Different strategies based on account size with optimized profit targets.
"""
import numpy as np
import pandas as pd
from typing import Dict, Optional
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

class SignalType(Enum):
    LONG = "long"
    SHORT = "short"
    EXIT = "exit"
    NONE = "none"

@dataclass
class Signal:
    type: SignalType
    symbol: str
    strategy: str
    confidence: float
    entry_price: float = 0
    stop_loss: float = 0
    take_profit: float = 0
    leverage: int = 1
    position_size_pct: float = 0.1
    metadata: Dict = None
    
    def __post_init__(self):
        self.metadata = self.metadata or {}


class CapitalAdaptiveStrategy:
    """
    Adapts trading parameters based on account size.
    
    Tiers:
    - Micro ($5-$100): Aggressive, high leverage, big position sizes
    - Small ($100-$1K): Moderate aggressive, medium leverage
    - Medium ($1K-$10K): Balanced risk/reward
    - Large ($10K-$100K): Conservative-moderate
    - Institutional ($100K+): Ultra-conservative, capital preservation
    """
    
    name = "capital_adaptive"
    min_data_points = 100
    
    # Capital tier configurations
    TIERS = {
        'micro': {
            'min': 0, 'max': 100,
            'leverage': 10,
            'position_size_pct': 0.30,  # 30% per trade
            'max_positions': 2,
            'stop_loss_pct': 0.05,      # 5% stop
            'take_profit_pct': 0.10,    # 10% TP (2:1 R:R)
            'rsi_oversold': 25,
            'rsi_overbought': 75,
            'min_confidence': 0.5,
            'description': 'Aggressive - Go big or go home'
        },
        'small': {
            'min': 100, 'max': 1000,
            'leverage': 5,
            'position_size_pct': 0.20,  # 20% per trade
            'max_positions': 3,
            'stop_loss_pct': 0.04,      # 4% stop
            'take_profit_pct': 0.08,    # 8% TP
            'rsi_oversold': 28,
            'rsi_overbought': 72,
            'min_confidence': 0.55,
            'description': 'Moderate aggressive - Growth focused'
        },
        'medium': {
            'min': 1000, 'max': 10000,
            'leverage': 3,
            'position_size_pct': 0.10,  # 10% per trade
            'max_positions': 5,
            'stop_loss_pct': 0.03,      # 3% stop
            'take_profit_pct': 0.06,    # 6% TP
            'rsi_oversold': 30,
            'rsi_overbought': 70,
            'min_confidence': 0.6,
            'description': 'Balanced - Steady growth'
        },
        'large': {
            'min': 10000, 'max': 100000,
            'leverage': 2,
            'position_size_pct': 0.05,  # 5% per trade
            'max_positions': 5,
            'stop_loss_pct': 0.02,      # 2% stop
            'take_profit_pct': 0.04,    # 4% TP
            'rsi_oversold': 32,
            'rsi_overbought': 68,
            'min_confidence': 0.65,
            'description': 'Conservative - Protect gains'
        },
        'institutional': {
            'min': 100000, 'max': float('inf'),
            'leverage': 1,
            'position_size_pct': 0.02,  # 2% per trade
            'max_positions': 5,
            'stop_loss_pct': 0.015,     # 1.5% stop
            'take_profit_pct': 0.03,    # 3% TP
            'rsi_oversold': 35,
            'rsi_overbought': 65,
            'min_confidence': 0.7,
            'description': 'Ultra-conservative - Capital preservation'
        }
    }
    
    def __init__(self, capital: float = 1000):
        self.capital = capital
        self.tier = self._get_tier(capital)
        self.config = self.TIERS[self.tier]
        self.enabled = True
        
    def _get_tier(self, capital: float) -> str:
        for tier_name, tier_config in self.TIERS.items():
            if tier_config['min'] <= capital < tier_config['max']:
                return tier_name
        return 'institutional'
    
    def update_capital(self, new_capital: float):
        """Update capital and recalculate tier."""
        self.capital = new_capital
        self.tier = self._get_tier(new_capital)
        self.config = self.TIERS[self.tier]
    
    def get_tier_info(self) -> Dict:
        """Get current tier information."""
        return {
            'capital': self.capital,
            'tier': self.tier,
            'leverage': self.config['leverage'],
            'position_size': f"{self.config['position_size_pct']*100:.0f}%",
            'stop_loss': f"{self.config['stop_loss_pct']*100:.1f}%",
            'take_profit': f"{self.config['take_profit_pct']*100:.1f}%",
            'description': self.config['description']
        }
    
    def generate_signal(self, df: pd.DataFrame, symbol: str) -> Signal:
        """Generate signal based on capital tier."""
        if df is None or len(df) < self.min_data_points:
            return Signal(SignalType.NONE, symbol, self.name, 0)
        
        close = df['close'].astype(float)
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        volume = df['volume'].astype(float)
        
        current_price = close.iloc[-1]
        
        # Calculate indicators
        rsi = self._calculate_rsi(close, 14)
        macd, macd_signal, macd_hist = self._calculate_macd(close)
        ema_20 = close.ewm(span=20, adjust=False).mean()
        ema_50 = close.ewm(span=50, adjust=False).mean()
        atr = self._calculate_atr(high, low, close, 14)
        
        current_rsi = rsi.iloc[-1]
        current_macd_hist = macd_hist.iloc[-1]
        prev_macd_hist = macd_hist.iloc[-2]
        current_ema_20 = ema_20.iloc[-1]
        current_ema_50 = ema_50.iloc[-1]
        current_atr = atr.iloc[-1]
        
        # Volume confirmation
        volume_sma = volume.rolling(window=20).mean()
        volume_confirmed = volume.iloc[-1] > volume_sma.iloc[-1] * 0.8
        
        # Trend
        uptrend = current_ema_20 > current_ema_50
        downtrend = current_ema_20 < current_ema_50
        
        # MACD momentum
        macd_bullish = current_macd_hist > prev_macd_hist
        macd_bearish = current_macd_hist < prev_macd_hist
        
        signal_type = SignalType.NONE
        confidence = 0
        
        # LONG conditions
        if (current_rsi < self.config['rsi_oversold'] and 
            macd_bullish and 
            (uptrend or current_price > current_ema_50)):
            signal_type = SignalType.LONG
            confidence = 0.5 + (self.config['rsi_oversold'] - current_rsi) / 50
            if volume_confirmed:
                confidence += 0.1
            if uptrend:
                confidence += 0.1
        
        # SHORT conditions
        elif (current_rsi > self.config['rsi_overbought'] and 
              macd_bearish and 
              (downtrend or current_price < current_ema_50)):
            signal_type = SignalType.SHORT
            confidence = 0.5 + (current_rsi - self.config['rsi_overbought']) / 50
            if volume_confirmed:
                confidence += 0.1
            if downtrend:
                confidence += 0.1
        
        # Additional entry for aggressive tiers (micro/small) - trend following
        if signal_type == SignalType.NONE and self.tier in ['micro', 'small']:
            # Strong trend entry
            if uptrend and current_price > current_ema_20 and macd_bullish and 35 < current_rsi < 65:
                signal_type = SignalType.LONG
                confidence = 0.55
            elif downtrend and current_price < current_ema_20 and macd_bearish and 35 < current_rsi < 65:
                signal_type = SignalType.SHORT
                confidence = 0.55
        
        confidence = min(confidence, 0.95)
        
        if signal_type == SignalType.NONE or confidence < self.config['min_confidence']:
            return Signal(SignalType.NONE, symbol, self.name, 0)
        
        # Calculate SL/TP based on tier
        if signal_type == SignalType.LONG:
            stop_loss = current_price * (1 - self.config['stop_loss_pct'])
            take_profit = current_price * (1 + self.config['take_profit_pct'])
        else:
            stop_loss = current_price * (1 + self.config['stop_loss_pct'])
            take_profit = current_price * (1 - self.config['take_profit_pct'])
        
        return Signal(
            type=signal_type,
            symbol=symbol,
            strategy=f"{self.name}_{self.tier}",
            confidence=confidence,
            entry_price=current_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            leverage=self.config['leverage'],
            position_size_pct=self.config['position_size_pct'],
            metadata={
                'tier': self.tier,
                'rsi': current_rsi,
                'macd_hist': current_macd_hist,
                'atr': current_atr
            }
        )
    
    def _calculate_rsi(self, prices: pd.Series, period: int) -> pd.Series:
        delta = prices.diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
        rs = gain / loss
        return 100 - (100 / (1 + rs))
    
    def _calculate_macd(self, prices: pd.Series):
        ema_12 = prices.ewm(span=12, adjust=False).mean()
        ema_26 = prices.ewm(span=26, adjust=False).mean()
        macd = ema_12 - ema_26
        signal = macd.ewm(span=9, adjust=False).mean()
        hist = macd - signal
        return macd, signal, hist
    
    def _calculate_atr(self, high: pd.Series, low: pd.Series, close: pd.Series, period: int) -> pd.Series:
        tr1 = high - low
        tr2 = abs(high - close.shift())
        tr3 = abs(low - close.shift())
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        return tr.rolling(window=period).mean()


class ScalpingStrategy:
    """
    High-frequency scalping for micro accounts.
    Quick in-and-out trades with tight stops.
    Target: 1-3% per trade, multiple trades per day.
    """
    
    name = "scalping"
    min_data_points = 50
    
    def __init__(self, capital: float = 10):
        self.capital = capital
        self.leverage = 10 if capital < 100 else 5
        self.position_size_pct = 0.5  # 50% per trade for micro
        self.enabled = True
    
    def generate_signal(self, df: pd.DataFrame, symbol: str) -> Signal:
        if df is None or len(df) < self.min_data_points:
            return Signal(SignalType.NONE, symbol, self.name, 0)
        
        close = df['close'].astype(float)
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        
        current_price = close.iloc[-1]
        
        # Fast indicators for scalping
        ema_5 = close.ewm(span=5, adjust=False).mean()
        ema_10 = close.ewm(span=10, adjust=False).mean()
        rsi = self._quick_rsi(close, 7)
        
        current_rsi = rsi.iloc[-1]
        ema_cross_up = ema_5.iloc[-1] > ema_10.iloc[-1] and ema_5.iloc[-2] <= ema_10.iloc[-2]
        ema_cross_down = ema_5.iloc[-1] < ema_10.iloc[-1] and ema_5.iloc[-2] >= ema_10.iloc[-2]
        
        # Recent price action
        recent_high = high.iloc[-5:].max()
        recent_low = low.iloc[-5:].min()
        range_pct = (recent_high - recent_low) / current_price * 100
        
        signal_type = SignalType.NONE
        confidence = 0
        
        # Scalp LONG
        if ema_cross_up and current_rsi < 50 and range_pct > 0.5:
            signal_type = SignalType.LONG
            confidence = 0.6
        
        # Scalp SHORT
        elif ema_cross_down and current_rsi > 50 and range_pct > 0.5:
            signal_type = SignalType.SHORT
            confidence = 0.6
        
        # Bounce trades
        elif current_rsi < 20:
            signal_type = SignalType.LONG
            confidence = 0.65
        elif current_rsi > 80:
            signal_type = SignalType.SHORT
            confidence = 0.65
        
        if signal_type == SignalType.NONE:
            return Signal(SignalType.NONE, symbol, self.name, 0)
        
        # Tight scalp targets
        if signal_type == SignalType.LONG:
            stop_loss = current_price * 0.985     # 1.5% stop
            take_profit = current_price * 1.025   # 2.5% target
        else:
            stop_loss = current_price * 1.015
            take_profit = current_price * 0.975
        
        return Signal(
            type=signal_type,
            symbol=symbol,
            strategy=self.name,
            confidence=confidence,
            entry_price=current_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            leverage=self.leverage,
            position_size_pct=self.position_size_pct
        )
    
    def _quick_rsi(self, prices: pd.Series, period: int) -> pd.Series:
        delta = prices.diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
        rs = gain / loss
        return 100 - (100 / (1 + rs))


class MomentumSwingStrategy:
    """
    Swing trading for medium accounts ($1K-$10K).
    Hold for hours to days, catch bigger moves.
    """
    
    name = "momentum_swing"
    min_data_points = 200
    
    def __init__(self, capital: float = 1000):
        self.capital = capital
        self.leverage = 3
        self.position_size_pct = 0.15
        self.enabled = True
    
    def generate_signal(self, df: pd.DataFrame, symbol: str) -> Signal:
        if df is None or len(df) < self.min_data_points:
            return Signal(SignalType.NONE, symbol, self.name, 0)
        
        close = df['close'].astype(float)
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        volume = df['volume'].astype(float)
        
        current_price = close.iloc[-1]
        
        # Multi-timeframe analysis
        ema_20 = close.ewm(span=20, adjust=False).mean()
        ema_50 = close.ewm(span=50, adjust=False).mean()
        ema_100 = close.ewm(span=100, adjust=False).mean()
        
        rsi = self._calculate_rsi(close, 14)
        macd, macd_signal, macd_hist = self._calculate_macd(close)
        
        # Breakout detection
        high_20 = high.rolling(window=20).max()
        low_20 = low.rolling(window=20).min()
        
        current_rsi = rsi.iloc[-1]
        
        # Strong trend alignment
        strong_uptrend = (current_price > ema_20.iloc[-1] > ema_50.iloc[-1] > ema_100.iloc[-1])
        strong_downtrend = (current_price < ema_20.iloc[-1] < ema_50.iloc[-1] < ema_100.iloc[-1])
        
        # Volume surge
        volume_sma = volume.rolling(window=20).mean()
        volume_surge = volume.iloc[-1] > volume_sma.iloc[-1] * 1.5
        
        signal_type = SignalType.NONE
        confidence = 0
        
        # Breakout LONG
        if (current_price > high_20.iloc[-2] and strong_uptrend and 
            40 < current_rsi < 70 and volume_surge):
            signal_type = SignalType.LONG
            confidence = 0.75
        
        # Breakout SHORT
        elif (current_price < low_20.iloc[-2] and strong_downtrend and 
              30 < current_rsi < 60 and volume_surge):
            signal_type = SignalType.SHORT
            confidence = 0.75
        
        # Trend continuation
        elif strong_uptrend and 45 < current_rsi < 65 and macd_hist.iloc[-1] > macd_hist.iloc[-2]:
            signal_type = SignalType.LONG
            confidence = 0.65
        elif strong_downtrend and 35 < current_rsi < 55 and macd_hist.iloc[-1] < macd_hist.iloc[-2]:
            signal_type = SignalType.SHORT
            confidence = 0.65
        
        if signal_type == SignalType.NONE:
            return Signal(SignalType.NONE, symbol, self.name, 0)
        
        # ATR-based stops for swing
        atr = self._calculate_atr(high, low, close, 14).iloc[-1]
        
        if signal_type == SignalType.LONG:
            stop_loss = current_price - (atr * 2)
            take_profit = current_price + (atr * 4)  # 2:1 R:R
        else:
            stop_loss = current_price + (atr * 2)
            take_profit = current_price - (atr * 4)
        
        return Signal(
            type=signal_type,
            symbol=symbol,
            strategy=self.name,
            confidence=confidence,
            entry_price=current_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            leverage=self.leverage,
            position_size_pct=self.position_size_pct
        )
    
    def _calculate_rsi(self, prices: pd.Series, period: int) -> pd.Series:
        delta = prices.diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
        rs = gain / loss
        return 100 - (100 / (1 + rs))
    
    def _calculate_macd(self, prices: pd.Series):
        ema_12 = prices.ewm(span=12, adjust=False).mean()
        ema_26 = prices.ewm(span=26, adjust=False).mean()
        macd = ema_12 - ema_26
        signal = macd.ewm(span=9, adjust=False).mean()
        return macd, signal, macd - signal
    
    def _calculate_atr(self, high: pd.Series, low: pd.Series, close: pd.Series, period: int) -> pd.Series:
        tr1 = high - low
        tr2 = abs(high - close.shift())
        tr3 = abs(low - close.shift())
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        return tr.rolling(window=period).mean()


def get_strategy_for_capital(capital: float):
    """Get the appropriate strategy based on account size."""
    if capital < 100:
        return ScalpingStrategy(capital), "Scalping (Aggressive)"
    elif capital < 1000:
        return CapitalAdaptiveStrategy(capital), "Adaptive (Growth)"
    elif capital < 10000:
        return MomentumSwingStrategy(capital), "Swing (Balanced)"
    else:
        return CapitalAdaptiveStrategy(capital), "Adaptive (Conservative)"


# Quick test
if __name__ == '__main__':
    print("Capital-Adaptive Strategy Tiers:")
    print("=" * 50)
    for capital in [10, 100, 1000, 10000, 100000, 1000000]:
        strategy = CapitalAdaptiveStrategy(capital)
        info = strategy.get_tier_info()
        print(f"\n${capital:>10,}:")
        print(f"  Tier: {info['tier']}")
        print(f"  Leverage: {info['leverage']}x")
        print(f"  Position: {info['position_size']}")
        print(f"  Stop Loss: {info['stop_loss']}")
        print(f"  Take Profit: {info['take_profit']}")
        print(f"  Style: {info['description']}")
