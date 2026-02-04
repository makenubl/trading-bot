"""
Technical Indicators Module
"""
import pandas as pd
import numpy as np
from typing import Tuple, Optional
import ta

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)


class TechnicalIndicators:
    """Calculate technical indicators for trading signals"""
    
    @staticmethod
    def calculate_ema(df: pd.DataFrame, period: int, column: str = 'close') -> pd.Series:
        """Calculate Exponential Moving Average"""
        return ta.trend.ema_indicator(df[column], window=period)
    
    @staticmethod
    def calculate_sma(df: pd.DataFrame, period: int, column: str = 'close') -> pd.Series:
        """Calculate Simple Moving Average"""
        return ta.trend.sma_indicator(df[column], window=period)
    
    @staticmethod
    def calculate_rsi(df: pd.DataFrame, period: int = 14) -> pd.Series:
        """Calculate Relative Strength Index"""
        return ta.momentum.rsi(df['close'], window=period)
    
    @staticmethod
    def calculate_macd(
        df: pd.DataFrame,
        fast: int = 12,
        slow: int = 26,
        signal: int = 9
    ) -> Tuple[pd.Series, pd.Series, pd.Series]:
        """Calculate MACD, Signal, and Histogram"""
        macd = ta.trend.macd(df['close'], window_fast=fast, window_slow=slow)
        signal_line = ta.trend.macd_signal(df['close'], window_fast=fast, window_slow=slow, window_sign=signal)
        histogram = ta.trend.macd_diff(df['close'], window_fast=fast, window_slow=slow, window_sign=signal)
        return macd, signal_line, histogram
    
    @staticmethod
    def calculate_bollinger_bands(
        df: pd.DataFrame,
        period: int = 20,
        std_dev: float = 2.0
    ) -> Tuple[pd.Series, pd.Series, pd.Series]:
        """Calculate Bollinger Bands (upper, middle, lower)"""
        indicator = ta.volatility.BollingerBands(df['close'], window=period, window_dev=std_dev)
        return indicator.bollinger_hband(), indicator.bollinger_mavg(), indicator.bollinger_lband()
    
    @staticmethod
    def calculate_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
        """Calculate Average True Range"""
        return ta.volatility.average_true_range(df['high'], df['low'], df['close'], window=period)
    
    @staticmethod
    def calculate_adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
        """Calculate Average Directional Index"""
        return ta.trend.adx(df['high'], df['low'], df['close'], window=period)
    
    @staticmethod
    def calculate_stochastic(
        df: pd.DataFrame,
        k_period: int = 14,
        d_period: int = 3
    ) -> Tuple[pd.Series, pd.Series]:
        """Calculate Stochastic Oscillator (%K and %D)"""
        stoch = ta.momentum.StochasticOscillator(
            df['high'], df['low'], df['close'],
            window=k_period, smooth_window=d_period
        )
        return stoch.stoch(), stoch.stoch_signal()
    
    @staticmethod
    def calculate_vwap(df: pd.DataFrame) -> pd.Series:
        """Calculate Volume Weighted Average Price"""
        return ta.volume.volume_weighted_average_price(
            df['high'], df['low'], df['close'], df['volume']
        )
    
    @staticmethod
    def calculate_obv(df: pd.DataFrame) -> pd.Series:
        """Calculate On-Balance Volume"""
        return ta.volume.on_balance_volume(df['close'], df['volume'])
    
    @staticmethod
    def calculate_volume_ma(df: pd.DataFrame, period: int = 20) -> pd.Series:
        """Calculate Volume Moving Average"""
        return df['volume'].rolling(window=period).mean()
    
    @staticmethod
    def calculate_volume_ratio(df: pd.DataFrame, period: int = 20) -> pd.Series:
        """Calculate current volume to MA ratio"""
        vol_ma = TechnicalIndicators.calculate_volume_ma(df, period)
        return df['volume'] / vol_ma
    
    @staticmethod
    def add_all_indicators(df: pd.DataFrame) -> pd.DataFrame:
        """Add all indicators to dataframe"""
        df = df.copy()
        
        # EMAs
        df['ema_fast'] = TechnicalIndicators.calculate_ema(df, settings.EMA_FAST)
        df['ema_medium'] = TechnicalIndicators.calculate_ema(df, settings.EMA_MEDIUM)
        df['ema_slow'] = TechnicalIndicators.calculate_ema(df, settings.EMA_SLOW)
        
        # RSI
        df['rsi'] = TechnicalIndicators.calculate_rsi(df, settings.RSI_PERIOD)
        
        # MACD
        df['macd'], df['macd_signal'], df['macd_hist'] = TechnicalIndicators.calculate_macd(
            df, settings.MACD_FAST, settings.MACD_SLOW, settings.MACD_SIGNAL
        )
        
        # Bollinger Bands
        df['bb_upper'], df['bb_middle'], df['bb_lower'] = TechnicalIndicators.calculate_bollinger_bands(
            df, settings.BB_PERIOD, settings.BB_STD_DEV
        )
        df['bb_width'] = (df['bb_upper'] - df['bb_lower']) / df['bb_middle']
        df['bb_position'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])
        
        # ATR
        df['atr'] = TechnicalIndicators.calculate_atr(df, settings.ATR_PERIOD)
        df['atr_pct'] = df['atr'] / df['close'] * 100
        
        # ADX
        df['adx'] = TechnicalIndicators.calculate_adx(df)
        
        # Stochastic
        df['stoch_k'], df['stoch_d'] = TechnicalIndicators.calculate_stochastic(df)
        
        # Volume
        df['volume_ma'] = TechnicalIndicators.calculate_volume_ma(df, settings.VOLUME_MA_PERIOD)
        df['volume_ratio'] = TechnicalIndicators.calculate_volume_ratio(df, settings.VOLUME_MA_PERIOD)
        
        # OBV
        df['obv'] = TechnicalIndicators.calculate_obv(df)
        df['obv_ema'] = df['obv'].ewm(span=20).mean()
        
        # Price momentum
        df['price_change_1'] = df['close'].pct_change(1) * 100
        df['price_change_5'] = df['close'].pct_change(5) * 100
        df['price_change_10'] = df['close'].pct_change(10) * 100
        
        # Trend direction
        df['trend'] = np.where(
            (df['ema_fast'] > df['ema_medium']) & (df['ema_medium'] > df['ema_slow']),
            1,  # Uptrend
            np.where(
                (df['ema_fast'] < df['ema_medium']) & (df['ema_medium'] < df['ema_slow']),
                -1,  # Downtrend
                0  # Neutral
            )
        )
        
        return df
    
    @staticmethod
    def get_latest_indicators(df: pd.DataFrame) -> dict:
        """Get the latest indicator values as a dictionary"""
        if df.empty:
            return {}
        
        latest = df.iloc[-1]
        
        return {
            'close': latest['close'],
            'ema_fast': latest.get('ema_fast'),
            'ema_medium': latest.get('ema_medium'),
            'ema_slow': latest.get('ema_slow'),
            'rsi': latest.get('rsi'),
            'macd': latest.get('macd'),
            'macd_signal': latest.get('macd_signal'),
            'macd_hist': latest.get('macd_hist'),
            'bb_upper': latest.get('bb_upper'),
            'bb_middle': latest.get('bb_middle'),
            'bb_lower': latest.get('bb_lower'),
            'bb_position': latest.get('bb_position'),
            'atr': latest.get('atr'),
            'atr_pct': latest.get('atr_pct'),
            'adx': latest.get('adx'),
            'stoch_k': latest.get('stoch_k'),
            'stoch_d': latest.get('stoch_d'),
            'volume_ratio': latest.get('volume_ratio'),
            'trend': latest.get('trend'),
            'price_change_1': latest.get('price_change_1'),
            'price_change_5': latest.get('price_change_5'),
        }


class FundingRateAnalyzer:
    """Analyze funding rates for perp trading signals"""
    
    def __init__(self):
        self.funding_history: dict = {}
    
    def analyze_funding(self, symbol: str, current_rate: float, predicted_rate: float) -> dict:
        """
        Analyze funding rate for trading signal
        
        Returns:
            dict with 'signal' (-1, 0, 1) and 'strength' (0-1)
        """
        # Store history
        if symbol not in self.funding_history:
            self.funding_history[symbol] = []
        self.funding_history[symbol].append(current_rate)
        
        # Keep last 24 funding rates (3 days of 8-hour intervals)
        if len(self.funding_history[symbol]) > 24:
            self.funding_history[symbol] = self.funding_history[symbol][-24:]
        
        signal = 0
        strength = 0.0
        reasoning = ""
        
        # Extreme positive funding = too many longs, fade (go short)
        if current_rate >= settings.FUNDING_RATE_EXTREME_LONG:
            signal = -1  # Short signal
            strength = min(1.0, current_rate / 0.2)  # Scale to max 0.2%
            reasoning = f"Extreme positive funding ({current_rate:.4%}) - overcrowded longs"
        
        # Extreme negative funding = too many shorts, fade (go long)
        elif current_rate <= settings.FUNDING_RATE_EXTREME_SHORT:
            signal = 1  # Long signal
            strength = min(1.0, abs(current_rate) / 0.2)
            reasoning = f"Extreme negative funding ({current_rate:.4%}) - overcrowded shorts"
        
        # Neutral funding
        else:
            signal = 0
            strength = 0.0
            reasoning = f"Neutral funding ({current_rate:.4%})"
        
        return {
            'signal': signal,
            'strength': strength,
            'current_rate': current_rate,
            'predicted_rate': predicted_rate,
            'reasoning': reasoning,
        }
    
    def get_funding_trend(self, symbol: str) -> int:
        """
        Determine if funding is trending up or down
        
        Returns:
            1 if trending up (becoming more positive)
            -1 if trending down (becoming more negative)
            0 if neutral
        """
        history = self.funding_history.get(symbol, [])
        if len(history) < 3:
            return 0
        
        recent = history[-3:]
        if all(recent[i] < recent[i+1] for i in range(len(recent)-1)):
            return 1  # Trending up
        elif all(recent[i] > recent[i+1] for i in range(len(recent)-1)):
            return -1  # Trending down
        return 0
