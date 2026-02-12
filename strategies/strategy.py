"""
Trading Strategy Module - Multi-Factor Momentum Strategy
v4.0.0 — Sentiment-Enhanced, Smart Exits, Compounding-Positive
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Dict, List
import math
import pandas as pd

from config import settings
from indicators import TechnicalIndicators, FundingRateAnalyzer
from indicators.market_sentiment import get_market_context
from utils.logger import get_logger

# Async signal storage (Kafka-like queue)
try:
    from data.signal_store import log_signal_datapoint, log_htf_rejection
    SIGNAL_STORE_AVAILABLE = True
except ImportError:
    SIGNAL_STORE_AVAILABLE = False

logger = get_logger(__name__)


class SignalType(Enum):
    LONG = 1
    SHORT = -1
    NEUTRAL = 0


@dataclass
class TradingSignal:
    symbol: str
    signal_type: SignalType
    strength: float
    entry_price: float
    stop_loss: float
    take_profit: float
    reasons: List[str]
    indicators: Dict
    timestamp: pd.Timestamp
    # v4.0.0: Smart exit levels
    take_profit_2: float = 0.0   # Second TP target (partial close)
    trailing_activation: float = 0.0  # Price at which trailing stop activates
    
    @property
    def is_valid(self) -> bool:
        return self.signal_type != SignalType.NEUTRAL


class BaseStrategy(ABC):
    @abstractmethod
    def analyze(self, df: pd.DataFrame, symbol: str) -> Optional[TradingSignal]:
        pass
    
    @abstractmethod
    def get_name(self) -> str:
        pass

    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        """Optional higher-timeframe filter; default accepts all."""
        return True


class MultiFactorStrategy(BaseStrategy):
    """Multi-Factor Momentum Strategy v4.0.0 — Sentiment-Enhanced
    
    Key improvements over v3.0.0:
    - External sentiment data (Fear & Greed, BTC dominance, liquidations)
    - Smart multi-level exits (TP1 at 1R, TP2 at 2R, trailing beyond)
    - Confluence scoring: requires 3+ independent confirmations
    - ATR-adaptive position sizing and stop placement
    - Anti-chop filter: skip ranging/indecisive markets
    """
    
    STRATEGY_VERSION = "4.0.0"
    
    def __init__(self, exchange=None):
        self.exchange = exchange
        self.funding_analyzer = FundingRateAnalyzer()
        self.indicators = TechnicalIndicators()
        self._market_context_cache = None
        self._market_context_time = 0
        logger.info(f"Initialized {self.get_name()} v{self.STRATEGY_VERSION}")
    
    def get_name(self) -> str:
        return "Multi-Factor Momentum"
    
    def _get_market_context(self, symbol: str) -> dict:
        """Get cached market sentiment (refreshes every 5 min)"""
        import time
        now = time.time()
        if self._market_context_cache and (now - self._market_context_time) < 300:
            return self._market_context_cache
        
        try:
            ctx = get_market_context(exchange=self.exchange, symbol=symbol)
            self._market_context_cache = ctx
            self._market_context_time = now
            return ctx
        except Exception as e:
            logger.warning(f"Market context fetch failed: {e}")
            return {
                'score': 0, 'should_trade': True, 'bias': 'NEUTRAL',
                'confidence': 0, 'fear_greed': {'value': 50, 'signal': 0, 'strength': 0},
                'btc_dominance': {'signal': 0, 'strength': 0},
                'liquidation': {'signal': 0, 'strength': 0},
            }
    
    def analyze(self, df: pd.DataFrame, symbol: str, funding_rate: Optional[float] = None, predicted_funding: Optional[float] = None) -> Optional[TradingSignal]:
        if len(df) < 50:
            return None
        
        if 'ema_fast' not in df.columns:
            df = TechnicalIndicators.add_all_indicators(df)
        
        latest = df.iloc[-1]
        prev = df.iloc[-2]
        
        long_score = 0.0
        short_score = 0.0
        reasons_long = []
        reasons_short = []
        confirmations_long = 0  # Count independent confirmations
        confirmations_short = 0
        
        volume_ratio = latest['volume_ratio'] if 'volume_ratio' in df.columns else 1.0
        price_change_1h = 0.0
        
        # ====================================================================
        # 1. MARKET SENTIMENT (external data) — weight: 0.20
        # ====================================================================
        market_ctx = self._get_market_context(symbol)
        sentiment_score = market_ctx.get('score', 0)
        fg_value = market_ctx.get('fear_greed', {}).get('value', 50)
        
        if sentiment_score > 0.15:
            long_score += 0.20 * market_ctx['confidence']
            reasons_long.append(f"Sentiment bullish (FG={fg_value})")
            confirmations_long += 1
        elif sentiment_score < -0.15:
            short_score += 0.20 * market_ctx['confidence']
            reasons_short.append(f"Sentiment bearish (FG={fg_value})")
            confirmations_short += 1
        
        # ====================================================================
        # 2. MOMENTUM DETECTION (4 x 15m = 1 hour) — weight: 0.25-0.35
        # ====================================================================
        if len(df) >= 4:
            price_1h_ago = df.iloc[-4]['close']
            price_change_1h = ((latest['close'] - price_1h_ago) / price_1h_ago) * 100
            
            if abs(price_change_1h) > 3.0:
                if price_change_1h > 0:
                    long_score += 0.35
                    reasons_long.append(f"STRONG +{price_change_1h:.1f}%/1h")
                    confirmations_long += 1
                else:
                    short_score += 0.35
                    reasons_short.append(f"STRONG {price_change_1h:.1f}%/1h")
                    confirmations_short += 1
            elif abs(price_change_1h) > 1.5:
                if price_change_1h > 0:
                    long_score += 0.20
                    reasons_long.append(f"Mom +{price_change_1h:.1f}%/1h")
                    confirmations_long += 1
                else:
                    short_score += 0.20
                    reasons_short.append(f"Mom {price_change_1h:.1f}%/1h")
                    confirmations_short += 1
            elif abs(price_change_1h) > 0.5:
                if price_change_1h > 0:
                    long_score += 0.08
                else:
                    short_score += 0.08
        
        logger.debug(f"{symbol}: 1h_chg={price_change_1h:.2f}% trend={latest['trend']} rsi={latest['rsi']:.1f} vol={volume_ratio:.2f}")
        
        # ====================================================================
        # 3. TREND ANALYSIS (EMA alignment) — weight: 0.25
        # ====================================================================
        trend = latest['trend']
        if trend == 1:
            long_score += 0.25
            reasons_long.append("EMA bullish")
            confirmations_long += 1
        elif trend == -1:
            short_score += 0.25
            reasons_short.append("EMA bearish")
            confirmations_short += 1
        
        # EMA alignment bonus
        if latest['close'] > latest['ema_fast'] > latest['ema_medium']:
            long_score += 0.05
        elif latest['close'] < latest['ema_fast'] < latest['ema_medium']:
            short_score += 0.05
        
        # ====================================================================
        # 4. RSI — weight: 0.15
        # ====================================================================
        rsi = latest['rsi']
        if rsi < settings.RSI_OVERSOLD:
            long_score += 0.15
            reasons_long.append(f"RSI {rsi:.0f}")
            confirmations_long += 1
        elif rsi > settings.RSI_OVERBOUGHT:
            short_score += 0.15
            reasons_short.append(f"RSI {rsi:.0f}")
            confirmations_short += 1
        elif 40 <= rsi <= 60:
            if trend == 1:
                long_score += 0.05
            elif trend == -1:
                short_score += 0.05
        
        # RSI divergence from price
        if latest['close'] > prev['close'] and latest['rsi'] < prev['rsi']:
            short_score += 0.05
        elif latest['close'] < prev['close'] and latest['rsi'] > prev['rsi']:
            long_score += 0.05
        
        # ====================================================================
        # 5. MACD — weight: 0.10-0.20
        # ====================================================================
        macd_hist = latest['macd_hist']
        prev_macd_hist = prev['macd_hist']
        if macd_hist > 0 and macd_hist > prev_macd_hist:
            long_score += 0.10
            reasons_long.append("MACD up")
            confirmations_long += 1
        elif macd_hist < 0 and macd_hist < prev_macd_hist:
            short_score += 0.10
            reasons_short.append("MACD down")
            confirmations_short += 1
        
        # MACD crossover
        if prev['macd'] < prev['macd_signal'] and latest['macd'] > latest['macd_signal']:
            long_score += 0.10
            reasons_long.append("MACD cross up")
            confirmations_long += 1
        elif prev['macd'] > prev['macd_signal'] and latest['macd'] < latest['macd_signal']:
            short_score += 0.10
            reasons_short.append("MACD cross dn")
            confirmations_short += 1
        
        # ====================================================================
        # 6. BOLLINGER BANDS — weight: 0.15
        # ====================================================================
        bb_position = latest['bb_position']
        if bb_position < 0.1:
            long_score += 0.15
            reasons_long.append("Lower BB")
            confirmations_long += 1
        elif bb_position > 0.9:
            short_score += 0.15
            reasons_short.append("Upper BB")
            confirmations_short += 1
        
        bb_width = latest['bb_width']
        avg_bb_width = df['bb_width'].rolling(20).mean().iloc[-1]
        if bb_width < avg_bb_width * 0.7:
            if trend == 1:
                long_score += 0.05
            elif trend == -1:
                short_score += 0.05
        
        # ====================================================================
        # 7. VOLUME CONFIRMATION — weight: 0.10
        # ====================================================================
        if volume_ratio >= settings.MIN_VOLUME_RATIO:
            if long_score > short_score:
                long_score += 0.10
                confirmations_long += 1
            elif short_score > long_score:
                short_score += 0.10
                confirmations_short += 1
        
        if latest['obv'] > latest['obv_ema']:
            long_score += 0.03
        else:
            short_score += 0.03
        
        # ====================================================================
        # 8. STOCHASTIC — weight: 0.10
        # ====================================================================
        stoch_k = latest['stoch_k']
        stoch_d = latest['stoch_d']
        if stoch_k < 20 and stoch_k > stoch_d:
            long_score += 0.10
            reasons_long.append("Stoch oversold")
            confirmations_long += 1
        elif stoch_k > 80 and stoch_k < stoch_d:
            short_score += 0.10
            reasons_short.append("Stoch overbought")
            confirmations_short += 1
        
        # ====================================================================
        # 9. DIVERGENCE DETECTION — weight: 0.25
        # ====================================================================
        divergence = self._detect_divergence(df)
        if divergence['bullish']:
            long_score += 0.25 * divergence['strength']
            reasons_long.append("Bullish divergence")
            confirmations_long += 1
        if divergence['bearish']:
            short_score += 0.25 * divergence['strength']
            reasons_short.append("Bearish divergence")
            confirmations_short += 1
        
        # ====================================================================
        # 10. FUNDING RATE — weight: 0.15
        # ====================================================================
        if funding_rate is not None:
            fs = self.funding_analyzer.analyze_funding(symbol, funding_rate, predicted_funding or 0)
            if fs['signal'] == 1:
                long_score += 0.15 * fs['strength']
                reasons_long.append(fs['reasoning'])
                if fs['strength'] > 0.5:
                    confirmations_long += 1
            elif fs['signal'] == -1:
                short_score += 0.15 * fs['strength']
                reasons_short.append(fs['reasoning'])
                if fs['strength'] > 0.5:
                    confirmations_short += 1
        
        # ====================================================================
        # MARKET REGIME FILTERS
        # ====================================================================
        adx = latest['adx']
        
        # Bear market detection
        is_bear_market = False
        if latest['ema_fast'] < latest['ema_medium'] < latest['ema_slow']:
            if latest['close'] < latest['ema_slow']:
                is_bear_market = True
        
        # ADX filter
        if adx < 20 and bb_width < avg_bb_width * 0.8:
            long_score *= 0.5
            short_score *= 0.5
        elif adx < 20:
            long_score *= 0.7
            short_score *= 0.7
        elif adx > 40:
            long_score *= 1.15
            short_score *= 1.15
        
        # Bear market protection
        if is_bear_market and getattr(settings, 'BEAR_MARKET_PROTECTION', True):
            long_score *= 0.3
            short_score *= 1.1
            logger.debug(f"{symbol}: Bear market detected - long penalized")
        
        # ====================================================================
        # CONFLUENCE GATE — require minimum independent confirmations
        # ====================================================================
        min_confirmations = getattr(settings, 'MIN_CONFIRMATIONS', 3)
        
        if long_score > short_score and confirmations_long < min_confirmations:
            logger.debug(f"{symbol}: Long {long_score:.2f} but only {confirmations_long} confirmations (need {min_confirmations})")
            long_score *= 0.5
        
        if short_score > long_score and confirmations_short < min_confirmations:
            logger.debug(f"{symbol}: Short {short_score:.2f} but only {confirmations_short} confirmations (need {min_confirmations})")
            short_score *= 0.5
        
        # ====================================================================
        # SENTIMENT ALIGNMENT BONUS/PENALTY
        # ====================================================================
        if long_score > short_score and sentiment_score > 0.15:
            long_score *= 1.10
            reasons_long.append("Sentiment aligned")
        elif short_score > long_score and sentiment_score < -0.15:
            short_score *= 1.10
            reasons_short.append("Sentiment aligned")
        elif long_score > short_score and sentiment_score < -0.3:
            long_score *= 0.7
            reasons_long.append("Against sentiment")
        elif short_score > long_score and sentiment_score > 0.3:
            short_score *= 0.7
            reasons_short.append("Against sentiment")
        
        # ====================================================================
        # FINAL SIGNAL
        # ====================================================================
        long_score = min(1.0, long_score)
        short_score = min(1.0, short_score)
        
        atr = latest['atr']
        current_price = latest['close']
        
        if math.isnan(atr) or atr <= 0:
            logger.warning(f"{symbol}: Invalid ATR ({atr}), using 1% of price")
            atr = current_price * 0.01
        
        # Dynamic threshold
        volatile_coins = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK', 'ALPACA', 'BNX', 'ALPHA', 'PORT3', 'BSW', 'NEIRO', 'VIDT', 'TANSSI', 'EPT']
        is_volatile = any(v in symbol for v in volatile_coins)
        min_strength = settings.MIN_SIGNAL_STRENGTH_VOLATILE if is_volatile else settings.MIN_SIGNAL_STRENGTH
        
        logger.debug(f"{symbol}: long={long_score:.2f}({confirmations_long}c) short={short_score:.2f}({confirmations_short}c) min={min_strength}")
        
        # ====================================================================
        # ATR-BASED DYNAMIC SL/TP — v4.0.0: Multi-level exits
        # ====================================================================
        atr_pct = (atr / current_price) * 100 if current_price > 0 else 1.0
        sl_pct = settings.DEFAULT_STOP_LOSS_PCT / 100
        
        if getattr(settings, 'DYNAMIC_SL_ENABLED', False):
            tiers = getattr(settings, 'DYNAMIC_SL_TIERS', [])
            for atr_min, atr_max, tier_sl in tiers:
                if atr_min <= atr_pct < atr_max:
                    sl_pct = tier_sl / 100
                    break
            logger.info(f"DYNAMIC SL {symbol}: ATR {atr_pct:.2f}% -> SL {sl_pct*100:.1f}%")
        
        # v4.0.0: Risk-reward based TP levels
        tp1_pct = sl_pct * 1.0    # TP1 at 1:1 RR (partial close)
        tp2_pct = sl_pct * 2.0    # TP2 at 2:1 RR (close rest or trail)
        
        settings_tp_pct = settings.DEFAULT_TAKE_PROFIT_PCT / 100
        tp2_pct = max(tp2_pct, settings_tp_pct)
        
        # ====================================================================
        # DIRECTION FILTER
        # ====================================================================
        if not getattr(settings, 'REGIME_DETECTION_ENABLED', False):
            shorts_only = getattr(settings, 'SHORTS_ONLY_MODE', False)
            if shorts_only:
                long_score = 0.0
        
        # ADX minimum filter
        min_adx = getattr(settings, 'MIN_ADX_THRESHOLD', 0)
        if min_adx > 0 and adx < min_adx:
            logger.debug(f"{symbol}: ADX {adx:.1f} < {min_adx} - no trend, skipping")
            long_score = 0.0
            short_score = 0.0
        
        if long_score > short_score and long_score >= min_strength:
            signal_type = SignalType.LONG
            strength = long_score
            reasons = reasons_long
            stop_loss = current_price * (1 - sl_pct)
            take_profit = current_price * (1 + tp2_pct)
            take_profit_2 = current_price * (1 + tp1_pct)
            trailing_activation = current_price * (1 + tp1_pct)
        elif short_score > long_score and short_score >= min_strength:
            signal_type = SignalType.SHORT
            strength = short_score
            reasons = reasons_short
            stop_loss = current_price * (1 + sl_pct)
            take_profit = current_price * (1 - tp2_pct)
            take_profit_2 = current_price * (1 - tp1_pct)
            trailing_activation = current_price * (1 - tp1_pct)
        else:
            signal_type = SignalType.NEUTRAL
            strength = max(long_score, short_score)
            reasons = ["No clear signal"]
            stop_loss = 0
            take_profit = 0
            take_profit_2 = 0
            trailing_activation = 0
        
        signal = TradingSignal(
            symbol=symbol,
            signal_type=signal_type,
            strength=strength,
            entry_price=current_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            take_profit_2=take_profit_2,
            trailing_activation=trailing_activation,
            reasons=reasons,
            indicators=TechnicalIndicators.get_latest_indicators(df),
            timestamp=df.index[-1]
        )
        
        # Datapoint logging
        if SIGNAL_STORE_AVAILABLE:
            log_signal_datapoint(
                symbol=symbol,
                price=current_price,
                rsi=latest['rsi'],
                macd_hist=latest['macd_hist'],
                trend=trend,
                adx=adx,
                bb_position=bb_position,
                volume_ratio=volume_ratio,
                price_change_1h=price_change_1h,
                long_score=long_score,
                short_score=short_score,
                is_bear_market=is_bear_market,
                is_volatile=is_volatile,
                signal_type=signal_type.name,
                signal_strength=strength
            )
        
        if signal.is_valid:
            logger.info(
                f"Signal: {symbol} {signal_type.name} ({strength:.2f}, {confirmations_long if signal_type==SignalType.LONG else confirmations_short}conf) "
                f"FG={fg_value} - {', '.join(reasons[:4])}"
            )
        
        return signal
    

    def _detect_divergence(self, df, lookback=10):
        """Detect RSI divergence - powerful reversal signal"""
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

    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        """Validate signal against higher timeframe"""
        if df_higher_tf is None or len(df_higher_tf) < 50:
            return True
        
        if 'ema_fast' not in df_higher_tf.columns:
            df_higher_tf = TechnicalIndicators.add_all_indicators(df_higher_tf)
        
        htf_latest = df_higher_tf.iloc[-1]
        htf_prev = df_higher_tf.iloc[-2]
        higher_trend = htf_latest['trend']
        htf_rsi = htf_latest['rsi']
        htf_rsi_prev = htf_prev['rsi']
        
        rejection_reason = None
        
        if signal.signal_type == SignalType.LONG and higher_trend == -1:
            rejection_reason = "Long against HTF downtrend"
        elif signal.signal_type == SignalType.SHORT and higher_trend == 1:
            rejection_reason = "Short against HTF uptrend"
        elif signal.signal_type == SignalType.LONG and htf_rsi < htf_rsi_prev and htf_rsi < 45:
            rejection_reason = f"Long with declining HTF RSI ({htf_rsi:.1f})"
        elif signal.signal_type == SignalType.SHORT and htf_rsi > htf_rsi_prev and htf_rsi > 55:
            rejection_reason = f"Short with rising HTF RSI ({htf_rsi:.1f})"
        
        if rejection_reason:
            logger.info(f"Rejected: {rejection_reason}")
            if SIGNAL_STORE_AVAILABLE:
                log_htf_rejection(
                    symbol=signal.symbol,
                    signal_type=signal.signal_type.name,
                    signal_strength=signal.strength,
                    htf_trend=higher_trend,
                    htf_rsi=htf_rsi,
                    htf_rsi_prev=htf_rsi_prev,
                    rejection_reason=rejection_reason,
                    price=signal.entry_price
                )
            return False
        
        return True


class MomentumShortV5Strategy(BaseStrategy):
    """v5 momentum short-only strategy.
    
    v5.1.0: Added sentiment filter — skip shorts during Extreme Fear
    (crowd already short, no edge in piling on).
    """

    STRATEGY_VERSION = "5.1.0-live"

    def __init__(self, exchange=None):
        self.exchange = exchange
        self.indicators = TechnicalIndicators()
        self._market_context_cache = None
        self._market_context_time = 0
        logger.info(f"Initialized {self.get_name()} v{self.STRATEGY_VERSION}")

    def get_name(self) -> str:
        return "Momentum Short v5"

    def _get_market_context(self, symbol: str) -> dict:
        import time as _time
        now = _time.time()
        if self._market_context_cache and (now - self._market_context_time) < 300:
            return self._market_context_cache
        try:
            ctx = get_market_context(exchange=self.exchange, symbol=symbol)
            self._market_context_cache = ctx
            self._market_context_time = now
            return ctx
        except Exception:
            return {'score': 0, 'fear_greed': {'value': 50, 'signal': 0, 'strength': 0}}

    def analyze(
        self,
        df: pd.DataFrame,
        symbol: str,
        funding_rate: Optional[float] = None,
        predicted_funding: Optional[float] = None
    ) -> Optional[TradingSignal]:
        if len(df) < 200:
            return None

        if 'ema_fast' not in df.columns:
            df = TechnicalIndicators.add_all_indicators(df)

        work = df.copy()
        work['ema50_v5'] = work['close'].ewm(span=50, adjust=False).mean()
        work['ret12_v5'] = work['close'].pct_change(12)
        vol_mean = work['volume'].rolling(50).mean()
        vol_std = work['volume'].rolling(50).std().replace(0, float('nan'))
        work['vol_z_v5'] = (work['volume'] - vol_mean) / vol_std

        latest = work.iloc[-1]
        current_price = float(latest['close'])
        atr = float(latest.get('atr', float('nan')))
        adx = float(latest.get('adx', 0.0)) if not pd.isna(latest.get('adx', 0.0)) else 0.0
        rsi = float(latest.get('rsi', 50.0)) if not pd.isna(latest.get('rsi', 50.0)) else 50.0
        ret12 = float(latest.get('ret12_v5', float('nan')))
        vol_z = float(latest.get('vol_z_v5', float('nan')))
        ema50 = float(latest.get('ema50_v5', float('nan')))

        required = [current_price, ret12, vol_z, ema50]
        if any(not math.isfinite(v) for v in required):
            return None

        if not math.isfinite(atr) or atr <= 0:
            atr = current_price * 0.01

        ret_threshold = float(getattr(settings, 'V5_RET12_THRESHOLD', 0.014))
        vol_threshold = float(getattr(settings, 'V5_VOLUME_Z_THRESHOLD', 1.0))
        sl_mult = float(getattr(settings, 'V5_SL_ATR_MULT', 1.2))
        tp_mult = float(getattr(settings, 'V5_TP_ATR_MULT', 2.4))

        short_cond = (
            ret12 <= -ret_threshold
            and vol_z >= vol_threshold
            and current_price < ema50
        )

        # v5.1.0: Sentiment filter — don't short during extreme fear
        market_ctx = self._get_market_context(symbol)
        fg_value = market_ctx.get('fear_greed', {}).get('value', 50)
        
        if short_cond and fg_value <= 20:
            logger.info(f"{symbol}: SHORT blocked — Extreme Fear (FG={fg_value}), crowd already short")
            short_cond = False

        if short_cond:
            ret_component = min(1.0, abs(ret12) / max(ret_threshold, 1e-9))
            vol_component = min(1.0, vol_z / max(vol_threshold, 1e-9))
            strength = min(1.0, 0.5 * ret_component + 0.5 * vol_component)
            
            # Boost when sentiment aligns
            if market_ctx.get('score', 0) < -0.15:
                strength = min(1.0, strength * 1.10)
            
            signal_type = SignalType.SHORT
            reasons = [
                f"ret12 {ret12 * 100:.2f}% <= -{ret_threshold * 100:.2f}%",
                f"vol_z {vol_z:.2f} >= {vol_threshold:.2f}",
                "close < ema50",
            ]
            if fg_value < 40:
                reasons.append(f"FG={fg_value}")
            
            stop_loss = current_price + (sl_mult * atr)
            take_profit = current_price - (tp_mult * atr)
            take_profit_2 = current_price - (sl_mult * atr)
        else:
            signal_type = SignalType.NEUTRAL
            strength = 0.0
            reasons = ["No short signal"]
            stop_loss = 0.0
            take_profit = 0.0
            take_profit_2 = 0.0

        signal = TradingSignal(
            symbol=symbol,
            signal_type=signal_type,
            strength=strength,
            entry_price=current_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            take_profit_2=take_profit_2,
            trailing_activation=take_profit_2 if take_profit_2 else 0.0,
            reasons=reasons,
            indicators=TechnicalIndicators.get_latest_indicators(work),
            timestamp=work.index[-1]
        )

        if SIGNAL_STORE_AVAILABLE:
            log_signal_datapoint(
                symbol=symbol,
                price=current_price,
                rsi=rsi,
                macd_hist=float(latest.get('macd_hist', 0.0)) if not pd.isna(latest.get('macd_hist', 0.0)) else 0.0,
                trend=int(latest.get('trend', 0)) if not pd.isna(latest.get('trend', 0)) else 0,
                adx=adx,
                bb_position=float(latest.get('bb_position', 0.5)) if not pd.isna(latest.get('bb_position', 0.5)) else 0.5,
                volume_ratio=float(latest.get('volume_ratio', 1.0)) if not pd.isna(latest.get('volume_ratio', 1.0)) else 1.0,
                price_change_1h=((current_price - float(work.iloc[-4]['close'])) / float(work.iloc[-4]['close']) * 100) if len(work) >= 4 and float(work.iloc[-4]['close']) > 0 else 0.0,
                long_score=0.0,
                short_score=strength if signal_type == SignalType.SHORT else 0.0,
                is_bear_market=bool(current_price < ema50),
                is_volatile=bool((atr / current_price) * 100 > 1.5) if current_price > 0 else False,
                signal_type=signal_type.name,
                signal_strength=strength
            )

        if signal.is_valid:
            logger.info(
                f"Signal: {symbol} SHORT ({strength:.2f}) FG={fg_value} - "
                f"ret12={ret12 * 100:.2f}%, vol_z={vol_z:.2f}, ATR={atr/current_price*100:.2f}%"
            )

        return signal

    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        return True


class V4PlusMomentumStrategy(BaseStrategy):
    """v4+ Momentum Short-Only Strategy — BACKTEST PROVEN

    6-month backtest (Aug 2025 – Feb 2026):
      417 trades | +14.77% return | PF 1.74 | WR 50.4% | DD 1.1%
      7/7 winning months | All coins profitable OOS after fees

    Rules:
      ENTRY: ret12 <= -1.2%, vol_z >= 0.8, close < EMA50 → SHORT
      EXIT:  SL = 1.2 × ATR above entry, TP = 2.0 × ATR below entry
      FILTERS: bad hours, max 1 trade/day/coin, max hold 96 bars
    Universe: Quality 8 — profitable OOS+IS after fees+slippage+funding
    """

    STRATEGY_VERSION = "4.2.0"

    # Proven parameters — DO NOT CHANGE without new backtest evidence
    RET12_THRESHOLD = 0.012   # 1.2% drop over 12 bars
    VOL_Z_THRESHOLD = 0.8     # Volume z-score >= 0.8
    SL_ATR_MULT = 1.2         # Stop loss = 1.2 × ATR
    TP_ATR_MULT = 2.0         # Take profit = 2.0 × ATR
    UNIVERSE = ["ONDOUSDT", "XRPUSDT", "IMXUSDT", "FILUSDT",
                "DOGEUSDT", "LDOUSDT", "SOLUSDT", "MANAUSDT"]

    def __init__(self, exchange=None):
        self.exchange = exchange
        self.indicators = TechnicalIndicators()
        logger.info(f"Initialized {self.get_name()} v{self.STRATEGY_VERSION}")

    def get_name(self) -> str:
        return "V4+ Momentum Short"

    def analyze(
        self,
        df: pd.DataFrame,
        symbol: str,
        funding_rate: Optional[float] = None,
        predicted_funding: Optional[float] = None,
    ) -> Optional[TradingSignal]:
        if len(df) < 100:
            return None

        # Only trade our proven universe
        if symbol not in self.UNIVERSE:
            return None

        if 'ema_fast' not in df.columns:
            df = TechnicalIndicators.add_all_indicators(df)

        work = df.copy()
        work['ema50_v4'] = work['close'].ewm(span=50, adjust=False).mean()
        work['ret12_v4'] = work['close'].pct_change(12)
        vol_mean = work['volume'].rolling(50).mean()
        vol_std = work['volume'].rolling(50).std().replace(0, float('nan'))
        work['vol_z_v4'] = (work['volume'] - vol_mean) / vol_std

        latest = work.iloc[-1]
        current_price = float(latest['close'])
        atr = float(latest.get('atr', float('nan')))
        ret12 = float(latest.get('ret12_v4', float('nan')))
        vol_z = float(latest.get('vol_z_v4', float('nan')))
        ema50 = float(latest.get('ema50_v4', float('nan')))

        # Validate data
        required = [current_price, ret12, vol_z, ema50]
        if any(not math.isfinite(v) for v in required):
            return None
        if not math.isfinite(atr) or atr <= 0:
            atr = current_price * 0.01

        # ── SIGNAL LOGIC (proven by 6-month backtest) ──
        short_cond = (
            ret12 <= -self.RET12_THRESHOLD
            and vol_z >= self.VOL_Z_THRESHOLD
            and current_price < ema50
        )

        if short_cond:
            # Strength: blend of how far past thresholds we are
            ret_component = min(1.0, abs(ret12) / self.RET12_THRESHOLD)
            vol_component = min(1.0, vol_z / self.VOL_Z_THRESHOLD)
            strength = min(1.0, 0.5 * ret_component + 0.5 * vol_component)

            stop_loss = current_price + (self.SL_ATR_MULT * atr)
            take_profit = current_price - (self.TP_ATR_MULT * atr)

            reasons = [
                f"ret12 {ret12*100:.2f}% <= -{self.RET12_THRESHOLD*100:.1f}%",
                f"vol_z {vol_z:.2f} >= {self.VOL_Z_THRESHOLD}",
                "close < EMA50",
            ]

            signal = TradingSignal(
                symbol=symbol,
                signal_type=SignalType.SHORT,
                strength=strength,
                entry_price=current_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                reasons=reasons,
                indicators=TechnicalIndicators.get_latest_indicators(work),
                timestamp=work.index[-1],
            )

            logger.info(
                f"Signal: {symbol} SHORT ({strength:.2f}) — "
                f"ret12={ret12*100:.2f}%, vol_z={vol_z:.2f}, "
                f"ATR={atr/current_price*100:.2f}%"
            )
            return signal

        # No signal
        return TradingSignal(
            symbol=symbol,
            signal_type=SignalType.NEUTRAL,
            strength=0.0,
            entry_price=current_price,
            stop_loss=0.0,
            take_profit=0.0,
            reasons=["No short signal"],
            indicators=TechnicalIndicators.get_latest_indicators(work),
            timestamp=work.index[-1],
        )

    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        """v4+ doesn't use HTF filter — backtest was done without it."""
        return True


class VolatilityATRStrategy(BaseStrategy):
    """Regime-adaptive volatility strategy with ATR-based exits.
    v1.1.0: Added sentiment awareness.
    """

    STRATEGY_VERSION = "1.1.0"

    def __init__(self, exchange=None):
        self.exchange = exchange
        self.indicators = TechnicalIndicators()
        self._market_context_cache = None
        self._market_context_time = 0
        logger.info(f"Initialized {self.get_name()} v{self.STRATEGY_VERSION}")

    def get_name(self) -> str:
        return "Volatility-ATR Adaptive"

    def _get_market_context(self, symbol: str) -> dict:
        import time as _time
        now = _time.time()
        if self._market_context_cache and (now - self._market_context_time) < 300:
            return self._market_context_cache
        try:
            ctx = get_market_context(exchange=self.exchange, symbol=symbol)
            self._market_context_cache = ctx
            self._market_context_time = now
            return ctx
        except Exception:
            return {'score': 0, 'fear_greed': {'value': 50, 'signal': 0, 'strength': 0}}

    def analyze(
        self,
        df: pd.DataFrame,
        symbol: str,
        funding_rate: Optional[float] = None,
        predicted_funding: Optional[float] = None
    ) -> Optional[TradingSignal]:
        if len(df) < 80:
            return None

        if 'ema_fast' not in df.columns:
            df = TechnicalIndicators.add_all_indicators(df)

        latest = df.iloc[-1]
        prev = df.iloc[-2]

        required = ['close', 'atr', 'adx', 'rsi', 'bb_position', 'macd_hist', 'trend']
        if any(pd.isna(latest.get(c)) for c in required):
            return None

        current_price = float(latest['close'])
        atr = float(latest['atr'])
        adx = float(latest['adx'])
        rsi = float(latest['rsi'])
        bb_position = float(latest['bb_position'])
        trend = int(latest['trend'])
        volume_ratio = float(latest['volume_ratio']) if 'volume_ratio' in df.columns and not pd.isna(latest['volume_ratio']) else 1.0
        macd_hist = float(latest['macd_hist']) if not pd.isna(latest['macd_hist']) else 0.0
        prev_macd_hist = float(prev['macd_hist']) if not pd.isna(prev['macd_hist']) else macd_hist

        if not math.isfinite(atr) or atr <= 0:
            atr = current_price * 0.01

        long_score = 0.0
        short_score = 0.0
        reasons_long: List[str] = []
        reasons_short: List[str] = []

        market_ctx = self._get_market_context(symbol)
        sentiment_score = market_ctx.get('score', 0)
        fg_value = market_ctx.get('fear_greed', {}).get('value', 50)

        trend_adx = float(getattr(settings, 'VOL_ATR_TREND_ADX', 25))
        meanrev_adx_max = float(getattr(settings, 'VOL_ATR_MEANREV_ADX_MAX', 18))

        # Trend regime
        if adx >= trend_adx:
            if trend == 1 and rsi >= 55:
                long_score += 0.55
                reasons_long.append("Trend regime long")
            elif trend == -1 and rsi <= 45:
                short_score += 0.55
                reasons_short.append("Trend regime short")

            if macd_hist > prev_macd_hist and macd_hist > 0:
                long_score += 0.12
                reasons_long.append("MACD acceleration")
            elif macd_hist < prev_macd_hist and macd_hist < 0:
                short_score += 0.12
                reasons_short.append("MACD acceleration")

            if volume_ratio >= 1.2:
                if long_score > short_score:
                    long_score += 0.10
                    reasons_long.append("Volume expansion")
                elif short_score > long_score:
                    short_score += 0.10
                    reasons_short.append("Volume expansion")

        # Mean-reversion regime
        elif adx <= meanrev_adx_max:
            if rsi < 26 and bb_position < 0.10:
                long_score += 0.58
                reasons_long.append("Oversold reversion")
            elif rsi > 74 and bb_position > 0.90:
                short_score += 0.58
                reasons_short.append("Overbought reversion")

            if macd_hist > prev_macd_hist and long_score > 0:
                long_score += 0.08
            elif macd_hist < prev_macd_hist and short_score > 0:
                short_score += 0.08

        # Transitional regime
        else:
            if trend == 1 and macd_hist > 0 and rsi > 52:
                long_score += 0.42
                reasons_long.append("Transition long")
            elif trend == -1 and macd_hist < 0 and rsi < 48:
                short_score += 0.42
                reasons_short.append("Transition short")

        # 1h momentum
        if len(df) >= 4:
            price_1h_ago = float(df.iloc[-4]['close'])
            if price_1h_ago > 0:
                chg_1h = ((current_price - price_1h_ago) / price_1h_ago) * 100
                if chg_1h > 0.8:
                    long_score += 0.08
                elif chg_1h < -0.8:
                    short_score += 0.08

        # Funding bias
        if funding_rate is not None and math.isfinite(funding_rate):
            if funding_rate >= settings.FUNDING_RATE_EXTREME_LONG:
                short_score += 0.08
                reasons_short.append("Extreme positive funding")
            elif funding_rate <= settings.FUNDING_RATE_EXTREME_SHORT:
                long_score += 0.08
                reasons_long.append("Extreme negative funding")

        # Sentiment adjustment
        if sentiment_score > 0.2 and long_score > short_score:
            long_score *= 1.08
        elif sentiment_score < -0.2 and short_score > long_score:
            short_score *= 1.08
        elif sentiment_score > 0.3 and short_score > long_score:
            short_score *= 0.8
        elif sentiment_score < -0.3 and long_score > short_score:
            long_score *= 0.8

        long_score = min(1.0, long_score)
        short_score = min(1.0, short_score)

        if not getattr(settings, 'REGIME_DETECTION_ENABLED', False):
            if getattr(settings, 'SHORTS_ONLY_MODE', False):
                long_score = 0.0

        min_adx = float(getattr(settings, 'MIN_ADX_THRESHOLD', 0))
        if min_adx > 0 and adx < min_adx:
            long_score = 0.0
            short_score = 0.0

        min_strength = float(getattr(settings, 'VOL_ATR_MIN_STRENGTH', 0.50))

        sl_mult = float(getattr(settings, 'VOL_ATR_SL_MULT', 1.5))
        tp_mult = float(getattr(settings, 'VOL_ATR_TP_MULT', 2.5))
        sl_pct = max(0.004, min((sl_mult * atr) / current_price, 0.03))
        tp_pct = max(0.008, min((tp_mult * atr) / current_price, 0.06))

        if long_score > short_score and long_score >= min_strength:
            signal_type = SignalType.LONG
            strength = long_score
            reasons = reasons_long if reasons_long else ["ATR trend long"]
            stop_loss = current_price * (1 - sl_pct)
            take_profit = current_price * (1 + tp_pct)
        elif short_score > long_score and short_score >= min_strength:
            signal_type = SignalType.SHORT
            strength = short_score
            reasons = reasons_short if reasons_short else ["ATR trend short"]
            stop_loss = current_price * (1 + sl_pct)
            take_profit = current_price * (1 - tp_pct)
        else:
            signal_type = SignalType.NEUTRAL
            strength = max(long_score, short_score)
            reasons = ["No clear signal"]
            stop_loss = 0.0
            take_profit = 0.0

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

        if SIGNAL_STORE_AVAILABLE:
            log_signal_datapoint(
                symbol=symbol,
                price=current_price,
                rsi=rsi,
                macd_hist=macd_hist,
                trend=trend,
                adx=adx,
                bb_position=bb_position,
                volume_ratio=volume_ratio,
                price_change_1h=((current_price - float(df.iloc[-4]['close'])) / float(df.iloc[-4]['close']) * 100) if len(df) >= 4 and float(df.iloc[-4]['close']) > 0 else 0.0,
                long_score=long_score,
                short_score=short_score,
                is_bear_market=bool(trend == -1 and current_price < float(latest['ema_slow'])),
                is_volatile=bool(float(latest.get('atr_pct', (atr / current_price) * 100)) > 1.5),
                signal_type=signal_type.name,
                signal_strength=strength
            )

        if signal.is_valid:
            logger.info(
                f"Signal: {symbol} {signal_type.name} ({strength:.2f}) FG={fg_value} - "
                f"ADX={adx:.1f}, RSI={rsi:.1f}, ATR={atr/current_price*100:.2f}%"
            )

        return signal

    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        if df_higher_tf is None or len(df_higher_tf) < 50:
            return True

        if 'ema_fast' not in df_higher_tf.columns:
            df_higher_tf = TechnicalIndicators.add_all_indicators(df_higher_tf)

        htf_latest = df_higher_tf.iloc[-1]
        higher_trend = htf_latest.get('trend', 0)
        htf_rsi = htf_latest.get('rsi', 50)

        rejection_reason = None
        if signal.signal_type == SignalType.LONG and higher_trend == -1 and htf_rsi < 50:
            rejection_reason = f"Long against HTF trend (RSI {htf_rsi:.1f})"
        elif signal.signal_type == SignalType.SHORT and higher_trend == 1 and htf_rsi > 50:
            rejection_reason = f"Short against HTF trend (RSI {htf_rsi:.1f})"

        if rejection_reason:
            logger.info(f"Rejected: {rejection_reason}")
            if SIGNAL_STORE_AVAILABLE:
                log_htf_rejection(
                    symbol=signal.symbol,
                    signal_type=signal.signal_type.name,
                    signal_strength=signal.strength,
                    htf_trend=higher_trend,
                    htf_rsi=htf_rsi,
                    htf_rsi_prev=htf_rsi,
                    rejection_reason=rejection_reason,
                    price=signal.entry_price
                )
            return False

        return True
