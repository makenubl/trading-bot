"""Advanced Trading Strategies"""
import numpy as np
import pandas as pd
from abc import ABC, abstractmethod
from typing import Dict, List, Optional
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

class BaseStrategy(ABC):
    name: str = "base"
    description: str = ""
    min_data_points: int = 100
    def __init__(self, config: Dict = None):
        self.config = config or {}
        self.enabled = True
    @abstractmethod
    def generate_signal(self, df: pd.DataFrame, symbol: str) -> Signal:
        pass
    def validate_data(self, df: pd.DataFrame) -> bool:
        if df is None or len(df) < self.min_data_points:
            return False
        return all(col in df.columns for col in ['open', 'high', 'low', 'close', 'volume'])

class MomentumStrategy(BaseStrategy):
    name = "momentum"
    description = "Trend-following momentum strategy with RSI and MACD confirmation"
    def __init__(self, config: Dict = None):
        super().__init__(config)
        self.rsi_period = self.config.get('rsi_period', 14)
        self.macd_fast = self.config.get('macd_fast', 12)
        self.macd_slow = self.config.get('macd_slow', 26)
        self.macd_signal = self.config.get('macd_signal', 9)
        self.rsi_oversold = self.config.get('rsi_oversold', 30)
        self.rsi_overbought = self.config.get('rsi_overbought', 70)
    
    def generate_signal(self, df: pd.DataFrame, symbol: str) -> Signal:
        if not self.validate_data(df):
            return Signal(SignalType.NONE, symbol, self.name, 0)
        close = df['close']
        rsi = self._calculate_rsi(close, self.rsi_period)
        macd, signal, hist = self._calculate_macd(close)
        current_rsi = rsi.iloc[-1]
        current_hist = hist.iloc[-1]
        prev_hist = hist.iloc[-2]
        current_price = close.iloc[-1]
        confidence = 0
        signal_type = SignalType.NONE
        if current_rsi < self.rsi_oversold and current_hist > prev_hist and current_hist > 0:
            signal_type = SignalType.LONG
            confidence = min(0.9, (self.rsi_oversold - current_rsi) / 20 + 0.5)
        elif current_rsi > self.rsi_overbought and current_hist < prev_hist and current_hist < 0:
            signal_type = SignalType.SHORT
            confidence = min(0.9, (current_rsi - self.rsi_overbought) / 20 + 0.5)
        if signal_type == SignalType.NONE:
            return Signal(SignalType.NONE, symbol, self.name, 0)
        atr = self._calculate_atr(df, 14)
        current_atr = atr.iloc[-1]
        if signal_type == SignalType.LONG:
            stop_loss = current_price - 2 * current_atr
            take_profit = current_price + 3 * current_atr
        else:
            stop_loss = current_price + 2 * current_atr
            take_profit = current_price - 3 * current_atr
        return Signal(type=signal_type, symbol=symbol, strategy=self.name, confidence=confidence, entry_price=current_price, stop_loss=stop_loss, take_profit=take_profit, metadata={'rsi': current_rsi, 'macd_hist': current_hist})
    
    def _calculate_rsi(self, prices: pd.Series, period: int) -> pd.Series:
        delta = prices.diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
        rs = gain / loss
        return 100 - (100 / (1 + rs))
    
    def _calculate_macd(self, prices: pd.Series):
        ema_fast = prices.ewm(span=self.macd_fast, adjust=False).mean()
        ema_slow = prices.ewm(span=self.macd_slow, adjust=False).mean()
        macd = ema_fast - ema_slow
        signal = macd.ewm(span=self.macd_signal, adjust=False).mean()
        hist = macd - signal
        return macd, signal, hist
    
    def _calculate_atr(self, df: pd.DataFrame, period: int) -> pd.Series:
        high, low, close = df['high'], df['low'], df['close']
        tr1 = high - low
        tr2 = abs(high - close.shift())
        tr3 = abs(low - close.shift())
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        return tr.rolling(window=period).mean()

class MeanReversionStrategy(BaseStrategy):
    name = "mean_reversion"
    description = "Statistical mean reversion using Bollinger Bands"
    def __init__(self, config: Dict = None):
        super().__init__(config)
        self.bb_period = self.config.get('bb_period', 20)
        self.bb_std = self.config.get('bb_std', 2.0)
        self.zscore_threshold = self.config.get('zscore_threshold', 2.0)
    
    def generate_signal(self, df: pd.DataFrame, symbol: str) -> Signal:
        if not self.validate_data(df):
            return Signal(SignalType.NONE, symbol, self.name, 0)
        close = df['close']
        current_price = close.iloc[-1]
        sma = close.rolling(window=self.bb_period).mean()
        std = close.rolling(window=self.bb_period).std()
        upper_band = sma + (std * self.bb_std)
        lower_band = sma - (std * self.bb_std)
        mean = close.rolling(window=50).mean()
        std_lookback = close.rolling(window=50).std()
        zscore = (current_price - mean.iloc[-1]) / std_lookback.iloc[-1]
        bb_position = (current_price - lower_band.iloc[-1]) / (upper_band.iloc[-1] - lower_band.iloc[-1])
        signal_type = SignalType.NONE
        confidence = 0
        if bb_position < 0 and zscore < -self.zscore_threshold:
            signal_type = SignalType.LONG
            confidence = min(0.85, abs(zscore) / 4 + 0.3)
        elif bb_position > 1 and zscore > self.zscore_threshold:
            signal_type = SignalType.SHORT
            confidence = min(0.85, abs(zscore) / 4 + 0.3)
        if signal_type == SignalType.NONE:
            return Signal(SignalType.NONE, symbol, self.name, 0)
        atr = std.iloc[-1]
        if signal_type == SignalType.LONG:
            stop_loss = current_price - 2 * atr
            take_profit = sma.iloc[-1]
        else:
            stop_loss = current_price + 2 * atr
            take_profit = sma.iloc[-1]
        return Signal(type=signal_type, symbol=symbol, strategy=self.name, confidence=confidence, entry_price=current_price, stop_loss=stop_loss, take_profit=take_profit, metadata={'zscore': zscore, 'bb_position': bb_position})

class BreakoutStrategy(BaseStrategy):
    name = "breakout"
    description = "Volatility breakout with volume confirmation"
    def __init__(self, config: Dict = None):
        super().__init__(config)
        self.lookback = self.config.get('lookback', 20)
        self.atr_period = self.config.get('atr_period', 14)
        self.volume_factor = self.config.get('volume_factor', 1.5)
    
    def generate_signal(self, df: pd.DataFrame, symbol: str) -> Signal:
        if not self.validate_data(df):
            return Signal(SignalType.NONE, symbol, self.name, 0)
        close, high, low, volume = df['close'], df['high'], df['low'], df['volume']
        current_price = close.iloc[-1]
        current_volume = volume.iloc[-1]
        resistance = high.rolling(window=self.lookback).max().iloc[-2]
        support = low.rolling(window=self.lookback).min().iloc[-2]
        tr1 = high - low
        tr2 = abs(high - close.shift())
        tr3 = abs(low - close.shift())
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.rolling(window=self.atr_period).mean().iloc[-1]
        avg_volume = volume.rolling(window=self.lookback).mean().iloc[-1]
        volume_confirmed = current_volume > avg_volume * self.volume_factor
        signal_type = SignalType.NONE
        confidence = 0
        if current_price > resistance + atr * 1.5 and volume_confirmed:
            signal_type = SignalType.LONG
            breakout_strength = (current_price - resistance) / atr
            confidence = min(0.9, 0.4 + breakout_strength * 0.1)
        elif current_price < support - atr * 1.5 and volume_confirmed:
            signal_type = SignalType.SHORT
            breakout_strength = (support - current_price) / atr
            confidence = min(0.9, 0.4 + breakout_strength * 0.1)
        if signal_type == SignalType.NONE:
            return Signal(SignalType.NONE, symbol, self.name, 0)
        if signal_type == SignalType.LONG:
            stop_loss = resistance
            take_profit = current_price + 2 * (current_price - resistance)
        else:
            stop_loss = support
            take_profit = current_price - 2 * (support - current_price)
        return Signal(type=signal_type, symbol=symbol, strategy=self.name, confidence=confidence, entry_price=current_price, stop_loss=stop_loss, take_profit=take_profit, metadata={'resistance': resistance, 'support': support})

class StrategyManager:
    def __init__(self, strategies: List[BaseStrategy] = None):
        self.strategies = strategies or [MomentumStrategy(), MeanReversionStrategy(), BreakoutStrategy()]
    
    def get_consensus_signal(self, df: pd.DataFrame, symbol: str, min_confidence: float = 0.6) -> Optional[Signal]:
        signals = []
        for strategy in self.strategies:
            if strategy.enabled:
                signal = strategy.generate_signal(df, symbol)
                if signal.type != SignalType.NONE and signal.confidence >= min_confidence:
                    signals.append(signal)
        if not signals:
            return None
        long_signals = [s for s in signals if s.type == SignalType.LONG]
        short_signals = [s for s in signals if s.type == SignalType.SHORT]
        if len(long_signals) >= 2:
            avg_confidence = sum(s.confidence for s in long_signals) / len(long_signals)
            best = max(long_signals, key=lambda s: s.confidence)
            return Signal(type=SignalType.LONG, symbol=symbol, strategy=f"consensus({len(long_signals)})", confidence=avg_confidence, entry_price=best.entry_price, stop_loss=best.stop_loss, take_profit=best.take_profit)
        if len(short_signals) >= 2:
            avg_confidence = sum(s.confidence for s in short_signals) / len(short_signals)
            best = max(short_signals, key=lambda s: s.confidence)
            return Signal(type=SignalType.SHORT, symbol=symbol, strategy=f"consensus({len(short_signals)})", confidence=avg_confidence, entry_price=best.entry_price, stop_loss=best.stop_loss, take_profit=best.take_profit)
        if signals:
            best = max(signals, key=lambda s: s.confidence)
            if best.confidence >= 0.8:
                return best
        return None
