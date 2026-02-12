"""
Trading Strategy Module - Multi-Factor Momentum Strategy
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Dict, List
import math
import pandas as pd

from config import settings
from indicators import TechnicalIndicators, FundingRateAnalyzer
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
    
    @property
    def is_valid(self) -> bool:
        # Use the dynamic threshold - volatile coins use 0.30, others use 0.50
        # The signal already passed the threshold check in analyze(), so just check it's not neutral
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
    """Multi-Factor Momentum Strategy - ACTIVE IN PRODUCTION"""
    
    STRATEGY_VERSION = "3.0.0"
    
    def __init__(self, exchange=None):
        self.exchange = exchange
        self.funding_analyzer = FundingRateAnalyzer()
        self.indicators = TechnicalIndicators()
        logger.info(f"Initialized {self.get_name()} v{self.STRATEGY_VERSION}")
    
    def get_name(self) -> str:
        return "Multi-Factor Momentum"
    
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
        
        volume_ratio = latest['volume_ratio'] if 'volume_ratio' in df.columns else 1.0
        price_change_1h = 0.0
        
        # MOMENTUM DETECTION - catches fast moves (4 x 15m = 1 hour)
        if len(df) >= 4:
            price_1h_ago = df.iloc[-4]['close']
            price_change_1h = ((latest['close'] - price_1h_ago) / price_1h_ago) * 100
            
            if abs(price_change_1h) > 3.0:
                if price_change_1h > 0:
                    long_score += 0.35
                    reasons_long.append(f"STRONG +{price_change_1h:.1f}%/1h")
                else:
                    short_score += 0.35
                    reasons_short.append(f"STRONG {price_change_1h:.1f}%/1h")
            elif abs(price_change_1h) > 1.5:
                if price_change_1h > 0:
                    long_score += 0.20
                    reasons_long.append(f"Mom +{price_change_1h:.1f}%/1h")
                else:
                    short_score += 0.20
                    reasons_short.append(f"Mom {price_change_1h:.1f}%/1h")
            elif abs(price_change_1h) > 0.5:
                if price_change_1h > 0:
                    long_score += 0.10
                else:
                    short_score += 0.10
        
        # Raw indicator values (debug level to reduce log noise)
        logger.debug(f"{symbol}: 1h_chg={price_change_1h:.2f}% trend={latest['trend']} rsi={latest['rsi']:.1f} vol={volume_ratio:.2f}")
        
        # TREND ANALYSIS (handles trend=0 for neutral/ranging market)
        trend = latest['trend']
        if trend == 1:  # Full uptrend: EMA9 > EMA21 > EMA50
            long_score += 0.25
            reasons_long.append("EMA bullish")
        elif trend == -1:  # Full downtrend: EMA9 < EMA21 < EMA50
            short_score += 0.25
            reasons_short.append("EMA bearish")
        # trend == 0 means neutral/ranging - no score added
        
        # Additional EMA alignment bonus (catches partial alignments)
        if latest['close'] > latest['ema_fast'] > latest['ema_medium']:
            long_score += 0.05
        elif latest['close'] < latest['ema_fast'] < latest['ema_medium']:
            short_score += 0.05
        
        # RSI
        rsi = latest['rsi']
        if rsi < settings.RSI_OVERSOLD:
            long_score += 0.15
            reasons_long.append(f"RSI {rsi:.0f}")
        elif rsi > settings.RSI_OVERBOUGHT:
            short_score += 0.15
            reasons_short.append(f"RSI {rsi:.0f}")
        elif 40 <= rsi <= 60:
            if trend == 1:
                long_score += 0.05
            elif trend == -1:
                short_score += 0.05
        
        if latest['close'] > prev['close'] and latest['rsi'] < prev['rsi']:
            short_score += 0.05
        elif latest['close'] < prev['close'] and latest['rsi'] > prev['rsi']:
            long_score += 0.05
        
        # MACD
        macd_hist = latest['macd_hist']
        prev_macd_hist = prev['macd_hist']
        if macd_hist > 0 and macd_hist > prev_macd_hist:
            long_score += 0.10
            reasons_long.append("MACD up")
        elif macd_hist < 0 and macd_hist < prev_macd_hist:
            short_score += 0.10
            reasons_short.append("MACD down")
        
        if prev['macd'] < prev['macd_signal'] and latest['macd'] > latest['macd_signal']:
            long_score += 0.10
            reasons_long.append("MACD cross")
        elif prev['macd'] > prev['macd_signal'] and latest['macd'] < latest['macd_signal']:
            short_score += 0.10
            reasons_short.append("MACD cross")
        
        # BOLLINGER BANDS
        bb_position = latest['bb_position']
        if bb_position < 0.1:
            long_score += 0.15
            reasons_long.append("Lower BB")
        elif bb_position > 0.9:
            short_score += 0.15
            reasons_short.append("Upper BB")
        
        bb_width = latest['bb_width']
        avg_bb_width = df['bb_width'].rolling(20).mean().iloc[-1]
        if bb_width < avg_bb_width * 0.7:
            if trend == 1:
                long_score += 0.05
            elif trend == -1:
                short_score += 0.05
        
        # VOLUME
        if volume_ratio >= settings.MIN_VOLUME_RATIO:
            if long_score > short_score:
                long_score += 0.10
            elif short_score > long_score:
                short_score += 0.10
        
        if latest['obv'] > latest['obv_ema']:
            long_score += 0.03
        else:
            short_score += 0.03
        
        # STOCHASTIC
        stoch_k = latest['stoch_k']
        stoch_d = latest['stoch_d']
        if stoch_k < 20 and stoch_k > stoch_d:
            long_score += 0.10
            reasons_long.append("Stoch oversold")
        elif stoch_k > 80 and stoch_k < stoch_d:
            short_score += 0.10
            reasons_short.append("Stoch overbought")
        
        # DIVERGENCE DETECTION (powerful reversal signals)
        divergence = self._detect_divergence(df)
        if divergence['bullish']:
            long_score += 0.25 * divergence['strength']
            reasons_long.append("Bullish divergence")
        if divergence['bearish']:
            short_score += 0.25 * divergence['strength']
            reasons_short.append("Bearish divergence")
        
        # FUNDING (increased weight from 0.10 to 0.20)
        if funding_rate is not None:
            fs = self.funding_analyzer.analyze_funding(symbol, funding_rate, predicted_funding or 0)
            if fs['signal'] == 1:
                long_score += 0.20 * fs['strength']
                reasons_long.append(fs['reasoning'])
            elif fs['signal'] == -1:
                short_score += 0.20 * fs['strength']
                reasons_short.append(fs['reasoning'])
        
        # MARKET REGIME (skip choppy markets)
        adx = latest['adx']
        bb_width = latest['bb_width']
        avg_bb_width = df['bb_width'].rolling(20).mean().iloc[-1] if len(df) > 20 else bb_width
        
        # Detect bear market using multiple EMAs
        is_bear_market = False
        if latest['ema_fast'] < latest['ema_medium'] < latest['ema_slow']:
            # Check if price is below all EMAs (strong bear)
            if latest['close'] < latest['ema_slow']:
                is_bear_market = True
        
        if adx < 20 and bb_width < avg_bb_width * 0.8:
            # Choppy/ranging - heavy penalty
            long_score *= 0.5
            short_score *= 0.5
        elif adx < 20:
            long_score *= 0.7
            short_score *= 0.7
        elif adx > 40:
            long_score *= 1.15
            short_score *= 1.15
        
        # BEAR MARKET PROTECTION: Penalize longs heavily in bear market
        if is_bear_market and getattr(settings, 'BEAR_MARKET_PROTECTION', True):
            long_score *= 0.3  # Heavy penalty for longs in bear market
            short_score *= 1.1  # Slight boost for shorts
            logger.debug(f"{symbol}: Bear market detected - long penalized")
        
        # FINAL SIGNAL
        long_score = min(1.0, long_score)
        short_score = min(1.0, short_score)
        
        atr = latest['atr']
        current_price = latest['close']
        
        # Validate ATR is valid (not NaN, not 0, not negative)
        if math.isnan(atr) or atr <= 0:
            logger.warning(f"{symbol}: Invalid ATR ({atr}), using default 1% of price")
            atr = current_price * 0.01  # Default to 1% of price
        
        # Dynamic threshold - lower for volatile coins
        volatile_coins = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK', 'ALPACA', 'BNX', 'ALPHA', 'PORT3', 'BSW', 'NEIRO', 'VIDT', 'TANSSI', 'EPT']
        is_volatile = any(v in symbol for v in volatile_coins)
        min_strength = settings.MIN_SIGNAL_STRENGTH_VOLATILE if is_volatile else settings.MIN_SIGNAL_STRENGTH
        
        # ========================================================================
        # RSI SAFETY FILTER - DISABLED (backtesting showed it hurt performance)
        # Original logic blocked valid reversal trades and reduced PnL by ~140%
        # ========================================================================
        
        # Final scores (debug level to reduce log noise)
        logger.debug(f"{symbol}: long={long_score:.2f} short={short_score:.2f} volatile={is_volatile} min={min_strength}")
        
        # ========================================================================
        # v3.0.0 DYNAMIC SL — ATR-tier based (M8 winner: $+617, PF 2.43)
        # Calm → tight SL, Volatile → wide SL (avoids premature stops)
        # ========================================================================
        atr_pct = (atr / current_price) * 100 if current_price > 0 else 1.0
        sl_pct = settings.DEFAULT_STOP_LOSS_PCT / 100  # Fallback: 0.8%
        
        if getattr(settings, 'DYNAMIC_SL_ENABLED', False):
            tiers = getattr(settings, 'DYNAMIC_SL_TIERS', [])
            for atr_min, atr_max, tier_sl in tiers:
                if atr_min <= atr_pct < atr_max:
                    sl_pct = tier_sl / 100
                    break
            logger.info(f"DYNAMIC SL {symbol}: ATR {atr_pct:.2f}% → SL {sl_pct*100:.1f}%")
        
        # Use configured TP from settings (NOT hardcoded 2x SL)
        tp_pct = settings.DEFAULT_TAKE_PROFIT_PCT / 100
        
        # Log SL/TP being used
        logger.debug(f"{symbol}: Using SL={sl_pct*100:.2f}% TP={tp_pct*100:.2f}%")
        
        # ========================================================================
        # DIRECTION FILTER — regime-aware or legacy shorts-only
        # Regime detector dynamically allows/blocks directions based on BTC macro
        # Falls back to SHORTS_ONLY_MODE if regime detection is disabled
        # ========================================================================
        if not getattr(settings, 'REGIME_DETECTION_ENABLED', False):
            # Legacy mode: hardcoded shorts only
            shorts_only = getattr(settings, 'SHORTS_ONLY_MODE', False)
            if shorts_only:
                long_score = 0.0  # Completely suppress long signals
        
        # ========================================================================
        # ADX MINIMUM FILTER - Skip trades when no trend (ADX < 20 = -342% PnL)
        # ========================================================================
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
            take_profit = current_price * (1 + tp_pct)
        elif short_score > long_score and short_score >= min_strength:
            signal_type = SignalType.SHORT
            strength = short_score
            reasons = reasons_short
            stop_loss = current_price * (1 + sl_pct)
            take_profit = current_price * (1 - tp_pct)
        else:
            signal_type = SignalType.NEUTRAL
            strength = max(long_score, short_score)
            reasons = ["No clear signal"]
            stop_loss = 0
            take_profit = 0
        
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
        
        # COMPREHENSIVE DATAPOINT LOGGING for retrospective analysis
        # Uses async queue - non-blocking, writes to SQLite in background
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
            logger.info(f"Signal: {symbol} {signal_type.name} ({strength:.2f}) - {', '.join(reasons[:3])}")
        
        return signal
    

    def _detect_divergence(self, df, lookback=10):
        """Detect RSI divergence - powerful reversal signal"""
        if len(df) < lookback + 2:
            return {'bullish': False, 'bearish': False, 'strength': 0}
        
        recent = df.tail(lookback)
        current = df.iloc[-1]
        
        # Find lowest/highest price in lookback
        min_idx = recent['close'].idxmin()
        max_idx = recent['close'].idxmax()
        
        rsi_at_min = recent.loc[min_idx, 'rsi']
        rsi_at_max = recent.loc[max_idx, 'rsi']
        
        bullish = False
        bearish = False
        strength = 0.0
        
        # Bullish: price near low but RSI higher than at the low
        if current['close'] <= recent['close'].min() * 1.01:
            if current['rsi'] > rsi_at_min + 5:
                bullish = True
                strength = min(1.0, (current['rsi'] - rsi_at_min) / 20)
        
        # Bearish: price near high but RSI lower than at the high  
        if current['close'] >= recent['close'].max() * 0.99:
            if current['rsi'] < rsi_at_max - 5:
                bearish = True
                strength = min(1.0, (rsi_at_max - current['rsi']) / 20)
        
        return {'bullish': bullish, 'bearish': bearish, 'strength': strength}

    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        """Validate signal against higher timeframe - logs rejection to async store"""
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
            # Log to async store for analysis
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
    """v5 momentum short-only strategy from the best-tested 69-day profile."""

    STRATEGY_VERSION = "5.0.0-live"

    def __init__(self, exchange=None):
        self.exchange = exchange
        self.indicators = TechnicalIndicators()
        logger.info(f"Initialized {self.get_name()} v{self.STRATEGY_VERSION}")

    def get_name(self) -> str:
        return "Momentum Short v5"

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

        if short_cond:
            ret_component = min(1.0, abs(ret12) / max(ret_threshold, 1e-9))
            vol_component = min(1.0, vol_z / max(vol_threshold, 1e-9))
            strength = min(1.0, 0.5 * ret_component + 0.5 * vol_component)
            signal_type = SignalType.SHORT
            reasons = [
                f"ret12 {ret12 * 100:.2f}% <= -{ret_threshold * 100:.2f}%",
                f"vol_z {vol_z:.2f} >= {vol_threshold:.2f}",
                "close < ema50",
            ]
            stop_loss = current_price + (sl_mult * atr)
            take_profit = current_price - (tp_mult * atr)
        else:
            signal_type = SignalType.NEUTRAL
            strength = 0.0
            reasons = ["No short signal"]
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
                f"Signal: {symbol} SHORT ({strength:.2f}) - "
                f"ret12={ret12 * 100:.2f}%, vol_z={vol_z:.2f}, ATR={atr/current_price*100:.2f}%"
            )

        return signal

    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        """v5 profile does not apply a higher-timeframe rejection gate."""
        return True


class VolatilityATRStrategy(BaseStrategy):
    """Regime-adaptive volatility strategy with ATR-based exits."""

    STRATEGY_VERSION = "1.0.0"

    def __init__(self, exchange=None):
        self.exchange = exchange
        self.indicators = TechnicalIndicators()
        logger.info(f"Initialized {self.get_name()} v{self.STRATEGY_VERSION}")

    def get_name(self) -> str:
        return "Volatility-ATR Adaptive"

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

        # Guard against incomplete warmup bars.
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

        trend_adx = float(getattr(settings, 'VOL_ATR_TREND_ADX', 25))
        meanrev_adx_max = float(getattr(settings, 'VOL_ATR_MEANREV_ADX_MAX', 18))

        # Trend regime: follow structure + momentum.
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

        # Mean-reversion regime: fade extremes only in low-trend tape.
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

        # Transitional regime: stay selective.
        else:
            if trend == 1 and macd_hist > 0 and rsi > 52:
                long_score += 0.42
                reasons_long.append("Transition long")
            elif trend == -1 and macd_hist < 0 and rsi < 48:
                short_score += 0.42
                reasons_short.append("Transition short")

        # 1h momentum confirmation from 15m bars.
        if len(df) >= 4:
            price_1h_ago = float(df.iloc[-4]['close'])
            if price_1h_ago > 0:
                chg_1h = ((current_price - price_1h_ago) / price_1h_ago) * 100
                if chg_1h > 0.8:
                    long_score += 0.08
                elif chg_1h < -0.8:
                    short_score += 0.08

        # Funding bias (lighter than MultiFactor).
        if funding_rate is not None and math.isfinite(funding_rate):
            if funding_rate >= settings.FUNDING_RATE_EXTREME_LONG:
                short_score += 0.08
                reasons_short.append("Extreme positive funding")
            elif funding_rate <= settings.FUNDING_RATE_EXTREME_SHORT:
                long_score += 0.08
                reasons_long.append("Extreme negative funding")

        long_score = min(1.0, long_score)
        short_score = min(1.0, short_score)

        # Direction filter compatibility with existing deployment controls.
        if not getattr(settings, 'REGIME_DETECTION_ENABLED', False):
            if getattr(settings, 'SHORTS_ONLY_MODE', False):
                long_score = 0.0

        min_adx = float(getattr(settings, 'MIN_ADX_THRESHOLD', 0))
        if min_adx > 0 and adx < min_adx:
            long_score = 0.0
            short_score = 0.0

        min_strength = float(getattr(settings, 'VOL_ATR_MIN_STRENGTH', 0.50))

        # ATR-based dynamic exits.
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
                f"Signal: {symbol} {signal_type.name} ({strength:.2f}) - "
                f"ADX={adx:.1f}, RSI={rsi:.1f}, ATR={atr/current_price*100:.2f}%"
            )

        return signal

    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        """Simple higher-timeframe alignment filter."""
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
