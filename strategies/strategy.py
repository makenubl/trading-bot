"""
Trading Strategy Module - Multi-Factor Momentum Strategy
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Dict, List
import pandas as pd

from config import settings
from indicators import TechnicalIndicators, FundingRateAnalyzer
from utils.logger import get_logger

logger = get_logger(__name__)


class SignalType(Enum):
    """Trading signal types"""
    LONG = 1
    SHORT = -1
    NEUTRAL = 0


@dataclass
class TradingSignal:
    """Represents a trading signal"""
    symbol: str
    signal_type: SignalType
    strength: float  # 0 to 1
    entry_price: float
    stop_loss: float
    take_profit: float
    reasons: List[str]
    indicators: Dict
    timestamp: pd.Timestamp
    
    @property
    def is_valid(self) -> bool:
        """Check if signal meets minimum strength threshold"""
        return self.strength >= settings.MIN_SIGNAL_STRENGTH and self.signal_type != SignalType.NEUTRAL


class BaseStrategy(ABC):
    """Base class for trading strategies"""
    
    @abstractmethod
    def analyze(self, df: pd.DataFrame, symbol: str) -> Optional[TradingSignal]:
        """Analyze market data and generate signal"""
        pass
    
    @abstractmethod
    def get_name(self) -> str:
        """Get strategy name"""
        pass


class MultiFactorStrategy(BaseStrategy):
    """
    Multi-Factor Momentum Strategy
    
    Combines:
    1. Trend following (EMA alignment)
    2. Momentum (RSI, MACD)
    3. Mean reversion (Bollinger Bands)
    4. Volume confirmation
    5. Funding rate (perp-specific)
    """
    
    def __init__(self, exchange=None):
        self.exchange = exchange
        self.funding_analyzer = FundingRateAnalyzer()
        self.indicators = TechnicalIndicators()
    
    def get_name(self) -> str:
        return "Multi-Factor Momentum"
    
    def analyze(
        self,
        df: pd.DataFrame,
        symbol: str,
        funding_rate: Optional[float] = None,
        predicted_funding: Optional[float] = None
    ) -> Optional[TradingSignal]:
        """
        Analyze market data and generate trading signal
        
        Args:
            df: OHLCV DataFrame with indicators
            symbol: Trading pair symbol
            funding_rate: Current funding rate (optional)
            predicted_funding: Predicted next funding rate (optional)
        
        Returns:
            TradingSignal or None if no valid signal
        """
        if len(df) < 50:
            logger.warning(f"Insufficient data for {symbol}")
            return None
        
        # Ensure indicators are calculated
        if 'ema_fast' not in df.columns:
            df = TechnicalIndicators.add_all_indicators(df)
        
        # Get latest values
        latest = df.iloc[-1]
        prev = df.iloc[-2]
        
        # Initialize scores
        long_score = 0.0
        short_score = 0.0
        reasons_long = []
        reasons_short = []
        
        # =================================================================
        # 1. TREND ANALYSIS (Weight: 25%)
        # =================================================================
        trend = latest['trend']
        
        if trend == 1:  # Uptrend
            long_score += 0.25
            reasons_long.append("EMA alignment bullish")
        elif trend == -1:  # Downtrend
            short_score += 0.25
            reasons_short.append("EMA alignment bearish")
        
        # Price above/below EMAs
        if latest['close'] > latest['ema_fast'] > latest['ema_medium']:
            long_score += 0.05
            reasons_long.append("Price above EMAs")
        elif latest['close'] < latest['ema_fast'] < latest['ema_medium']:
            short_score += 0.05
            reasons_short.append("Price below EMAs")
        
        # =================================================================
        # 2. MOMENTUM - RSI (Weight: 15%)
        # =================================================================
        rsi = latest['rsi']
        
        if rsi < settings.RSI_OVERSOLD:
            # Oversold - potential long
            long_score += 0.15
            reasons_long.append(f"RSI oversold ({rsi:.1f})")
        elif rsi > settings.RSI_OVERBOUGHT:
            # Overbought - potential short
            short_score += 0.15
            reasons_short.append(f"RSI overbought ({rsi:.1f})")
        elif 40 <= rsi <= 60:
            # Neutral zone - slight continuation bias
            if trend == 1:
                long_score += 0.05
            elif trend == -1:
                short_score += 0.05
        
        # RSI divergence
        if latest['close'] > prev['close'] and latest['rsi'] < prev['rsi']:
            short_score += 0.05
            reasons_short.append("Bearish RSI divergence")
        elif latest['close'] < prev['close'] and latest['rsi'] > prev['rsi']:
            long_score += 0.05
            reasons_long.append("Bullish RSI divergence")
        
        # =================================================================
        # 3. MOMENTUM - MACD (Weight: 15%)
        # =================================================================
        macd_hist = latest['macd_hist']
        prev_macd_hist = prev['macd_hist']
        
        # MACD histogram direction
        if macd_hist > 0 and macd_hist > prev_macd_hist:
            long_score += 0.10
            reasons_long.append("MACD histogram rising")
        elif macd_hist < 0 and macd_hist < prev_macd_hist:
            short_score += 0.10
            reasons_short.append("MACD histogram falling")
        
        # MACD crossover
        if prev['macd'] < prev['macd_signal'] and latest['macd'] > latest['macd_signal']:
            long_score += 0.10
            reasons_long.append("MACD bullish crossover")
        elif prev['macd'] > prev['macd_signal'] and latest['macd'] < latest['macd_signal']:
            short_score += 0.10
            reasons_short.append("MACD bearish crossover")
        
        # =================================================================
        # 4. MEAN REVERSION - Bollinger Bands (Weight: 15%)
        # =================================================================
        bb_position = latest['bb_position']
        
        if bb_position < 0.1:  # Near lower band
            long_score += 0.15
            reasons_long.append("Price at lower Bollinger Band")
        elif bb_position > 0.9:  # Near upper band
            short_score += 0.15
            reasons_short.append("Price at upper Bollinger Band")
        
        # BB squeeze (low volatility, potential breakout)
        bb_width = latest['bb_width']
        avg_bb_width = df['bb_width'].rolling(20).mean().iloc[-1]
        if bb_width < avg_bb_width * 0.7:
            # Squeeze - prepare for breakout
            if trend == 1:
                long_score += 0.05
                reasons_long.append("BB squeeze with bullish bias")
            elif trend == -1:
                short_score += 0.05
                reasons_short.append("BB squeeze with bearish bias")
        
        # =================================================================
        # 5. VOLUME CONFIRMATION (Weight: 10%)
        # =================================================================
        volume_ratio = latest['volume_ratio']
        
        if volume_ratio >= settings.MIN_VOLUME_RATIO:
            # High volume confirms the move
            if long_score > short_score:
                long_score += 0.10
                reasons_long.append(f"Volume confirmation ({volume_ratio:.1f}x)")
            elif short_score > long_score:
                short_score += 0.10
                reasons_short.append(f"Volume confirmation ({volume_ratio:.1f}x)")
        
        # OBV trend
        if latest['obv'] > latest['obv_ema']:
            long_score += 0.03
        else:
            short_score += 0.03
        
        # =================================================================
        # 6. STOCHASTIC (Weight: 10%)
        # =================================================================
        stoch_k = latest['stoch_k']
        stoch_d = latest['stoch_d']
        
        if stoch_k < 20 and stoch_k > stoch_d:
            long_score += 0.10
            reasons_long.append("Stochastic bullish from oversold")
        elif stoch_k > 80 and stoch_k < stoch_d:
            short_score += 0.10
            reasons_short.append("Stochastic bearish from overbought")
        
        # =================================================================
        # 7. FUNDING RATE (Weight: 10%) - Perp specific
        # =================================================================
        if funding_rate is not None:
            funding_signal = self.funding_analyzer.analyze_funding(
                symbol, funding_rate, predicted_funding or 0
            )
            
            if funding_signal['signal'] == 1:  # Bullish
                long_score += 0.10 * funding_signal['strength']
                reasons_long.append(funding_signal['reasoning'])
            elif funding_signal['signal'] == -1:  # Bearish
                short_score += 0.10 * funding_signal['strength']
                reasons_short.append(funding_signal['reasoning'])
        
        # =================================================================
        # 8. ADX TREND STRENGTH (Filter)
        # =================================================================
        adx = latest['adx']
        if adx < 20:
            # Weak trend - reduce confidence
            long_score *= 0.8
            short_score *= 0.8
        elif adx > 40:
            # Strong trend - increase confidence
            long_score *= 1.1
            short_score *= 1.1
        
        # =================================================================
        # DETERMINE FINAL SIGNAL
        # =================================================================
        
        # Normalize scores
        long_score = min(1.0, long_score)
        short_score = min(1.0, short_score)
        
        # Calculate ATR for stop loss
        atr = latest['atr']
        current_price = latest['close']
        
        if long_score > short_score and long_score >= settings.MIN_SIGNAL_STRENGTH:
            signal_type = SignalType.LONG
            strength = long_score
            reasons = reasons_long
            
            # Stop loss below recent low or ATR-based
            stop_loss = current_price - (atr * 2)
            take_profit = current_price + (atr * 4)  # 2:1 R:R
            
        elif short_score > long_score and short_score >= settings.MIN_SIGNAL_STRENGTH:
            signal_type = SignalType.SHORT
            strength = short_score
            reasons = reasons_short
            
            # Stop loss above recent high or ATR-based
            stop_loss = current_price + (atr * 2)
            take_profit = current_price - (atr * 4)  # 2:1 R:R
            
        else:
            signal_type = SignalType.NEUTRAL
            strength = max(long_score, short_score)
            reasons = ["No clear signal"]
            stop_loss = 0
            take_profit = 0
        
        # Create signal
        signal = TradingSignal(
            symbol=symbol,
            signal_type=signal_type,
            strength=strength,
            entry_price=current_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            reasons=reasons,
            indicators=TechnicalIndicators.get_latest_indicators(df),
            timestamp=df.index[-1]
        )
        
        if signal.is_valid:
            logger.info(
                f"Signal generated for {symbol}: {signal_type.name} "
                f"(strength: {strength:.2f}) - {', '.join(reasons[:3])}"
            )
        
        return signal
    
    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        """
        Validate signal against higher timeframe
        
        Args:
            signal: The generated signal
            df_higher_tf: Higher timeframe DataFrame with indicators
        
        Returns:
            True if signal is confirmed by higher timeframe
        """
        if df_higher_tf is None or len(df_higher_tf) < 50:
            return True  # Skip validation if no higher TF data
        
        if 'ema_fast' not in df_higher_tf.columns:
            df_higher_tf = TechnicalIndicators.add_all_indicators(df_higher_tf)
        
        higher_trend = df_higher_tf.iloc[-1]['trend']
        
        # Confirm signal aligns with higher timeframe trend
        if signal.signal_type == SignalType.LONG and higher_trend == -1:
            logger.info(f"Signal rejected: Long signal against higher TF downtrend")
            return False
        
        if signal.signal_type == SignalType.SHORT and higher_trend == 1:
            logger.info(f"Signal rejected: Short signal against higher TF uptrend")
            return False
        
        return True
