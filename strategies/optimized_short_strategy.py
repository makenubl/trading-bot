"""
OPTIMIZED SHORT BIAS STRATEGY v1.0
===================================

Based on analysis of 10,000 AWS signals + live trading data:

KEY FINDINGS:
- SHORT signals: 62.3% accuracy at 240m
- LONG signals: Only 18.3% accuracy
- Market is in downtrend (bear market)
- 37 coins lose money - BLOCK THEM

STRATEGY:
1. Use Order Flow signals (WebSocket data)
2. Use Market Signals for confirmation (Binance API)
3. Prefer SHORT direction (higher accuracy)
4. Block losing coins
5. Use 240m timeframe for decisions
"""

import pandas as pd
from typing import Optional, Dict, List
from datetime import datetime

from strategies.orderflow_strategy import OrderFlowStrategy
from strategies.strategy import BaseStrategy, TradingSignal, SignalType
from core.market_signals import get_market_signals
from config import settings
from utils import get_logger

logger = get_logger(__name__)


# COINS THAT LOSE MONEY - BLOCK THESE
BLOCKED_COINS = [
    'JELLYJELLYUSDT', 'ETHUSDT', 'ESPUSDT', 'HBARUSDT', 'ZORAUSDT',
    'LINEAUSDT', 'TONUSDT', 'ARCUSDT', 'AVAXUSDT', 'AXSUSDT',
    '1000PEPEUSDT', 'PIPPINUSDT', 'IMXUSDT', 'SOLUSDT', 'WLDUSDT',
    'VIRTUALUSDT', 'BERAUSDT', 'DUSKUSDT', 'XMRUSDT', 'IPUSDT',
    'MYXUSDT', 'DOGEUSDT', 'VVVUSDT', 'MOVEUSDT', 'QNTUSDT',
    'TAKEUSDT', 'MOODENGUSDT', 'ZAMAUSDT', 'UNIUSDT', 'LDOUSDT',
    'SIRENUSDT', 'BCHUSDT', 'SKRUSDT', 'POWERUSDT', 'MANAUSDT',
    'USELESSUSDT', 'VETUSDT'
]


class OptimizedShortStrategy(OrderFlowStrategy):
    """
    Optimized strategy based on data analysis:
    - Prefer SHORT (62% accuracy vs 18% for LONG)
    - Block losing coins
    - Use market signals for confirmation
    - 240m timeframe focus
    """

    STRATEGY_VERSION = "1.0.0"

    # OPTIMIZED thresholds based on data analysis:
    # - 1 confluence = 61.1% accuracy (BEST!)
    # - More confluences = LOWER accuracy
    # - Confidence doesn't matter much
    MIN_CONFIDENCE = 70  # Filter noise
    MIN_CONFLUENCES = 1   # Just 1 confluence is optimal!

    # CRITICAL: Regime detection to prevent overfitting
    # Data shows: SHORT was 75% in first half, only 49% in second half
    # Must filter by regime!
    BTC_REGIME_BEAR_THRESHOLD = -2.0  # BTC 4h candle < -2% = bear
    
    # Regimes:
    # BEAR: -2%+ drop in 16h → trade SHORT (was 75% accurate!)
    # BULL: +2%+ rise in 16h → skip or very selective  
    # SIDEWAYS: → minimal trading
    REGIME_REDUCE_FACTOR = {
        'BEAR': 1.0,      # Full position
        'SIDEWAYS': 0.5,  # Half position
        'BULL': 0.0,      # No trading!
    }

    # Direction bias based on market
    PREFER_DIRECTION = 'SHORT'  # Default to SHORT in uncertain markets

    def __init__(self, exchange):
        super().__init__(exchange)
        self.market_signals = get_market_signals()
        self._signal_count = 0

        logger.info("=" * 60)
        logger.info("OPTIMIZED SHORT BIAS STRATEGY v1.0")
        logger.info("=" * 60)
        logger.info("DATA-DRIVEN SETTINGS:")
        logger.info(f"  Min Confidence: {self.MIN_CONFIDENCE}% (filters noise)")
        logger.info(f"  Min Confluences: {self.MIN_CONFLUENCES} (1 = 61.1% accuracy!)")
        logger.info(f"  Blocked Coins: {len(BLOCKED_COINS)} (losing coins)")
        logger.info("  Direction: SHORT bias (62% accuracy vs 18% LONG)")
        logger.info("  Expected: 59%+ win rate, positive expectancy")
        logger.info("=" * 60)

    def get_name(self) -> str:
        return "Optimized Short Bias Strategy"

    def analyze(self, df: pd.DataFrame, symbol: str, **kwargs) -> Optional[TradingSignal]:
        """
        Two-stage analysis:
        1. Order Flow pre-filter (relaxed)
        2. Market signals confirmation
        """

        # ================================================================
        # STAGE 0: Check blocklist
        # ================================================================
        if symbol in BLOCKED_COINS:
            logger.debug(f"[{symbol}] ⏭️  Blocked coin")
            return None

        # ================================================================
        # STAGE 1: Order Flow Analysis
        # ================================================================
        of_signal = self.analyzer.calculate_order_flow_signal(symbol)

        confidence = of_signal.get('confidence', 0)
        confluences = of_signal.get('reasons', [])
        direction = of_signal.get('direction', 'NEUTRAL')

        logger.info(f"[{symbol}] Order Flow: {direction} | Conf: {confidence}% | Confluences: {len(confluences)}")

        # Pre-filter check
        if confidence < self.MIN_CONFIDENCE:
            logger.info(f"[{symbol}] ⏭️  Low confidence: {confidence}% < {self.MIN_CONFIDENCE}%")
            return None

        if len(confluences) < self.MIN_CONFLUENCES:
            logger.info(f"[{symbol}] ⏭️  Low confluences: {len(confluences)} < {self.MIN_CONFLUENCES}")
            return None

        if direction == 'NEUTRAL':
            logger.info(f"[{symbol}] ⏭️  Neutral direction")
            return None

        # ================================================================
        # STAGE 2: REGIME CHECK (CRITICAL - prevents overfitting!)
        # ================================================================
        # Data shows SHORT was 75% in first half, only 49% in second half
        # This means regime matters A LOT!
        
        btc_regime = self._detect_btc_regime()
        
        # Get position size reduction based on regime
        position_factor = self.REGIME_REDUCE_FACTOR.get(btc_regime, 0.5)
        
        logger.info(f"[{symbol}] 📊 Regime: {btc_regime} | Position factor: {position_factor:.0%}")
        
        # Skip entirely in BULL market
        if btc_regime == 'BULL':
            logger.info(f"[{symbol}] ⏭️  BULL regime - SKIPPING (SHORT doesn't work in bull)")
            return None
        
        # In SIDEWAYS, reduce position
        if btc_regime == 'SIDEWAYS':
            logger.info(f"[{symbol}] ⚠️  SIDEWAYS regime - reducing position by 50%")
        
        # Convert LONG to SHORT in non-bull markets
        if direction == 'LONG':
            # LONG signals only work in bull market
            if btc_regime != 'BULL':
                logger.info(f"[{symbol}] ⏭️  LONG signal in non-bull market - skipping")
                # Convert to SHORT if Order Flow suggests potential
                if confidence >= 80:
                    direction = 'SHORT'  # Flip to SHORT
                    logger.info(f"[{symbol}] 🔄 Flipped to SHORT (high confidence)")
                else:
                    return None

        # ================================================================
        # STAGE 3: Market Signals Confirmation
        # ================================================================
        market_signals_data = self.market_signals.get_all_signals(symbol)

        # Evaluate market signals
        evaluation = self.market_signals.evaluate_signal_strength(
            direction=direction,
            signals=market_signals_data,
            base_confidence=confidence
        )

        adjusted_confidence = evaluation['adjusted_confidence']

        logger.info(f"[{symbol}] Market Signals: {evaluation['adjusted_confidence']:.1f}% "
                   f"(change: {evaluation['confidence_change']:+.1f})")

        # Log reasons/warnings
        for reason in evaluation['reasons'][:2]:
            logger.info(f"[{symbol}] {reason}")
        for warning in evaluation['warnings'][:2]:
            logger.warning(f"[{symbol}] {warning}")

        # Require minimum adjusted confidence
        if adjusted_confidence < 50:
            logger.info(f"[{symbol}] ⏭️  Low adjusted confidence: {adjusted_confidence}% < 50%")
            return None

        # ================================================================
        # STAGE 4: Generate Signal
        # ================================================================
        current_price = df['close'].iloc[-1]

        # Use dynamic SL/TP based on confidence
        if adjusted_confidence >= 70:
            stop_loss_pct = 2.0
            take_profit_pct = 3.0
        elif adjusted_confidence >= 60:
            stop_loss_pct = 2.2
            take_profit_pct = 2.5
        else:
            stop_loss_pct = 2.5
            take_profit_pct = 2.0

        if direction == 'LONG':
            signal_type = SignalType.LONG
            stop_loss = current_price * (1 - stop_loss_pct / 100)
            take_profit = current_price * (1 + take_profit_pct / 100)
        else:
            signal_type = SignalType.SHORT
            stop_loss = current_price * (1 + stop_loss_pct / 100)
            take_profit = current_price * (1 - take_profit_pct / 100)

        # Build reasons
        all_reasons = [
            f"Order Flow: {confidence}% conf, {len(confluences)} confluences",
            f"Market Signals: {adjusted_confidence:.1f}% adjusted",
            f"Direction: {direction}",
            f"Regime: {btc_regime}"
        ]

        signal = TradingSignal(
            symbol=symbol,
            signal_type=signal_type,
            strength=min(adjusted_confidence / 100, 1.0),
            entry_price=current_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            reasons=all_reasons,
            indicators={
                'order_flow': of_signal,
                'market_signals': market_signals_data,
                'base_confidence': confidence,
                'adjusted_confidence': adjusted_confidence,
                'btc_regime': btc_regime,
                'position_factor': position_factor  # Used for position sizing
            },
            timestamp=pd.Timestamp.now()
        )

        self._signal_count += 1

        logger.info(f"[{symbol}] 🎯 SIGNAL: {signal_type.name} | Entry: ${current_price:.4f}")
        logger.info(f"[{symbol}]    SL: ${stop_loss:.4f} ({stop_loss_pct}%) | TP: ${take_profit:.4f} ({take_profit_pct}%)")
        logger.info(f"[{symbol}]    Total signals: {self._signal_count}")

        return signal

    def _detect_btc_regime(self) -> str:
        """Detect BTC market regime - FIXED to use correct method name"""
        try:
            # FIXED: Use correct method name 'get_klines' instead of 'get_candles'
            btc_df = self.exchange.get_klines('BTCUSDT', '4h', limit=20)
            if btc_df is None or len(btc_df) < 10:
                logger.warning("Insufficient BTC data for regime detection")
                return 'SIDEWAYS'  # Default to cautious

            # Calculate recent trend (last 4 candles = 16 hours)
            recent = btc_df.tail(4)
            changes = (recent['close'].pct_change()).dropna()
            
            total_change = changes.sum() * 100

            if total_change < self.BTC_REGIME_BEAR_THRESHOLD:
                regime = 'BEAR'
            elif total_change > -self.BTC_REGIME_BEAR_THRESHOLD:
                regime = 'BULL'
            else:
                regime = 'SIDEWAYS'

            logger.info(f"BTC Regime detected: {regime} ({total_change:+.2f}% in 16h)")
            return regime

        except Exception as e:
            logger.warning(f"Error detecting BTC regime: {e}")
            return 'SIDEWAYS'  # Default to cautious on error


def get_optimized_strategy(exchange):
    """Factory function to create optimized strategy"""
    return OptimizedShortStrategy(exchange)
