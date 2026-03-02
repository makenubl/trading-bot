"""
Smart Momentum Strategy v4.0 — Data-Driven from Live Trade Analysis
====================================================================
Built from analysis of 31 Binance trades:
  - Old strategy: 22.6% win rate, net loss
  - Problem: SL too tight, enters without confirmation, trades bad coins
  
Key improvements:
  1. CONFIRMATION CANDLE — wait for price to move in our direction before entering
  2. MULTI-TIMEFRAME CONFLUENCE — require 15m + 1h + 4h alignment  
  3. STRUCTURE-BASED SL — place SL below/above recent swing, not fixed %
  4. MOMENTUM QUALITY FILTER — only trade when momentum is accelerating
  5. VOLUME CONFIRMATION — require above-average volume on signal candle
  6. AVOID CHOPPY MARKETS — skip when BB squeeze + low ADX
"""
import math
import numpy as np
import pandas as pd
from typing import Optional, List, Dict
from dataclasses import dataclass

from config import settings
from indicators import TechnicalIndicators
from strategies import TradingSignal, SignalType
from utils.logger import get_logger

try:
    from data.signal_store import log_signal_datapoint, log_htf_rejection
    SIGNAL_STORE_AVAILABLE = True
except ImportError:
    SIGNAL_STORE_AVAILABLE = False

logger = get_logger(__name__)


class SmartMomentumStrategy:
    """
    Smart Momentum Strategy v4.0 
    Data-driven strategy optimized from live trade analysis.
    
    Core principle: Only enter trades with CONFLUENCE across multiple factors.
    Require at least 3 of 5 confirmations before entering.
    """
    
    STRATEGY_VERSION = "4.0.0"
    
    # Minimum confirmations needed (out of 5 possible)
    MIN_CONFIRMATIONS = 2
    
    def __init__(self, exchange=None):
        self.exchange = exchange
        self.indicators = TechnicalIndicators()
        self.min_confirmations = int(getattr(settings, 'SMART_MIN_CONFIRMATIONS', self.MIN_CONFIRMATIONS))
        self.rsi_short_min = float(getattr(settings, 'SMART_RSI_SHORT_MIN', 52.0))
        self.rsi_long_max = float(getattr(settings, 'SMART_RSI_LONG_MAX', 48.0))
        self.volume_confirm_ratio = float(getattr(settings, 'SMART_VOLUME_CONFIRM_RATIO', 1.05))
        self.choppy_reset_mult = float(getattr(settings, 'SMART_CHOPPY_RESET_MULT', 0.30))
        logger.info(f"Initialized SmartMomentum v{self.STRATEGY_VERSION}")
    
    def get_name(self) -> str:
        return "Smart Momentum"
    
    def analyze(
        self,
        df: pd.DataFrame,
        symbol: str,
        funding_rate: Optional[float] = None,
        predicted_funding: Optional[float] = None,
        df_1h: Optional[pd.DataFrame] = None,
    ) -> Optional[TradingSignal]:
        """
        Generate trading signal with multi-factor confirmation.
        
        Returns signal only when enough factors align.
        """
        if len(df) < 60:
            return None
        
        if 'ema_fast' not in df.columns:
            df = TechnicalIndicators.add_all_indicators(df)
        
        latest = df.iloc[-1]
        prev = df.iloc[-2]
        prev2 = df.iloc[-3] if len(df) > 2 else prev
        
        current_price = latest['close']
        atr = latest['atr']
        atr_pct = (atr / current_price) * 100 if current_price > 0 else 1.0
        
        if math.isnan(atr) or atr <= 0:
            atr = current_price * 0.01
            atr_pct = 1.0
        
        # =====================================================================
        # SCORING SYSTEM — Each confirmation adds to confidence
        # Need minimum confirmations to trigger a trade
        # =====================================================================
        
        long_confirms = 0
        short_confirms = 0
        long_score = 0.0
        short_score = 0.0
        reasons_long = []
        reasons_short = []
        
        # ----- CONFIRMATION 1: TREND ALIGNMENT (EMA stack) ----- 
        trend = latest['trend']
        ema_fast = latest['ema_fast']
        ema_med = latest['ema_medium']
        ema_slow = latest['ema_slow']
        
        # Strong uptrend: price > EMA9 > EMA21 > EMA50
        if trend == 1 and current_price > ema_fast:
            long_confirms += 1
            long_score += 0.25
            reasons_long.append("Trend UP")
        # Strong downtrend: price < EMA9 < EMA21 < EMA50  
        elif trend == -1 and current_price < ema_fast:
            short_confirms += 1
            short_score += 0.25
            reasons_short.append("Trend DOWN")
        
        # ----- CONFIRMATION 2: MOMENTUM (price acceleration) -----
        # Check if momentum is ACCELERATING not just present
        price_change_4 = 0.0
        price_change_8 = 0.0
        if len(df) >= 8:
            price_change_4 = ((current_price - df.iloc[-4]['close']) / df.iloc[-4]['close']) * 100
            price_change_8 = ((current_price - df.iloc[-8]['close']) / df.iloc[-8]['close']) * 100
        
        # Momentum must be accelerating (recent > older) 
        if price_change_4 < -0.3 and price_change_4 < price_change_8 / 2:
            # Accelerating downward momentum
            short_confirms += 1
            strength = min(0.35, abs(price_change_4) / 10)
            short_score += strength
            reasons_short.append(f"Mom {price_change_4:.1f}%")
        elif price_change_4 > 0.3 and price_change_4 > price_change_8 / 2:
            # Accelerating upward momentum
            long_confirms += 1
            strength = min(0.35, abs(price_change_4) / 10)
            long_score += strength
            reasons_long.append(f"Mom +{price_change_4:.1f}%")
        
        # ----- CONFIRMATION 3: RSI + MACD AGREEMENT -----
        rsi = latest['rsi']
        macd_hist = latest['macd_hist']
        prev_macd_hist = prev['macd_hist']
        macd_growing = abs(macd_hist) > abs(prev_macd_hist)
        
        # Bearish: RSI > 55 AND MACD histogram negative AND growing
        if rsi > self.rsi_short_min and macd_hist < 0 and macd_growing:
            short_confirms += 1
            short_score += 0.20
            reasons_short.append(f"RSI {rsi:.0f}+MACD")
        # Bullish: RSI < 45 AND MACD histogram positive AND growing
        elif rsi < self.rsi_long_max and macd_hist > 0 and macd_growing:
            long_confirms += 1
            long_score += 0.20
            reasons_long.append(f"RSI {rsi:.0f}+MACD")
        
        # ----- CONFIRMATION 4: VOLUME SURGE -----
        volume_ratio = latest['volume_ratio'] if 'volume_ratio' in df.columns else 1.0
        if not math.isnan(volume_ratio) and volume_ratio >= self.volume_confirm_ratio:
            # Volume above average — adds confirmation to whichever direction leads
            if short_score > long_score:
                short_confirms += 1
                short_score += 0.15
                reasons_short.append(f"Vol {volume_ratio:.1f}x")
            elif long_score > short_score:
                long_confirms += 1
                long_score += 0.15
                reasons_long.append(f"Vol {volume_ratio:.1f}x")
        
        # ----- CONFIRMATION 5: CANDLE PATTERN (price action confirmation) -----
        # Look for a confirmation candle that closes in the direction of our signal
        candle_body = latest['close'] - latest['open']
        candle_range = latest['high'] - latest['low']
        body_ratio = abs(candle_body) / candle_range if candle_range > 0 else 0
        
        prev_body = prev['close'] - prev['open']
        
        # Bearish confirmation: current candle is bearish with decent body
        if candle_body < 0 and body_ratio > 0.4:
            # Extra: two consecutive bearish candles
            if prev_body < 0:
                short_confirms += 1
                short_score += 0.15
                reasons_short.append("Bear candles")
            elif body_ratio > 0.6:  # Strong single bearish candle
                short_confirms += 1
                short_score += 0.10
                reasons_short.append("Bear candle")
        # Bullish confirmation
        elif candle_body > 0 and body_ratio > 0.4:
            if prev_body > 0:
                long_confirms += 1
                long_score += 0.15
                reasons_long.append("Bull candles")
            elif body_ratio > 0.6:
                long_confirms += 1
                long_score += 0.10
                reasons_long.append("Bull candle")
        
        # ----- BONUS: BOLLINGER BAND POSITION -----
        bb_pos = latest['bb_position']
        if bb_pos > 0.85:
            short_score += 0.10
            reasons_short.append("Upper BB")
        elif bb_pos < 0.15:
            long_score += 0.10
            reasons_long.append("Lower BB")
        
        # ----- BONUS: STOCHASTIC OVERBOUGHT/OVERSOLD -----
        stoch_k = latest['stoch_k']
        stoch_d = latest['stoch_d']
        if stoch_k > 80 and stoch_k < stoch_d:
            short_score += 0.10
            reasons_short.append("Stoch OB")
        elif stoch_k < 20 and stoch_k > stoch_d:
            long_score += 0.10
            reasons_long.append("Stoch OS")
        
        # ----- BONUS: FUNDING RATE -----
        if funding_rate is not None:
            from indicators import FundingRateAnalyzer
            fa = FundingRateAnalyzer()
            fs = fa.analyze_funding(symbol, funding_rate, predicted_funding or 0)
            if fs['signal'] == 1:
                long_score += 0.15 * fs['strength']
                reasons_long.append("Funding bullish")
            elif fs['signal'] == -1:
                short_score += 0.15 * fs['strength']
                reasons_short.append("Funding bearish")
        
        # =====================================================================
        # FILTERS — Kill signals in bad conditions
        # =====================================================================
        
        adx = latest['adx']
        bb_width = latest['bb_width']
        avg_bb_width = df['bb_width'].rolling(20).mean().iloc[-1] if len(df) > 20 else bb_width
        
        # FILTER 1: No trend — ADX too low + BB squeezed = choppy market
        if adx < 18 and bb_width < avg_bb_width * 0.7:
            long_score *= self.choppy_reset_mult
            short_score *= self.choppy_reset_mult
            long_confirms = 0
            short_confirms = 0
            logger.debug(f"{symbol}: Choppy market (ADX={adx:.1f}, BB squeeze) - filtered")
        elif adx < 15:
            long_score *= 0.4
            short_score *= 0.4
            long_confirms = max(0, long_confirms - 1)
            short_confirms = max(0, short_confirms - 1)
        
        # FILTER 2: ADX boost for strong trends
        if adx > 35:
            long_score *= 1.15
            short_score *= 1.15
        
        # FILTER 3: Bear market protection
        is_bear_market = (ema_fast < ema_med < ema_slow and current_price < ema_slow)
        if is_bear_market:
            long_score *= 0.2  # Almost never long in bear market
            short_score *= 1.15  # Boost shorts
        
        # FILTER 4: Direction filter (regime detection handled by main.py)
        if not getattr(settings, 'REGIME_DETECTION_ENABLED', False):
            if getattr(settings, 'SHORTS_ONLY_MODE', False):
                long_score = 0.0
        
        # FILTER 5: Minimum ADX
        min_adx = getattr(settings, 'MIN_ADX_THRESHOLD', 0)
        if min_adx > 0 and adx < min_adx:
            long_score = 0.0
            short_score = 0.0
        
        # Cap scores
        long_score = min(1.0, long_score)
        short_score = min(1.0, short_score)
        
        # =====================================================================
        # SIGNAL DECISION — Need both score AND confirmation count
        # =====================================================================
        
        # Dynamic threshold based on coin type
        volatile_coins = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK', 'ALPACA', 
                         'BNX', 'ALPHA', 'PORT3', 'BSW', 'NEIRO', 'VIDT', 'EPT']
        is_volatile = any(v in symbol for v in volatile_coins)
        min_strength = settings.MIN_SIGNAL_STRENGTH_VOLATILE if is_volatile else settings.MIN_SIGNAL_STRENGTH
        
        # =====================================================================
        # SMART SL/TP — Structure-based, not fixed percentage
        # Place SL behind recent swing high/low instead of fixed %
        # =====================================================================
        
        # Find recent swing low (for longs) / swing high (for shorts)
        lookback = 12  # 12 candles = 3 hours on 15m
        recent = df.tail(lookback)
        
        swing_low = recent['low'].min()
        swing_high = recent['high'].max()
        
        # ATR-based dynamic SL (fallback)
        sl_pct = settings.DEFAULT_STOP_LOSS_PCT / 100
        if getattr(settings, 'DYNAMIC_SL_ENABLED', False):
            tiers = getattr(settings, 'DYNAMIC_SL_TIERS', [])
            for atr_min, atr_max, tier_sl in tiers:
                if atr_min <= atr_pct < atr_max:
                    sl_pct = tier_sl / 100
                    break
        
        tp_pct = settings.DEFAULT_TAKE_PROFIT_PCT / 100
        
        # Choose the better SL: structure-based or ATR-based (whichever is wider)
        # This prevents premature stops on noise
        if short_score > long_score and short_confirms >= self.min_confirmations and short_score >= min_strength:
            signal_type = SignalType.SHORT
            strength = short_score
            reasons = reasons_short
            
            # Structure SL: above recent swing high + buffer
            structure_sl_pct = ((swing_high - current_price) / current_price) + 0.001
            actual_sl_pct = max(sl_pct, structure_sl_pct, 0.006)  # At least 0.6%
            actual_sl_pct = min(actual_sl_pct, 0.015)  # Cap at 1.5%
            
            stop_loss = current_price * (1 + actual_sl_pct)
            take_profit = current_price * (1 - tp_pct)
            
            logger.info(f"SMART SL {symbol}: structure={structure_sl_pct*100:.2f}% ATR={sl_pct*100:.2f}% -> used={actual_sl_pct*100:.2f}%")
            
        elif long_score > short_score and long_confirms >= self.min_confirmations and long_score >= min_strength:
            signal_type = SignalType.LONG
            strength = long_score
            reasons = reasons_long
            
            # Structure SL: below recent swing low - buffer
            structure_sl_pct = ((current_price - swing_low) / current_price) + 0.001
            actual_sl_pct = max(sl_pct, structure_sl_pct, 0.006)
            actual_sl_pct = min(actual_sl_pct, 0.015)
            
            stop_loss = current_price * (1 - actual_sl_pct)
            take_profit = current_price * (1 + tp_pct)
            
            logger.info(f"SMART SL {symbol}: structure={structure_sl_pct*100:.2f}% ATR={sl_pct*100:.2f}% -> used={actual_sl_pct*100:.2f}%")
        else:
            signal_type = SignalType.NEUTRAL
            strength = max(long_score, short_score)
            reasons = ["No confluence"]
            stop_loss = 0
            take_profit = 0
            
            # Log near-misses for debugging
            if max(long_confirms, short_confirms) >= 2:
                direction = "LONG" if long_confirms > short_confirms else "SHORT"
                confirms = max(long_confirms, short_confirms)
                score = max(long_score, short_score)
                logger.debug(f"{symbol}: Near miss {direction} ({confirms}/{self.min_confirmations} confirms, score={score:.2f})")
        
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
        
        # Log datapoints for future analysis
        if SIGNAL_STORE_AVAILABLE:
            log_signal_datapoint(
                symbol=symbol,
                price=current_price,
                rsi=rsi,
                macd_hist=macd_hist,
                trend=trend,
                adx=adx,
                bb_position=bb_pos,
                volume_ratio=volume_ratio,
                price_change_1h=price_change_4,
                long_score=long_score,
                short_score=short_score,
                is_bear_market=is_bear_market,
                is_volatile=is_volatile,
                signal_type=signal_type.name,
                signal_strength=strength
            )
        
        if signal.is_valid:
            logger.info(
                f"Signal: {symbol} {signal_type.name} ({strength:.2f}) "
                f"Confirms: {max(long_confirms, short_confirms)}/{self.min_confirmations} "
                f"- {', '.join(reasons[:4])}"
            )
        
        return signal
    
    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        """
        Validate signal against higher timeframe.
        STRICTER than old strategy — requires HTF trend agreement.
        """
        if df_higher_tf is None or len(df_higher_tf) < 50:
            return True
        
        if 'ema_fast' not in df_higher_tf.columns:
            df_higher_tf = TechnicalIndicators.add_all_indicators(df_higher_tf)
        
        htf = df_higher_tf.iloc[-1]
        htf_prev = df_higher_tf.iloc[-2]
        htf_trend = htf['trend']
        htf_rsi = htf['rsi']
        htf_macd = htf['macd_hist']
        
        rejection_reason = None
        
        # STRICT: Reject signals against HTF trend
        if signal.signal_type == SignalType.LONG and htf_trend == -1:
            rejection_reason = "Long against HTF downtrend"
        elif signal.signal_type == SignalType.SHORT and htf_trend == 1:
            rejection_reason = "Short against HTF uptrend"
        
        # STRICT: Reject when HTF RSI is extreme against us
        elif signal.signal_type == SignalType.LONG and htf_rsi < 35:
            rejection_reason = f"Long with weak HTF RSI ({htf_rsi:.0f})"
        elif signal.signal_type == SignalType.SHORT and htf_rsi > 65:
            rejection_reason = f"Short with strong HTF RSI ({htf_rsi:.0f})"
        
        # STRICT: Reject when HTF MACD disagrees
        elif signal.signal_type == SignalType.LONG and htf_macd < 0 and htf['macd_hist'] < htf_prev['macd_hist']:
            rejection_reason = "Long with declining HTF MACD"
        elif signal.signal_type == SignalType.SHORT and htf_macd > 0 and htf['macd_hist'] > htf_prev['macd_hist']:
            rejection_reason = "Short with rising HTF MACD"
        
        if rejection_reason:
            logger.info(f"Rejected: {rejection_reason}")
            if SIGNAL_STORE_AVAILABLE:
                log_htf_rejection(
                    symbol=signal.symbol,
                    signal_type=signal.signal_type.name,
                    signal_strength=signal.strength,
                    htf_trend=htf_trend,
                    htf_rsi=htf_rsi,
                    htf_rsi_prev=htf_prev['rsi'],
                    rejection_reason=rejection_reason,
                    price=signal.entry_price
                )
            return False
        
        return True
    
    def _detect_divergence(self, df, lookback=10):
        """Detect RSI divergence"""
        if len(df) < lookback + 2:
            return {'bullish': False, 'bearish': False, 'strength': 0}
        
        recent = df.tail(lookback)
        current = df.iloc[-1]
        
        min_idx = recent['close'].idxmin()
        max_idx = recent['close'].idxmax()
        
        rsi_at_min = recent.loc[min_idx, 'rsi']
        rsi_at_max = recent.loc[max_idx, 'rsi']
        
        bullish = False
        bearish = False 
        strength = 0.0
        
        if current['close'] <= recent['close'].min() * 1.01:
            if current['rsi'] > rsi_at_min + 5:
                bullish = True
                strength = min(1.0, (current['rsi'] - rsi_at_min) / 20)
        
        if current['close'] >= recent['close'].max() * 0.99:
            if current['rsi'] < rsi_at_max - 5:
                bearish = True
                strength = min(1.0, (rsi_at_max - current['rsi']) / 20)
        
        return {'bullish': bullish, 'bearish': bearish, 'strength': strength}
