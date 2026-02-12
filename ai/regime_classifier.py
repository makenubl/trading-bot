"""
Advanced Market Regime Classifier v4.0
======================================
Multi-factor regime detection using:
- ATR volatility clustering
- ADX trend strength
- Hurst exponent (mean-reversion vs trending)
- Rolling variance ratio
- Bollinger Band width compression/expansion
- EMA structure alignment

Produces one of 5 regime states, each with specific strategy behavior.
"""
import numpy as np
import pandas as pd
from enum import Enum
from dataclasses import dataclass, field
from typing import Optional, Dict, List, Tuple
from datetime import datetime
import math

from utils.logger import get_logger

logger = get_logger(__name__)


class MarketRegime(Enum):
    """Market regime classifications"""
    TRENDING_UP = "trending_up"
    TRENDING_DOWN = "trending_down"
    RANGING = "ranging"
    HIGH_VOL_BREAKOUT = "high_vol_breakout"
    LOW_VOL_COMPRESSION = "low_vol_compression"


@dataclass
class RegimeState:
    """Complete regime analysis result"""
    regime: MarketRegime
    confidence: float  # 0-1
    adx: float
    atr_pct: float
    hurst: float
    bb_squeeze: float  # 0=max squeeze, 1=max expansion
    variance_ratio: float
    trend_alignment: int  # -1, 0, 1
    volatility_percentile: float  # 0-100
    
    # Strategy parameters derived from regime
    recommended_sl_multiplier: float = 1.0
    recommended_tp_multiplier: float = 1.0
    recommended_position_size_mult: float = 1.0
    allow_mean_reversion: bool = False
    allow_trend_following: bool = True
    allow_breakout: bool = False
    min_signal_strength: float = 0.45
    
    def __str__(self):
        return (f"Regime={self.regime.value} conf={self.confidence:.2f} "
                f"ADX={self.adx:.1f} ATR%={self.atr_pct:.2f} "
                f"Hurst={self.hurst:.2f} VR={self.variance_ratio:.2f}")


class AdvancedRegimeClassifier:
    """
    Advanced market regime classification engine.
    
    Uses multiple independent metrics to classify current market conditions
    and adapt strategy behavior accordingly.
    """
    
    # Regime transition smoothing — avoid whipsaw
    REGIME_HISTORY_LENGTH = 5  # Look at last N regime readings
    TRANSITION_THRESHOLD = 3  # Need 3/5 agreement for regime change
    
    def __init__(self):
        self._regime_history: List[MarketRegime] = []
        self._last_regime: Optional[RegimeState] = None
        self._symbol_regimes: Dict[str, RegimeState] = {}
    
    def classify(self, df: pd.DataFrame, symbol: str = "") -> RegimeState:
        """
        Classify market regime from OHLCV data.
        
        Args:
            df: DataFrame with OHLCV + indicators (at least 60 candles)
            symbol: Symbol name for caching
            
        Returns:
            RegimeState with regime classification and strategy parameters
        """
        if len(df) < 60:
            return self._default_regime()
        
        # Compute all regime metrics
        adx = self._compute_adx(df)
        atr_pct = self._compute_atr_pct(df)
        hurst = self._compute_hurst_exponent(df, max_lag=20)
        bb_squeeze = self._compute_bb_squeeze(df)
        variance_ratio = self._compute_variance_ratio(df)
        trend_alignment = self._compute_trend_alignment(df)
        vol_percentile = self._compute_volatility_percentile(df, window=50)
        
        # Score each possible regime
        scores = self._score_regimes(
            adx=adx,
            atr_pct=atr_pct,
            hurst=hurst,
            bb_squeeze=bb_squeeze,
            variance_ratio=variance_ratio,
            trend_alignment=trend_alignment,
            vol_percentile=vol_percentile,
        )
        
        # Pick highest-scoring regime
        raw_regime = max(scores, key=scores.get)
        raw_confidence = scores[raw_regime]
        
        # Smooth regime transitions
        self._regime_history.append(raw_regime)
        if len(self._regime_history) > self.REGIME_HISTORY_LENGTH:
            self._regime_history = self._regime_history[-self.REGIME_HISTORY_LENGTH:]
        
        # Use smoothed regime if enough history
        if len(self._regime_history) >= self.TRANSITION_THRESHOLD:
            from collections import Counter
            regime_counts = Counter(self._regime_history)
            most_common = regime_counts.most_common(1)[0]
            if most_common[1] >= self.TRANSITION_THRESHOLD:
                smoothed_regime = most_common[0]
            else:
                smoothed_regime = raw_regime
        else:
            smoothed_regime = raw_regime
        
        # Build regime state with strategy parameters
        state = self._build_regime_state(
            regime=smoothed_regime,
            confidence=raw_confidence,
            adx=adx,
            atr_pct=atr_pct,
            hurst=hurst,
            bb_squeeze=bb_squeeze,
            variance_ratio=variance_ratio,
            trend_alignment=trend_alignment,
            vol_percentile=vol_percentile,
        )
        
        self._last_regime = state
        if symbol:
            self._symbol_regimes[symbol] = state
        
        return state
    
    def get_cached_regime(self, symbol: str) -> Optional[RegimeState]:
        """Get last computed regime for a symbol."""
        return self._symbol_regimes.get(symbol)
    
    # =========================================================================
    # METRIC COMPUTATIONS
    # =========================================================================
    
    def _compute_adx(self, df: pd.DataFrame) -> float:
        """Get ADX from indicators or compute."""
        if 'adx' in df.columns:
            val = df['adx'].iloc[-1]
            return val if not math.isnan(val) else 20.0
        return 20.0
    
    def _compute_atr_pct(self, df: pd.DataFrame) -> float:
        """ATR as percentage of price."""
        if 'atr' in df.columns and 'close' in df.columns:
            atr = df['atr'].iloc[-1]
            close = df['close'].iloc[-1]
            if not math.isnan(atr) and close > 0:
                return (atr / close) * 100
        return 1.0
    
    def _compute_hurst_exponent(self, df: pd.DataFrame, max_lag: int = 20) -> float:
        """
        Compute Hurst exponent to distinguish trending (H>0.5) from 
        mean-reverting (H<0.5) behavior.
        
        H > 0.5 → Trending (persistent, momentum works)
        H = 0.5 → Random walk
        H < 0.5 → Mean-reverting (range-bound, mean-reversion works)
        """
        try:
            prices = df['close'].values[-60:]
            if len(prices) < max_lag * 2:
                return 0.5
            
            lags = range(2, max_lag + 1)
            tau = []
            for lag in lags:
                diff = prices[lag:] - prices[:-lag]
                std = np.std(diff)
                if std > 0:
                    tau.append(std)
                else:
                    tau.append(1e-10)
            
            if len(tau) < 3:
                return 0.5
            
            log_lags = np.log(list(lags[:len(tau)]))
            log_tau = np.log(tau)
            
            # Linear regression: log(tau) = H * log(lag) + c
            coeffs = np.polyfit(log_lags, log_tau, 1)
            hurst = coeffs[0]
            
            return max(0.0, min(1.0, hurst))
        except Exception:
            return 0.5
    
    def _compute_bb_squeeze(self, df: pd.DataFrame) -> float:
        """
        Bollinger Band squeeze indicator.
        0 = maximum squeeze (low volatility compression)
        1 = maximum expansion (high volatility)
        """
        if 'bb_width' not in df.columns:
            return 0.5
        
        bb_width = df['bb_width'].iloc[-1]
        avg_width = df['bb_width'].rolling(50).mean().iloc[-1] if len(df) >= 50 else df['bb_width'].mean()
        
        if math.isnan(bb_width) or math.isnan(avg_width) or avg_width == 0:
            return 0.5
        
        ratio = bb_width / avg_width
        return max(0.0, min(1.0, ratio / 2.0))  # Normalize: 0.5 = average
    
    def _compute_variance_ratio(self, df: pd.DataFrame, short_window: int = 5, long_window: int = 20) -> float:
        """
        Variance ratio test.
        VR > 1 → Trending (positive autocorrelation)
        VR < 1 → Mean-reverting (negative autocorrelation)
        VR = 1 → Random walk
        """
        try:
            returns = df['close'].pct_change().dropna().values[-long_window * 2:]
            if len(returns) < long_window:
                return 1.0
            
            short_var = np.var(returns[-short_window:])
            long_var = np.var(returns[-long_window:])
            
            if long_var == 0:
                return 1.0
            
            # Normalize: long-period variance should be N times short
            vr = (long_var / long_window) / (short_var / short_window) if short_var > 0 else 1.0
            return max(0.1, min(5.0, vr))
        except Exception:
            return 1.0
    
    def _compute_trend_alignment(self, df: pd.DataFrame) -> int:
        """
        EMA alignment: -1 (bearish), 0 (neutral), 1 (bullish).
        """
        if 'trend' in df.columns:
            return int(df['trend'].iloc[-1])
        return 0
    
    def _compute_volatility_percentile(self, df: pd.DataFrame, window: int = 50) -> float:
        """
        Current ATR as percentile of recent history.
        High percentile = unusually volatile.
        """
        if 'atr' not in df.columns or len(df) < window:
            return 50.0
        
        atr_series = df['atr'].iloc[-window:]
        current_atr = df['atr'].iloc[-1]
        
        if math.isnan(current_atr):
            return 50.0
        
        percentile = (atr_series < current_atr).sum() / len(atr_series) * 100
        return percentile
    
    # =========================================================================
    # REGIME SCORING
    # =========================================================================
    
    def _score_regimes(self, adx, atr_pct, hurst, bb_squeeze, 
                       variance_ratio, trend_alignment, vol_percentile) -> Dict[MarketRegime, float]:
        """Score each possible regime state."""
        scores = {}
        
        # TRENDING_UP
        score = 0.0
        if trend_alignment == 1: score += 0.35
        if adx > 25: score += 0.20
        if hurst > 0.55: score += 0.20
        if variance_ratio > 1.2: score += 0.15
        if bb_squeeze > 0.4: score += 0.10
        scores[MarketRegime.TRENDING_UP] = min(1.0, score)
        
        # TRENDING_DOWN
        score = 0.0
        if trend_alignment == -1: score += 0.35
        if adx > 25: score += 0.20
        if hurst > 0.55: score += 0.20
        if variance_ratio > 1.2: score += 0.15
        if bb_squeeze > 0.4: score += 0.10
        scores[MarketRegime.TRENDING_DOWN] = min(1.0, score)
        
        # RANGING
        score = 0.0
        if adx < 20: score += 0.30
        if 0.35 < hurst < 0.55: score += 0.20
        if 0.7 < variance_ratio < 1.3: score += 0.20
        if 0.3 < bb_squeeze < 0.6: score += 0.15
        if trend_alignment == 0: score += 0.15
        scores[MarketRegime.RANGING] = min(1.0, score)
        
        # HIGH_VOL_BREAKOUT
        score = 0.0
        if vol_percentile > 80: score += 0.30
        if atr_pct > 1.5: score += 0.25
        if adx > 30: score += 0.20
        if bb_squeeze > 0.7: score += 0.15
        if variance_ratio > 1.5: score += 0.10
        scores[MarketRegime.HIGH_VOL_BREAKOUT] = min(1.0, score)
        
        # LOW_VOL_COMPRESSION
        score = 0.0
        if vol_percentile < 20: score += 0.30
        if bb_squeeze < 0.3: score += 0.30
        if adx < 15: score += 0.20
        if atr_pct < 0.5: score += 0.20
        scores[MarketRegime.LOW_VOL_COMPRESSION] = min(1.0, score)
        
        return scores
    
    # =========================================================================
    # REGIME → STRATEGY PARAMETERS
    # =========================================================================
    
    def _build_regime_state(self, regime, confidence, adx, atr_pct, hurst,
                            bb_squeeze, variance_ratio, trend_alignment, vol_percentile) -> RegimeState:
        """Map regime to concrete strategy parameters."""
        
        params = {
            MarketRegime.TRENDING_UP: {
                'recommended_sl_multiplier': 1.5,   # Wider SL - let trends breathe
                'recommended_tp_multiplier': 2.0,    # Larger TP - ride the trend
                'recommended_position_size_mult': 1.0,
                'allow_mean_reversion': False,
                'allow_trend_following': True,
                'allow_breakout': False,
                'min_signal_strength': 0.40,
            },
            MarketRegime.TRENDING_DOWN: {
                'recommended_sl_multiplier': 1.5,
                'recommended_tp_multiplier': 2.0,
                'recommended_position_size_mult': 1.0,
                'allow_mean_reversion': False,
                'allow_trend_following': True,
                'allow_breakout': False,
                'min_signal_strength': 0.40,
            },
            MarketRegime.RANGING: {
                'recommended_sl_multiplier': 1.0,    # Standard SL
                'recommended_tp_multiplier': 0.8,    # Smaller TP - take profits quick
                'recommended_position_size_mult': 0.7,  # Smaller positions
                'allow_mean_reversion': True,
                'allow_trend_following': False,
                'allow_breakout': False,
                'min_signal_strength': 0.55,  # Higher bar for entry
            },
            MarketRegime.HIGH_VOL_BREAKOUT: {
                'recommended_sl_multiplier': 2.0,    # Wide SL - volatile swings
                'recommended_tp_multiplier': 2.5,    # Big TP targets
                'recommended_position_size_mult': 0.5,  # Small size - high risk
                'allow_mean_reversion': False,
                'allow_trend_following': True,
                'allow_breakout': True,
                'min_signal_strength': 0.50,
            },
            MarketRegime.LOW_VOL_COMPRESSION: {
                'recommended_sl_multiplier': 0.8,    # Tighter SL in squeeze
                'recommended_tp_multiplier': 1.5,    # Moderate TP
                'recommended_position_size_mult': 0.3,  # Very small - breakout imminent
                'allow_mean_reversion': True,
                'allow_trend_following': False,
                'allow_breakout': True,  # Breakout expected
                'min_signal_strength': 0.60,  # Very selective
            },
        }
        
        p = params.get(regime, params[MarketRegime.RANGING])
        
        return RegimeState(
            regime=regime,
            confidence=confidence,
            adx=adx,
            atr_pct=atr_pct,
            hurst=hurst,
            bb_squeeze=bb_squeeze,
            variance_ratio=variance_ratio,
            trend_alignment=trend_alignment,
            volatility_percentile=vol_percentile,
            **p,
        )
    
    def _default_regime(self) -> RegimeState:
        """Default regime when data is insufficient."""
        return RegimeState(
            regime=MarketRegime.RANGING,
            confidence=0.3,
            adx=20.0,
            atr_pct=1.0,
            hurst=0.5,
            bb_squeeze=0.5,
            variance_ratio=1.0,
            trend_alignment=0,
            volatility_percentile=50.0,
            min_signal_strength=0.55,
        )
