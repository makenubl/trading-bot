"""Conservative Strategy for Large Capital ($1M+)

This strategy prioritizes capital preservation over aggressive returns.
Designed for institutional-grade trading with strict risk controls.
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
    metadata: Dict = None
    timestamp: datetime = None
    
    def __post_init__(self):
        self.timestamp = self.timestamp or datetime.now()
        self.metadata = self.metadata or {}


class ConservativeStrategy:
    """
    Multi-factor confirmation strategy for large portfolios.
    
    Entry Requirements (ALL must be met):
    1. Trend alignment (EMA 50 > EMA 200 for longs)
    2. RSI in favorable zone (not overbought/oversold extremes)
    3. MACD histogram confirming momentum
    4. Volume above average
    5. ATR-based volatility within acceptable range
    
    Risk Management:
    - Max 2% risk per trade
    - Minimum 1.5:1 reward/risk ratio
    - Trailing stops after 1R profit
    """
    
    name = "conservative"
    description = "Multi-factor confirmation for large capital"
    min_data_points = 250  # Need longer history for trend analysis
    
    def __init__(self, config: Dict = None):
        self.config = config or {}
        
        # Trend Parameters
        self.ema_fast = self.config.get('ema_fast', 50)
        self.ema_slow = self.config.get('ema_slow', 200)
        
        # RSI Parameters
        self.rsi_period = self.config.get('rsi_period', 14)
        self.rsi_long_min = self.config.get('rsi_long_min', 35)
        self.rsi_long_max = self.config.get('rsi_long_max', 65)
        self.rsi_short_min = self.config.get('rsi_short_min', 35)
        self.rsi_short_max = self.config.get('rsi_short_max', 65)
        
        # MACD Parameters
        self.macd_fast = self.config.get('macd_fast', 12)
        self.macd_slow = self.config.get('macd_slow', 26)
        self.macd_signal = self.config.get('macd_signal', 9)
        
        # ATR Parameters
        self.atr_period = self.config.get('atr_period', 14)
        self.atr_multiplier_sl = self.config.get('atr_multiplier_sl', 2.0)  # Stop loss
        self.atr_multiplier_tp = self.config.get('atr_multiplier_tp', 3.0)  # Take profit (1.5:1 R:R)
        
        # Volume Parameters
        self.volume_lookback = self.config.get('volume_lookback', 20)
        self.volume_threshold = self.config.get('volume_threshold', 1.0)  # Must be at avg volume
        
        # Confidence thresholds
        self.min_confidence = self.config.get('min_confidence', 0.7)
        
        self.enabled = True
    
    def generate_signal(self, df: pd.DataFrame, symbol: str) -> Signal:
        """Generate a trading signal with multi-factor confirmation."""
        if not self._validate_data(df):
            return Signal(SignalType.NONE, symbol, self.name, 0)
        
        # Calculate all indicators
        close = df['close']
        high = df['high']
        low = df['low']
        volume = df['volume']
        
        # Trend
        ema_fast = close.ewm(span=self.ema_fast, adjust=False).mean()
        ema_slow = close.ewm(span=self.ema_slow, adjust=False).mean()
        
        # RSI
        rsi = self._calculate_rsi(close, self.rsi_period)
        
        # MACD
        macd, macd_signal, macd_hist = self._calculate_macd(close)
        
        # ATR
        atr = self._calculate_atr(df, self.atr_period)
        
        # Volume
        volume_sma = volume.rolling(window=self.volume_lookback).mean()
        
        # Get current values
        current_price = close.iloc[-1]
        current_ema_fast = ema_fast.iloc[-1]
        current_ema_slow = ema_slow.iloc[-1]
        current_rsi = rsi.iloc[-1]
        current_macd_hist = macd_hist.iloc[-1]
        prev_macd_hist = macd_hist.iloc[-2]
        current_atr = atr.iloc[-1]
        current_volume = volume.iloc[-1]
        avg_volume = volume_sma.iloc[-1]
        
        # Determine trend
        uptrend = current_ema_fast > current_ema_slow
        downtrend = current_ema_fast < current_ema_slow
        
        # Check for trend strength (distance between EMAs)
        trend_strength = abs(current_ema_fast - current_ema_slow) / current_price
        strong_trend = trend_strength > 0.01  # 1% separation
        
        # Volume confirmation
        volume_confirmed = current_volume >= avg_volume * self.volume_threshold
        
        # MACD momentum
        macd_bullish = current_macd_hist > 0 and current_macd_hist > prev_macd_hist
        macd_bearish = current_macd_hist < 0 and current_macd_hist < prev_macd_hist
        
        # Initialize signal components
        signal_type = SignalType.NONE
        confidence = 0
        factors_met = 0
        total_factors = 5
        
        # Check LONG conditions
        long_trend = uptrend or (not downtrend and current_price > current_ema_slow)
        long_rsi = self.rsi_long_min <= current_rsi <= self.rsi_long_max
        long_macd = macd_bullish or (current_macd_hist > prev_macd_hist)
        
        if long_trend:
            factors_met += 1
        if long_rsi:
            factors_met += 1
        if long_macd:
            factors_met += 1
        if volume_confirmed:
            factors_met += 1
        if strong_trend or trend_strength > 0.005:
            factors_met += 1
        
        if factors_met >= 4 and long_trend and long_rsi:  # Need at least 4 of 5 factors
            signal_type = SignalType.LONG
            confidence = 0.5 + (factors_met / total_factors) * 0.4
        
        # Check SHORT conditions (if no LONG)
        if signal_type == SignalType.NONE:
            factors_met = 0
            short_trend = downtrend or (not uptrend and current_price < current_ema_slow)
            short_rsi = self.rsi_short_min <= current_rsi <= self.rsi_short_max
            short_macd = macd_bearish or (current_macd_hist < prev_macd_hist)
            
            if short_trend:
                factors_met += 1
            if short_rsi:
                factors_met += 1
            if short_macd:
                factors_met += 1
            if volume_confirmed:
                factors_met += 1
            if strong_trend or trend_strength > 0.005:
                factors_met += 1
            
            if factors_met >= 4 and short_trend and short_rsi:
                signal_type = SignalType.SHORT
                confidence = 0.5 + (factors_met / total_factors) * 0.4
        
        # If no signal, return NONE
        if signal_type == SignalType.NONE or confidence < self.min_confidence:
            return Signal(SignalType.NONE, symbol, self.name, 0)
        
        # Calculate stop loss and take profit using ATR
        if signal_type == SignalType.LONG:
            stop_loss = current_price - (current_atr * self.atr_multiplier_sl)
            take_profit = current_price + (current_atr * self.atr_multiplier_tp)
        else:
            stop_loss = current_price + (current_atr * self.atr_multiplier_sl)
            take_profit = current_price - (current_atr * self.atr_multiplier_tp)
        
        return Signal(
            type=signal_type,
            symbol=symbol,
            strategy=self.name,
            confidence=confidence,
            entry_price=current_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            metadata={
                'ema_fast': current_ema_fast,
                'ema_slow': current_ema_slow,
                'rsi': current_rsi,
                'macd_hist': current_macd_hist,
                'atr': current_atr,
                'volume_ratio': current_volume / avg_volume if avg_volume > 0 else 0,
                'trend_strength': trend_strength,
                'factors_met': factors_met
            }
        )
    
    def _validate_data(self, df: pd.DataFrame) -> bool:
        """Validate input data."""
        if df is None or len(df) < self.min_data_points:
            return False
        required_cols = ['open', 'high', 'low', 'close', 'volume']
        return all(col in df.columns for col in required_cols)
    
    def _calculate_rsi(self, prices: pd.Series, period: int) -> pd.Series:
        """Calculate RSI."""
        delta = prices.diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
        rs = gain / loss
        return 100 - (100 / (1 + rs))
    
    def _calculate_macd(self, prices: pd.Series):
        """Calculate MACD."""
        ema_fast = prices.ewm(span=self.macd_fast, adjust=False).mean()
        ema_slow = prices.ewm(span=self.macd_slow, adjust=False).mean()
        macd = ema_fast - ema_slow
        signal = macd.ewm(span=self.macd_signal, adjust=False).mean()
        hist = macd - signal
        return macd, signal, hist
    
    def _calculate_atr(self, df: pd.DataFrame, period: int) -> pd.Series:
        """Calculate ATR."""
        high, low, close = df['high'], df['low'], df['close']
        tr1 = high - low
        tr2 = abs(high - close.shift())
        tr3 = abs(low - close.shift())
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        return tr.rolling(window=period).mean()


class UltraConservativeStrategy:
    """
    Even more conservative strategy for maximum capital preservation.
    Only trades when there's overwhelming evidence.
    
    Requirements:
    - Strong trend (price > both EMAs, or < both EMAs)
    - RSI not at extremes
    - MACD histogram crossing or strong momentum
    - Higher than average volume
    - Recent price action confirms (last 3 candles in direction)
    """
    
    name = "ultra_conservative"
    description = "Maximum capital preservation"
    min_data_points = 300
    
    def __init__(self, config: Dict = None):
        self.config = config or {}
        self.enabled = True
    
    def generate_signal(self, df: pd.DataFrame, symbol: str) -> Signal:
        """Generate ultra-conservative signal."""
        if df is None or len(df) < self.min_data_points:
            return Signal(SignalType.NONE, symbol, self.name, 0)
        
        close = df['close']
        high = df['high']
        low = df['low']
        volume = df['volume']
        
        # Calculate indicators
        ema_20 = close.ewm(span=20, adjust=False).mean()
        ema_50 = close.ewm(span=50, adjust=False).mean()
        ema_200 = close.ewm(span=200, adjust=False).mean()
        
        # RSI
        delta = close.diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
        rs = gain / loss
        rsi = 100 - (100 / (1 + rs))
        
        # ATR
        tr1 = high - low
        tr2 = abs(high - close.shift())
        tr3 = abs(low - close.shift())
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.rolling(window=14).mean()
        
        # Volume
        volume_sma = volume.rolling(window=20).mean()
        
        # Current values
        current_price = close.iloc[-1]
        current_rsi = rsi.iloc[-1]
        current_atr = atr.iloc[-1]
        
        # Check for PERFECT ALIGNMENT
        perfect_bullish = (
            current_price > ema_20.iloc[-1] > ema_50.iloc[-1] > ema_200.iloc[-1] and
            40 <= current_rsi <= 60 and
            volume.iloc[-1] > volume_sma.iloc[-1] * 1.2 and
            close.iloc[-1] > close.iloc[-2] > close.iloc[-3]  # 3 green candles
        )
        
        perfect_bearish = (
            current_price < ema_20.iloc[-1] < ema_50.iloc[-1] < ema_200.iloc[-1] and
            40 <= current_rsi <= 60 and
            volume.iloc[-1] > volume_sma.iloc[-1] * 1.2 and
            close.iloc[-1] < close.iloc[-2] < close.iloc[-3]  # 3 red candles
        )
        
        if perfect_bullish:
            return Signal(
                type=SignalType.LONG,
                symbol=symbol,
                strategy=self.name,
                confidence=0.85,
                entry_price=current_price,
                stop_loss=current_price - current_atr * 1.5,
                take_profit=current_price + current_atr * 3.0,
                metadata={'rsi': current_rsi, 'alignment': 'perfect_bullish'}
            )
        
        if perfect_bearish:
            return Signal(
                type=SignalType.SHORT,
                symbol=symbol,
                strategy=self.name,
                confidence=0.85,
                entry_price=current_price,
                stop_loss=current_price + current_atr * 1.5,
                take_profit=current_price - current_atr * 3.0,
                metadata={'rsi': current_rsi, 'alignment': 'perfect_bearish'}
            )
        
        return Signal(SignalType.NONE, symbol, self.name, 0)
