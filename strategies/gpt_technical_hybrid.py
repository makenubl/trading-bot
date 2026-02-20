"""
GPT + Technical Indicators Hybrid Strategy
==========================================

Simpler approach without WebSocket dependencies:
1. Technical Indicators pre-filter (relaxed criteria)
2. GPT makes final decision
3. Execute only if GPT confirms

Target: 85-90%+ Win Rate
Cost: ~$0.10-0.20/day (5-10 GPT calls vs 100+)
"""

from typing import Dict, List, Optional
from datetime import datetime
import pandas as pd
from openai import OpenAI

from strategies.strategy import BaseStrategy, TradingSignal, SignalType
from indicators import TechnicalIndicators
from config import settings
from utils import get_logger

logger = get_logger(__name__)


class GPTTechnicalHybrid(BaseStrategy):
    """
    Hybrid strategy: Technical indicators pre-filter + GPT confirmation

    Stage 1: Fast technical analysis (RSI, trend, volume, momentum)
    Stage 2: GPT reviews setup and makes final decision
    """

    STRATEGY_VERSION = "1.0.0"

    # RELAXED thresholds for pre-filter
    MIN_SIGNAL_STRENGTH = 0.45  # 45% (relaxed to catch more setups for GPT review)

    # GPT configuration
    GPT_MODEL = "gpt-4o"
    GPT_MAX_TOKENS = 500
    GPT_TEMPERATURE = 0.3

    def __init__(self, exchange):
        self.exchange = exchange
        self.indicators = TechnicalIndicators()
        self._client: Optional[OpenAI] = None
        self._gpt_call_count = 0
        self._gpt_confirmations = 0
        self._gpt_rejections = 0

        logger.info("=" * 60)
        logger.info("GPT + Technical Indicators Hybrid Strategy v1.0 Initialized")
        logger.info(f"Stage 1: Technical pre-filter ({self.MIN_SIGNAL_STRENGTH:.0%}+ strength)")
        logger.info("Stage 2: GPT final decision")
        logger.info("Target: 85-90%+ Win Rate")
        logger.info("=" * 60)

    @property
    def client(self) -> OpenAI:
        """Lazy-load OpenAI client"""
        if self._client is None:
            api_key = getattr(settings, 'OPENAI_API_KEY', None)
            if not api_key:
                raise ValueError("OPENAI_API_KEY not found in settings")
            self._client = OpenAI(api_key=api_key)
        return self._client

    def get_name(self) -> str:
        return "GPT + Technical Indicators Hybrid"

    def analyze(self, df: pd.DataFrame, symbol: str, **kwargs) -> Optional[TradingSignal]:
        """
        Two-stage analysis:
        1. Technical indicators pre-filter
        2. GPT confirmation
        """

        # ================================================================
        # STAGE 1: Technical Indicators Pre-Filter
        # ================================================================

        logger.info(f"[{symbol}] Stage 1: Technical Analysis...")

        latest = df.iloc[-1]
        rsi = latest.get('rsi', 50)
        ema_fast = latest.get('ema_fast', latest['close'])
        ema_medium = latest.get('ema_medium', latest['close'])
        ema_slow = latest.get('ema_slow', latest['close'])
        volume_ratio = latest.get('volume_ratio', 1.0)
        atr_pct = latest.get('atr_pct', 0)
        price = latest['close']

        # Determine direction and strength
        signals = []

        # RSI signals
        if rsi < 30:
            signals.append(('LONG', 0.2, 'RSI oversold'))
        elif rsi > 70:
            signals.append(('SHORT', 0.2, 'RSI overbought'))

        # Trend signals (EMA fast > medium > slow = strong trend)
        if price > ema_fast > ema_medium:
            signals.append(('LONG', 0.28, 'EMA bullish alignment (fast>med)'))
        elif price < ema_fast < ema_medium:
            signals.append(('SHORT', 0.28, 'EMA bearish alignment (fast<med)'))

        # Additional trend confirmation with slow EMA
        if ema_fast > ema_medium > ema_slow:
            signals.append(('LONG', 0.20, 'Full EMA bullish stack'))
        elif ema_fast < ema_medium < ema_slow:
            signals.append(('SHORT', 0.20, 'Full EMA bearish stack'))

        # Volume confirmation
        if volume_ratio > 1.5:
            if signals and signals[-1][0] == 'LONG':
                signals.append(('LONG', 0.15, 'High volume confirmation'))
            elif signals and signals[-1][0] == 'SHORT':
                signals.append(('SHORT', 0.15, 'High volume confirmation'))

        # Momentum (price change)
        if len(df) >= 20:
            price_change = (df['close'].iloc[-1] - df['close'].iloc[-20]) / df['close'].iloc[-20]
            if price_change < -0.05:  # -5%+ drop
                signals.append(('SHORT', 0.2, f'Strong downward momentum ({price_change:.1%})'))
            elif price_change > 0.05:  # +5%+ rise
                signals.append(('LONG', 0.2, f'Strong upward momentum ({price_change:.1%})'))

        # Aggregate signals
        long_strength = sum(s[1] for s in signals if s[0] == 'LONG')
        short_strength = sum(s[1] for s in signals if s[0] == 'SHORT')

        if long_strength > short_strength:
            direction = 'LONG'
            strength = long_strength
            reasons = [s[2] for s in signals if s[0] == 'LONG']
        elif short_strength > long_strength:
            direction = 'SHORT'
            strength = short_strength
            reasons = [s[2] for s in signals if s[0] == 'SHORT']
        else:
            direction = 'NEUTRAL'
            strength = 0
            reasons = []

        logger.info(f"[{symbol}] Technical: {direction} | Strength: {strength:.1%} | Signals: {len(reasons)}")

        # Pre-filter check (RELAXED)
        if strength < self.MIN_SIGNAL_STRENGTH:
            logger.info(f"[{symbol}] ⏭️  Pre-filter: Strength {strength:.1%} < {self.MIN_SIGNAL_STRENGTH:.0%}")
            return None

        if direction == 'NEUTRAL':
            logger.info(f"[{symbol}] ⏭️  Pre-filter: No clear direction")
            return None

        if len(reasons) < 2:
            logger.info(f"[{symbol}] ⏭️  Pre-filter: Only {len(reasons)} signals (need 2+)")
            return None

        logger.info(f"[{symbol}] ✅ Pre-filter PASSED → Sending to GPT for confirmation")

        # ================================================================
        # STAGE 2: GPT Confirmation
        # ================================================================

        logger.info(f"[{symbol}] Stage 2: GPT Analysis...")

        # Build context for GPT
        gpt_decision = self._get_gpt_confirmation(
            symbol, direction, strength, reasons, df
        )

        self._gpt_call_count += 1

        if not gpt_decision['approved']:
            self._gpt_rejections += 1
            logger.info(f"[{symbol}] ❌ GPT REJECTED: {gpt_decision['reason']}")
            logger.info(f"[{symbol}] GPT Stats: {self._gpt_confirmations} confirmations, "
                       f"{self._gpt_rejections} rejections ({self._gpt_call_count} total calls)")
            return None

        # GPT approved!
        self._gpt_confirmations += 1
        logger.info(f"[{symbol}] ✅ GPT APPROVED: {gpt_decision['reason']}")
        logger.info(f"[{symbol}] GPT Stats: {self._gpt_confirmations} confirmations, "
                   f"{self._gpt_rejections} rejections ({self._gpt_call_count} total calls)")

        # Generate signal
        signal_type = SignalType.LONG if direction == 'LONG' else SignalType.SHORT

        final_reasons = reasons + [f"GPT: {gpt_decision['reason']}"]

        signal = TradingSignal(
            signal_type=signal_type,
            strength=min(strength + 0.2, 1.0),  # Boost strength by 20% for GPT confirmation
            entry_price=latest['close'],
            stop_loss=self._calculate_stop_loss(latest['close'], signal_type),
            take_profit=self._calculate_take_profit(latest['close'], signal_type),
            reasons=final_reasons,
            indicators={
                'rsi': rsi,
                'ema_fast': ema_fast,
                'ema_medium': ema_medium,
                'ema_slow': ema_slow,
                'volume_ratio': volume_ratio,
                'atr_pct': atr_pct,
                'gpt_approved': True,
                'gpt_reason': gpt_decision['reason'],
            }
        )

        logger.info(f"[{symbol}] 🎯 SIGNAL GENERATED: {signal_type.name} @ ${latest['close']:.4f}")
        logger.info(f"[{symbol}]    Strength: {signal.strength:.1%} | SL: ${signal.stop_loss:.4f} | TP: ${signal.take_profit:.4f}")

        return signal

    def _get_gpt_confirmation(
        self,
        symbol: str,
        direction: str,
        strength: float,
        reasons: List[str],
        df: pd.DataFrame
    ) -> Dict:
        """Call GPT-4o for final confirmation"""

        latest = df.iloc[-1]

        # Build concise market context
        ema_trend = "Bullish" if latest['close'] > latest.get('ema_medium', latest['close']) else "Bearish"
        context = f"""
Symbol: {symbol}
Direction: {direction}
Signal Strength: {strength:.1%}
Reasons: {', '.join(reasons)}

Current Price: ${latest['close']:.4f}
RSI: {latest.get('rsi', 50):.1f}
Volume Ratio: {latest.get('volume_ratio', 1.0):.2f}x
EMA Trend: {ema_trend}
ATR %: {latest.get('atr_pct', 0):.2f}%

Recent price action (last 10 candles):
{self._format_recent_candles(df.tail(10))}

Question: Should we take this {direction} trade?

Respond in this format:
DECISION: [APPROVE/REJECT]
REASON: [One sentence explaining why]
"""

        try:
            response = self.client.chat.completions.create(
                model=self.GPT_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": "You are an expert crypto trader. Analyze setups and approve only HIGH PROBABILITY trades. Be conservative - reject if unsure. Target 85%+ win rate."
                    },
                    {
                        "role": "user",
                        "content": context
                    }
                ],
                max_tokens=self.GPT_MAX_TOKENS,
                temperature=self.GPT_TEMPERATURE
            )

            gpt_response = response.choices[0].message.content.strip()
            logger.info(f"[{symbol}] GPT Response:\n{gpt_response}")

            # Parse response
            approved = "APPROVE" in gpt_response.upper()

            # Extract reason
            reason_lines = [line for line in gpt_response.split('\n') if 'REASON:' in line.upper()]
            reason = reason_lines[0].split(':', 1)[1].strip() if reason_lines else gpt_response[:100]

            return {
                'approved': approved,
                'reason': reason,
                'raw_response': gpt_response
            }

        except Exception as e:
            logger.error(f"[{symbol}] GPT API Error: {e}")
            return {
                'approved': False,
                'reason': f'GPT API error: {str(e)[:50]}',
                'raw_response': ''
            }

    def _format_recent_candles(self, df: pd.DataFrame) -> str:
        """Format recent candles for GPT context"""
        lines = []
        for i, row in df.iterrows():
            change = ((row['close'] - row['open']) / row['open']) * 100
            lines.append(f"  {i}: {row['close']:.2f} ({change:+.2f}%)")
        return '\n'.join(lines[-5:])  # Last 5 candles

    def _calculate_stop_loss(self, entry_price: float, signal_type: SignalType) -> float:
        """Calculate stop loss"""
        sl_pct = getattr(settings, 'ORDERFLOW_STOP_LOSS_PCT', 1.5) / 100

        if signal_type == SignalType.LONG:
            return entry_price * (1 - sl_pct)
        else:
            return entry_price * (1 + sl_pct)

    def _calculate_take_profit(self, entry_price: float, signal_type: SignalType) -> float:
        """Calculate take profit"""
        tp_pct = getattr(settings, 'ORDERFLOW_TAKE_PROFIT_PCT', 3.0) / 100

        if signal_type == SignalType.LONG:
            return entry_price * (1 + tp_pct)
        else:
            return entry_price * (1 - tp_pct)

    def validate_signal(self, signal: TradingSignal, df_higher: pd.DataFrame) -> bool:
        """Validate signal against higher timeframe"""
        # Always approve if GPT confirmed
        return signal.indicators.get('gpt_approved', False)
