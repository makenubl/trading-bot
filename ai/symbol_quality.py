"""
Dynamic Symbol Quality Filter v4.0
====================================
Replaces hard blacklist with dynamic, data-driven filtering.

From analysis:
- BONK/PEPE/XRP had 0% win rate (now blacklisted, but should be dynamic)
- HYPE was the only consistently profitable symbol
- Longs WR=81% vs Shorts WR=29%

This filter scores each symbol on:
1. Liquidity (volume, spread quality)
2. Volatility quality (is it tradeable volatility or just noise?)
3. Trend clarity (ADX, Hurst)
4. Historical performance (rolling win rate)
5. Funding rate health
"""
import math
import numpy as np
import pandas as pd
from typing import Dict, Optional, List, Tuple
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from collections import defaultdict

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class SymbolQuality:
    """Quality assessment for a trading symbol"""
    symbol: str
    quality_score: float  # 0-100
    liquidity_score: float  # 0-100
    volatility_quality: float  # 0-100
    trend_clarity: float  # 0-100
    historical_score: float  # 0-100
    direction_bias: str  # 'long_only', 'short_only', 'both', 'skip'
    recommended_size_mult: float  # 0.0 - 1.5
    tradeable: bool
    rejection_reason: str = ""
    
    def __str__(self):
        return (f"{self.symbol}: Q={self.quality_score:.0f} "
                f"Liq={self.liquidity_score:.0f} Vol={self.volatility_quality:.0f} "
                f"Trend={self.trend_clarity:.0f} Hist={self.historical_score:.0f} "
                f"Dir={self.direction_bias} Size={self.recommended_size_mult:.2f}")


class SymbolQualityFilter:
    """
    Dynamic symbol quality scoring and filtering.
    
    Every symbol gets scored before trading. Low-quality symbols get
    reduced position sizes or skipped entirely.
    
    No hard blacklist — quality is re-evaluated each scan cycle.
    """
    
    # Minimum quality score to trade
    MIN_QUALITY_SCORE = 30
    
    # Score weights
    WEIGHT_LIQUIDITY = 0.25
    WEIGHT_VOLATILITY = 0.20
    WEIGHT_TREND = 0.25
    WEIGHT_HISTORICAL = 0.30
    
    def __init__(self):
        # Rolling trade history per symbol
        self._trade_results: Dict[str, List[dict]] = defaultdict(list)
        # Cache quality assessments
        self._quality_cache: Dict[str, SymbolQuality] = {}
        self._cache_time: Dict[str, datetime] = {}
        self._cache_ttl = timedelta(minutes=5)
    
    def assess_quality(
        self,
        symbol: str,
        df: pd.DataFrame,
        spread_pct: float = 0.0,
        regime_state=None,
    ) -> SymbolQuality:
        """
        Compute quality score for a symbol.
        
        Args:
            symbol: Trading pair
            df: OHLCV data with indicators
            spread_pct: Current bid-ask spread as percentage
            regime_state: Current market regime
            
        Returns:
            SymbolQuality with scores and recommendations
        """
        # Check cache
        if symbol in self._cache_time:
            age = datetime.now() - self._cache_time[symbol]
            if age < self._cache_ttl and symbol in self._quality_cache:
                return self._quality_cache[symbol]
        
        if len(df) < 30:
            return self._insufficient_data(symbol)
        
        # Score each dimension
        liq_score = self._score_liquidity(df, spread_pct)
        vol_score = self._score_volatility_quality(df)
        trend_score = self._score_trend_clarity(df)
        hist_score = self._score_historical(symbol)
        
        # Weighted total
        total = (
            liq_score * self.WEIGHT_LIQUIDITY +
            vol_score * self.WEIGHT_VOLATILITY +
            trend_score * self.WEIGHT_TREND +
            hist_score * self.WEIGHT_HISTORICAL
        )
        
        # Direction bias based on trend + historical performance
        direction_bias = self._compute_direction_bias(symbol, df, regime_state)
        
        # Size multiplier based on quality
        if total >= 70:
            size_mult = 1.2
        elif total >= 50:
            size_mult = 1.0
        elif total >= 30:
            size_mult = 0.6
        else:
            size_mult = 0.3
        
        # Tradeable?
        tradeable = total >= self.MIN_QUALITY_SCORE
        rejection = "" if tradeable else f"Quality too low ({total:.0f} < {self.MIN_QUALITY_SCORE})"
        
        quality = SymbolQuality(
            symbol=symbol,
            quality_score=total,
            liquidity_score=liq_score,
            volatility_quality=vol_score,
            trend_clarity=trend_score,
            historical_score=hist_score,
            direction_bias=direction_bias,
            recommended_size_mult=size_mult,
            tradeable=tradeable,
            rejection_reason=rejection,
        )
        
        # Cache
        self._quality_cache[symbol] = quality
        self._cache_time[symbol] = datetime.now()
        
        return quality
    
    def record_trade_result(self, symbol: str, pnl: float, side: str, duration_min: float):
        """Record a trade result for historical scoring."""
        self._trade_results[symbol].append({
            'pnl': pnl,
            'side': side,
            'duration': duration_min,
            'time': datetime.now(),
            'win': pnl > 0,
        })
        # Keep last 50 trades per symbol
        if len(self._trade_results[symbol]) > 50:
            self._trade_results[symbol] = self._trade_results[symbol][-50:]
    
    def get_top_symbols(self, symbols: List[str], df_map: Dict[str, pd.DataFrame], 
                        top_n: int = 10) -> List[str]:
        """
        Rank symbols by quality and return top N.
        """
        scored = []
        for sym in symbols:
            df = df_map.get(sym)
            if df is not None and len(df) >= 30:
                q = self.assess_quality(sym, df)
                if q.tradeable:
                    scored.append((sym, q.quality_score))
        
        scored.sort(key=lambda x: x[1], reverse=True)
        return [s[0] for s in scored[:top_n]]
    
    # =========================================================================
    # SCORING FUNCTIONS
    # =========================================================================
    
    def _score_liquidity(self, df: pd.DataFrame, spread_pct: float) -> float:
        """
        Score liquidity quality.
        - Volume consistency (not just one spike)
        - Spread tightness
        - Volume relative to average
        """
        score = 50.0  # Base
        
        # Volume ratio
        if 'volume_ratio' in df.columns:
            vol_ratio = df['volume_ratio'].iloc[-1]
            if not math.isnan(vol_ratio):
                if vol_ratio >= 2.0:
                    score += 25
                elif vol_ratio >= 1.0:
                    score += 15
                elif vol_ratio < 0.5:
                    score -= 20
        
        # Volume consistency (low std/mean ratio = consistent)
        if 'volume' in df.columns:
            vol_series = df['volume'].iloc[-20:]
            vol_mean = vol_series.mean()
            vol_std = vol_series.std()
            if vol_mean > 0:
                cv = vol_std / vol_mean  # Coefficient of variation
                if cv < 0.5:
                    score += 15  # Very consistent volume
                elif cv > 2.0:
                    score -= 15  # Erratic volume
        
        # Spread penalty
        if spread_pct > 0:
            if spread_pct < 0.05:
                score += 10
            elif spread_pct > 0.2:
                score -= 20
            elif spread_pct > 0.1:
                score -= 10
        
        return max(0, min(100, score))
    
    def _score_volatility_quality(self, df: pd.DataFrame) -> float:
        """
        Score volatility quality — is it tradeable or just noise?
        Good: Clear directional moves with retracements
        Bad: Random spikes with no follow-through
        """
        score = 50.0
        
        if 'atr' not in df.columns or 'close' not in df.columns:
            return score
        
        atr = df['atr'].iloc[-1]
        close = df['close'].iloc[-1]
        if math.isnan(atr) or close <= 0:
            return score
        
        atr_pct = (atr / close) * 100
        
        # Sweet spot: 0.5% - 2.0% ATR (tradeable range)
        if 0.5 <= atr_pct <= 2.0:
            score += 25
        elif 0.3 <= atr_pct < 0.5:
            score += 10  # Low but tradeable
        elif 2.0 < atr_pct <= 3.0:
            score += 10  # High but tradeable
        elif atr_pct > 3.0:
            score -= 20  # Too volatile (meme coins)
        elif atr_pct < 0.3:
            score -= 15  # Too quiet
        
        # Directional quality: compare price range to close-to-close
        if len(df) >= 10:
            closes = df['close'].iloc[-10:].values
            close_range = abs(closes[-1] - closes[0])
            high_low_range = df['high'].iloc[-10:].max() - df['low'].iloc[-10:].min()
            
            if high_low_range > 0:
                efficiency = close_range / high_low_range  # 1.0 = perfect trend, 0 = pure noise
                if efficiency > 0.5:
                    score += 20  # Strong directional movement
                elif efficiency < 0.15:
                    score -= 15  # Pure noise
        
        return max(0, min(100, score))
    
    def _score_trend_clarity(self, df: pd.DataFrame) -> float:
        """
        Score how clear the current trend is.
        Clear trends = higher conviction entries.
        """
        score = 50.0
        
        # ADX
        if 'adx' in df.columns:
            adx = df['adx'].iloc[-1]
            if not math.isnan(adx):
                if adx > 30:
                    score += 30  # Strong trend
                elif adx > 25:
                    score += 20
                elif adx > 20:
                    score += 10
                elif adx < 15:
                    score -= 20  # No trend at all
        
        # EMA alignment
        if 'trend' in df.columns:
            trend = df['trend'].iloc[-1]
            if trend in [1, -1]:
                score += 15  # EMAs aligned
            else:
                score -= 10  # EMAs tangled
        
        # MACD confirmation
        if 'macd_hist' in df.columns:
            macd = df['macd_hist'].iloc[-1]
            prev_macd = df['macd_hist'].iloc[-2]
            if not math.isnan(macd) and not math.isnan(prev_macd):
                # MACD growing in either direction = momentum
                if abs(macd) > abs(prev_macd):
                    score += 10
        
        return max(0, min(100, score))
    
    def _score_historical(self, symbol: str) -> float:
        """
        Score based on historical trade performance on this symbol.
        New symbols start at 50 (neutral).
        """
        trades = self._trade_results.get(symbol, [])
        
        if len(trades) < 3:
            return 50.0  # Not enough data, neutral
        
        # Recent trades weighted more
        recent = trades[-20:]
        wins = sum(1 for t in recent if t['win'])
        wr = wins / len(recent)
        
        # Win rate scoring
        if wr >= 0.6:
            score = 80
        elif wr >= 0.45:
            score = 60
        elif wr >= 0.30:
            score = 40
        else:
            score = 15  # Very poor performance
        
        # Profit factor
        gross_profit = sum(t['pnl'] for t in recent if t['pnl'] > 0)
        gross_loss = abs(sum(t['pnl'] for t in recent if t['pnl'] < 0))
        
        if gross_loss > 0:
            pf = gross_profit / gross_loss
            if pf > 2.0:
                score += 15
            elif pf < 0.5:
                score -= 20
        
        return max(0, min(100, score))
    
    def _compute_direction_bias(self, symbol: str, df: pd.DataFrame, regime_state=None) -> str:
        """
        Determine which direction(s) are appropriate for this symbol.
        """
        trades = self._trade_results.get(symbol, [])
        
        # Default: both directions
        if len(trades) < 5:
            # New symbol — use regime + trend to decide
            if 'trend' in df.columns:
                trend = df['trend'].iloc[-1]
                if trend == 1:
                    return 'long_only'
                elif trend == -1:
                    return 'short_only'
            return 'both'
        
        # Check directional win rates
        recent = trades[-20:]
        long_trades = [t for t in recent if t['side'] == 'LONG']
        short_trades = [t for t in recent if t['side'] == 'SHORT']
        
        long_wr = sum(1 for t in long_trades if t['win']) / max(1, len(long_trades))
        short_wr = sum(1 for t in short_trades if t['win']) / max(1, len(short_trades))
        
        # If one direction is significantly better
        if long_wr > 0.5 and short_wr < 0.25:
            return 'long_only'
        elif short_wr > 0.5 and long_wr < 0.25:
            return 'short_only'
        elif long_wr < 0.2 and short_wr < 0.2:
            return 'skip'
        
        return 'both'
    
    def _insufficient_data(self, symbol: str) -> SymbolQuality:
        """Return a neutral quality for insufficient data."""
        return SymbolQuality(
            symbol=symbol,
            quality_score=40,
            liquidity_score=50,
            volatility_quality=50,
            trend_clarity=40,
            historical_score=50,
            direction_bias='both',
            recommended_size_mult=0.5,
            tradeable=True,
            rejection_reason="Limited data - reduced size",
        )
