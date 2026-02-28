"""
Hybrid Order Flow + GPT Strategy v1.1.2
========================================

Approach:
1. Order Flow identifies potential setups (relaxed criteria)
2. Market Signals evaluate sentiment (funding, OI, top traders, taker ratio)
3. GPT makes final decision with full context
4. Execute only if all stages pass

Target: 85-90%+ Win Rate through multi-layer validation

Risk Management (Optimized via 30-day backtest):
- Stop Loss: 2.2% (survives 95% of adverse moves)
- Take Profit: 2.5% default (18.2% baseline hit rate → 55% with strategy)
- R:R: 1.14:1 (balanced, proven effective)
- GPT can adjust TP dynamically (2.0-4.0%) based on market conditions

Flow:
- Order Flow: Pre-filter (60%+ confidence, 3+ confluences)
- Market Signals: Sentiment adjustment (funding rate, OI trend, smart money, taker aggression)
- GPT: Final decision maker (receives all context, can adjust SL/TP)
- Result: Low GPT costs + high win rate + realistic targets
"""

import asyncio
import json
import logging
import time
from typing import Dict, List, Optional
from datetime import datetime
import pandas as pd
from openai import OpenAI

from strategies.orderflow_strategy import OrderFlowStrategy, OrderFlowAnalyzer
from strategies.strategy import BaseStrategy, TradingSignal, SignalType
from indicators import TechnicalIndicators
from config import settings
from utils import get_logger
from core.market_signals import get_market_signals

logger = get_logger(__name__)


class HybridOrderFlowGPT(OrderFlowStrategy):
    """
    Hybrid strategy combining Order Flow analysis with GPT confirmation

    Order Flow: Fast, quantitative pre-filter
    GPT: Intelligent final decision with reasoning

    Benefits:
    - Fewer GPT calls (only when Order Flow finds potential)
    - Higher win rate (two-layer validation)
    - Lower costs (1-5 GPT calls per day vs 100+)
    """

    STRATEGY_VERSION = "1.1.2"

    # RELAXED thresholds for Order Flow pre-filter
    MIN_CONFIDENCE = 60  # 60% (down from 75%)
    MIN_CONFLUENCES = 3  # 3 confirmations (down from 4)

    # GPT configuration
    GPT_MODEL = "gpt-5.2"  # Upgraded to GPT-5.2 (smarter, 30% cheaper input)
    GPT_MAX_TOKENS = 500
    GPT_TEMPERATURE = 0.3  # Lower = more consistent
    GPT_REQUIRED = True  # If False, fallback to Order Flow only when GPT fails
    GPT_FALLBACK_MIN_CONFIDENCE = 70  # Auto-approve if confidence >= 70% when GPT unavailable

    def __init__(self, exchange):
        super().__init__(exchange)

        # Initialize GPT client
        self._client: Optional[OpenAI] = None
        self._gpt_call_count = 0
        self._gpt_confirmations = 0
        self._gpt_rejections = 0
        self._gpt_quota_exhausted = False  # Track OpenAI quota status
        self._gpt_quota_logged_at = 0  # Avoid spamming quota warnings

        # Initialize market signals module
        self.market_signals = get_market_signals()

        # Load GPT fallback configuration from settings
        self.GPT_REQUIRED = getattr(settings, 'GPT_REQUIRED', True)
        self.GPT_FALLBACK_MIN_CONFIDENCE = getattr(settings, 'GPT_FALLBACK_MIN_CONFIDENCE', 70)

        # Load market signals configuration
        self.USE_MARKET_SIGNALS = getattr(settings, 'USE_MARKET_SIGNALS', True)

        logger.info("=" * 60)
        logger.info("Hybrid Order Flow + GPT Strategy v1.1.2 Initialized")
        logger.info("Order Flow: Pre-filter (60%+ conf, 3+ confluences)")
        logger.info("Market Signals: Funding Rate, OI, Top Traders, Taker Ratio")
        logger.info("Stop Loss/TP: 2.2%/2.5% (optimized via 30-day backtest)")
        logger.info("GPT: Adjusts TP dynamically 2.0-4.0% based on market conditions")
        logger.info("Fallback: Uses proven 2.5% TP if GPT unavailable")
        logger.info("Smart Fallback Tiers:")
        logger.info("  ✅ TIER 1: 80%+ conf + 4+ confluences → Auto-approve")
        logger.info("  ✅ TIER 2: 75%+ conf + 5+ confluences → Auto-approve")
        logger.info("  ✅ TIER 3: 70%+ conf + 6+ confluences → Auto-approve")
        logger.info("  ❌ Otherwise: Reject (insufficient quality)")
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
        return "Hybrid Order Flow + GPT Strategy"

    def analyze(self, df: pd.DataFrame, symbol: str, **kwargs) -> Optional[TradingSignal]:
        """
        Two-stage analysis:
        1. Order Flow pre-filter (relaxed criteria)
        2. GPT confirmation (if pre-filter passes)
        """

        # ================================================================
        # STAGE 1: Order Flow Pre-Filter (Relaxed)
        # ================================================================

        logger.info(f"[{symbol}] Stage 1: Order Flow Analysis...")

        # Get order flow signal
        of_signal = self.analyzer.calculate_order_flow_signal(symbol)

        confidence = of_signal.get('confidence', 0)
        confluences = of_signal.get('reasons', [])
        direction = of_signal.get('direction', 'NEUTRAL')

        logger.info(f"[{symbol}] Order Flow: {direction} | "
                   f"Confidence: {confidence}% | "
                   f"Confluences: {len(confluences)}")

        # Pre-filter check (RELAXED)
        if confidence < self.MIN_CONFIDENCE:
            logger.info(f"[{symbol}] ⏭️  Pre-filter: Confidence {confidence}% < {self.MIN_CONFIDENCE}%")
            return None

        if len(confluences) < self.MIN_CONFLUENCES:
            logger.info(f"[{symbol}] ⏭️  Pre-filter: Only {len(confluences)} confluences < {self.MIN_CONFLUENCES}")
            return None

        if direction == 'NEUTRAL':
            logger.info(f"[{symbol}] ⏭️  Pre-filter: Direction is NEUTRAL")
            return None

        # Check HTF structure
        htf_aligned, htf_direction = self._check_htf_structure(df, direction)
        if not htf_aligned:
            logger.info(f"[{symbol}] ⏭️  Pre-filter: HTF {htf_direction}, signal {direction} (misaligned)")
            return None

        # Check volatility (informational only - let GPT decide)
        is_expanding = self._check_volatility_expansion(df)
        volatility_status = "expanding" if is_expanding else "consolidating"
        logger.info(f"[{symbol}] Volatility: {volatility_status}")

        logger.info(f"[{symbol}] ✅ Pre-filter PASSED")

        # ================================================================
        # STAGE 1.5: Market Signals Enhancement (NEW)
        # ================================================================

        market_signals_data = None
        adjusted_confidence = confidence

        if self.USE_MARKET_SIGNALS:
            logger.info(f"[{symbol}] Stage 1.5: Fetching Market Signals...")

            # Fetch all market signals
            market_signals_data = self.market_signals.get_all_signals(symbol)

            # Log market context
            logger.info(f"[{symbol}] Market Signals:")
            logger.info(f"  Funding: {market_signals_data['funding_rate']*100:.3f}% ({market_signals_data['funding_sentiment']})")
            logger.info(f"  Open Interest: {market_signals_data['oi_trend']} ({market_signals_data['oi_change_1h']*100:+.1f}%)")
            logger.info(f"  Top Traders: {market_signals_data['top_trader_long_pct']:.1f}% long ({market_signals_data['top_trader_bias']})")
            logger.info(f"  Taker Ratio: {market_signals_data['taker_buysell_ratio']:.2f} ({market_signals_data['taker_bias']})")
            logger.info(f"  Global: {market_signals_data['global_long_pct']:.1f}% long ({market_signals_data['global_sentiment']})")

            # Evaluate signal strength adjustment
            evaluation = self.market_signals.evaluate_signal_strength(
                direction=direction,
                signals=market_signals_data,
                base_confidence=confidence
            )

            adjusted_confidence = evaluation['adjusted_confidence']
            confidence_change = evaluation['confidence_change']

            logger.info(f"[{symbol}] Confidence Adjustment: {confidence}% → {adjusted_confidence:.1f}% ({confidence_change:+.1f})")

            # Log reasons and warnings
            if evaluation['reasons']:
                for reason in evaluation['reasons']:
                    logger.info(f"[{symbol}]   {reason}")

            if evaluation['warnings']:
                for warning in evaluation['warnings']:
                    logger.warning(f"[{symbol}]   {warning}")

            # Check if still meets minimum threshold after adjustment
            if not evaluation['approval']:
                logger.warning(f"[{symbol}] ❌ Market signals REJECTED trade")
                logger.warning(f"[{symbol}]    Adjusted confidence {adjusted_confidence:.1f}% < 65% threshold")
                return None

            logger.info(f"[{symbol}] ✅ Market signals APPROVED → Sending to GPT")

        # ================================================================
        # STAGE 2: GPT Confirmation
        # ================================================================

        logger.info(f"[{symbol}] Stage 2: GPT Analysis...")

        gpt_decision = self._get_gpt_confirmation(
            symbol=symbol,
            direction=direction,
            confidence=adjusted_confidence,  # Use adjusted confidence
            confluences=confluences,
            df=df,
            order_flow_data=of_signal,
            market_signals=market_signals_data  # Pass market signals
        )

        if not gpt_decision['approved']:
            logger.warning(f"[{symbol}] ❌ GPT REJECTED")
            logger.warning(f"[{symbol}] GPT Reason: {gpt_decision['reason']}")
            self._gpt_rejections += 1
            return None

        logger.info(f"[{symbol}] ✅ GPT CONFIRMED!")
        logger.info(f"[{symbol}] GPT Reason: {gpt_decision['reason']}")
        self._gpt_confirmations += 1

        # ================================================================
        # STAGE 3: Generate Trading Signal
        # ================================================================

        current_price = df['close'].iloc[-1]

        # Use GPT's suggested stop loss and take profit if provided
        # Defaults: 2.2% SL / 2.5% TP (optimized via 30-day backtest analysis)
        # Backtest shows 2.5% TP has 18.2% hit rate (vs 5.3% for 4.4%)
        stop_loss_pct = gpt_decision.get('stop_loss_pct', 2.2)
        take_profit_pct = gpt_decision.get('take_profit_pct', 2.5)

        if direction == 'LONG':
            signal_type = SignalType.LONG
            stop_loss = current_price * (1 - stop_loss_pct / 100)
            take_profit = current_price * (1 + take_profit_pct / 100)
        else:
            signal_type = SignalType.SHORT
            stop_loss = current_price * (1 + stop_loss_pct / 100)
            take_profit = current_price * (1 - take_profit_pct / 100)

        # Combine reasons
        all_reasons = [
            f"Order Flow: {confidence}% confidence, {len(confluences)} confluences",
            *confluences[:5],  # Top 5 confluences
        ]

        # Add market signals summary if available
        if market_signals_data:
            all_reasons.append(
                f"Market Signals: {confidence}% → {adjusted_confidence:.1f}% "
                f"(Funding: {market_signals_data['funding_sentiment']}, "
                f"Top Traders: {market_signals_data['top_trader_bias']})"
            )

        all_reasons.append(f"GPT Confirmed: {gpt_decision['reason']}")

        signal = TradingSignal(
            symbol=symbol,
            signal_type=signal_type,
            strength=min(adjusted_confidence / 100, 1.0),  # Use adjusted confidence
            entry_price=current_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            reasons=all_reasons,
            indicators={
                'order_flow': of_signal,
                'market_signals': market_signals_data,  # Include market signals
                'gpt_decision': gpt_decision,
                'htf_direction': htf_direction,
                'base_confidence': confidence,
                'adjusted_confidence': adjusted_confidence
            },
            timestamp=pd.Timestamp.now()
        )

        logger.info(f"[{symbol}] 🎯 SIGNAL GENERATED: {signal_type.name}")
        logger.info(f"[{symbol}]    Entry: ${current_price:.4f}")
        logger.info(f"[{symbol}]    Stop Loss: ${stop_loss:.4f} ({stop_loss_pct}%)")
        logger.info(f"[{symbol}]    Take Profit: ${take_profit:.4f} ({take_profit_pct}%)")
        logger.info(f"[{symbol}]    GPT Stats: {self._gpt_confirmations} confirms, {self._gpt_rejections} rejects")

        return signal

    def _get_gpt_confirmation(
        self,
        symbol: str,
        direction: str,
        confidence: float,
        confluences: List[str],
        df: pd.DataFrame,
        order_flow_data: Dict,
        market_signals: Optional[Dict] = None
    ) -> Dict:
        """
        Ask GPT to confirm the trade with full context

        Returns:
        {
            'approved': bool,
            'reason': str,
            'stop_loss_pct': float,
            'take_profit_pct': float
        }
        """

        try:
            # Skip GPT if quota is known to be exhausted (check every 5 minutes)
            if self._gpt_quota_exhausted:
                now = time.time()
                if now - self._gpt_quota_logged_at < 300:  # 5 min cooldown
                    # Silently fall through to fallback logic
                    raise RuntimeError(f"OpenAI quota exhausted (cooldown active, retry in {int(300 - (now - self._gpt_quota_logged_at))}s)")
                else:
                    # Reset and retry after cooldown
                    self._gpt_quota_exhausted = False
                    logger.info(f"[{symbol}] GPT quota cooldown expired, retrying...")

            # Check volatility status to pass to GPT
            is_expanding = self._check_volatility_expansion(df)
            volatility_status = "expanding" if is_expanding else "consolidating"

            # Build context for GPT
            context = self._build_gpt_context(
                symbol, direction, confidence, confluences,
                df, order_flow_data, volatility_status, market_signals
            )

            # Call GPT
            # GPT-5.2 uses 'max_completion_tokens' instead of 'max_tokens'
            response = self.client.chat.completions.create(
                model=self.GPT_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": """You are an expert crypto trader analyzing order flow data.

Your job: Confirm or reject trade setups based on order flow analysis and market context.

Respond in JSON format:
{
    "approved": true/false,
    "reason": "Brief explanation (1-2 sentences)",
    "confidence": 0-100,
    "stop_loss_pct": 1.5-3.0,
    "take_profit_pct": 2.0-4.0
}

REJECT if:
- Order flow contradicts itself
- Market structure unclear
- Risk/reward unfavorable
- Low conviction
- Consolidating market without strong directional bias

APPROVE if:
- Clear order flow direction
- Multiple strong confluences
- Good market structure
- High conviction setup
- Edge even in consolidation (breakout, reversal, etc.)"""
                    },
                    {
                        "role": "user",
                        "content": context
                    }
                ],
                max_completion_tokens=self.GPT_MAX_TOKENS,  # GPT-5.2 parameter
                temperature=self.GPT_TEMPERATURE
            )

            self._gpt_call_count += 1

            # Parse response
            content = response.choices[0].message.content.strip()

            # Extract JSON
            if '```json' in content:
                content = content.split('```json')[1].split('```')[0].strip()
            elif '```' in content:
                content = content.split('```')[1].split('```')[0].strip()

            decision = json.loads(content)

            logger.info(f"[{symbol}] GPT Call #{self._gpt_call_count} completed")

            return {
                'approved': decision.get('approved', False),
                'reason': decision.get('reason', 'No reason provided'),
                'confidence': decision.get('confidence', 0),
                'stop_loss_pct': decision.get('stop_loss_pct', 1.5),
                'take_profit_pct': decision.get('take_profit_pct', 3.0)
            }

        except Exception as e:
            error_str = str(e)
            
            # Detect OpenAI quota exhaustion to avoid spamming the same error
            if 'insufficient_quota' in error_str or 'exceeded your current quota' in error_str:
                if not self._gpt_quota_exhausted:
                    logger.error(f"[{symbol}] OpenAI API quota exhausted! Switching to Order Flow fallback for 5 minutes.")
                    logger.error(f"[{symbol}] ACTION REQUIRED: Top up your OpenAI billing at https://platform.openai.com/account/billing")
                    self._gpt_quota_exhausted = True
                    self._gpt_quota_logged_at = time.time()
                # Don't log the same error every 30 seconds
            elif 'cooldown active' not in error_str:
                logger.error(f"[{symbol}] GPT call failed: {e}")
            
            logger.warning(f"[{symbol}] ⚠️  GPT unavailable → Evaluating Order Flow fallback criteria")

            # SMART FALLBACK LOGIC (Always evaluate, regardless of GPT_REQUIRED)
            # Profitability-optimized: Requires high confidence + multiple confluences

            num_confluences = len(confluences)

            # Tier 1: Very Strong Signal (80%+ confidence + 4+ confirmations)
            if confidence >= 80 and num_confluences >= 4:
                logger.info(f"[{symbol}] ✅ TIER 1: Auto-approved (confidence={confidence}%, confluences={num_confluences})")
                return {
                    'approved': True,
                    'reason': f'Very strong Order Flow: {confidence}% confidence, {num_confluences} confluences - GPT unavailable',
                    'confidence': confidence,
                    'stop_loss_pct': 2.2,
                    'take_profit_pct': 2.5
                }

            # Tier 2: Strong Signal (75%+ confidence + 5+ confirmations)
            elif confidence >= 75 and num_confluences >= 5:
                logger.info(f"[{symbol}] ✅ TIER 2: Auto-approved (confidence={confidence}%, confluences={num_confluences})")
                return {
                    'approved': True,
                    'reason': f'Strong Order Flow: {confidence}% confidence, {num_confluences} confluences - GPT unavailable',
                    'confidence': confidence,
                    'stop_loss_pct': 2.2,
                    'take_profit_pct': 2.5
                }

            # Tier 3: Moderate Signal (70%+ confidence + 6+ confirmations - HEAVILY confirmed)
            elif confidence >= 70 and num_confluences >= 6:
                logger.info(f"[{symbol}] ✅ TIER 3: Auto-approved (confidence={confidence}%, confluences={num_confluences})")
                return {
                    'approved': True,
                    'reason': f'Moderate Order Flow with heavy confirmation: {confidence}% confidence, {num_confluences} confluences - GPT unavailable',
                    'confidence': confidence,
                    'stop_loss_pct': 2.2,
                    'take_profit_pct': 2.5
                }

            # Reject: Signal not strong enough for fallback
            logger.warning(f"[{symbol}] ❌ Fallback rejected: confidence={confidence}%, confluences={num_confluences}")
            logger.warning(f"[{symbol}]    Required: [80%+/4+] OR [75%+/5+] OR [70%+/6+]")
            return {
                'approved': False,
                'reason': f'GPT error + weak Order Flow (conf={confidence}%, confluences={num_confluences})',
                'confidence': 0,
                'stop_loss_pct': 1.5,
                'take_profit_pct': 3.0
            }

    def _build_gpt_context(
        self,
        symbol: str,
        direction: str,
        confidence: float,
        confluences: List[str],
        df: pd.DataFrame,
        order_flow_data: Dict,
        volatility_status: str = "unknown",
        market_signals: Optional[Dict] = None
    ) -> str:
        """Build comprehensive context for GPT"""

        current_price = df['close'].iloc[-1]

        # Get order book data if available
        ob = self.analyzer.order_books.get(symbol)
        ob_text = ""
        if ob:
            ob_text = f"""
Order Book Snapshot:
- Imbalance: {ob.imbalance:.2%}
- Bid Volume: {ob.bid_volume:.2f}
- Ask Volume: {ob.ask_volume:.2f}
"""

        # Get aggressive volume data
        buy_vol = self.analyzer.aggressive_buy_volume.get(symbol, 0)
        sell_vol = self.analyzer.aggressive_sell_volume.get(symbol, 0)
        total_vol = buy_vol + sell_vol
        buy_ratio = (buy_vol / total_vol * 100) if total_vol > 0 else 0

        # Build market signals section if available
        market_signals_text = ""
        if market_signals:
            market_signals_text = f"""
## Market Signals (Binance Futures Data)

Funding Rate: {market_signals['funding_rate']*100:.3f}% per 8h ({market_signals['funding_sentiment']})
- Interpretation: {"Longs paying shorts (bullish sentiment)" if market_signals['funding_rate'] > 0 else "Shorts paying longs (bearish sentiment)" if market_signals['funding_rate'] < 0 else "Neutral (balanced)"}

Open Interest: {market_signals['oi_trend']} ({market_signals['oi_change_1h']*100:+.1f}% in 1h)
- Interpretation: {"New money entering market (confirms trend)" if market_signals['oi_trend'] == 'RISING' else "Positions closing (weak move)" if market_signals['oi_trend'] == 'FALLING' else "Stable (no major change)"}

Top Traders: {market_signals['top_trader_long_pct']:.1f}% LONG, {market_signals['top_trader_bias']}
- Interpretation: Smart money is {"heavily long" if market_signals['top_trader_long_pct'] > 70 else "heavily short" if market_signals['top_trader_long_pct'] < 30 else "balanced"}

Taker Buy/Sell Ratio: {market_signals['taker_buysell_ratio']:.2f} ({market_signals['taker_bias']})
- Interpretation: {"Aggressive buyers dominating" if market_signals['taker_buysell_ratio'] > 1.2 else "Aggressive sellers dominating" if market_signals['taker_buysell_ratio'] < 0.8 else "Balanced aggression"}

Global Sentiment: {market_signals['global_long_pct']:.1f}% retail traders LONG ({market_signals['global_sentiment']})
- Interpretation: {"Retail very crowded long (contrarian SHORT signal)" if market_signals['global_long_pct'] > 80 else "Retail very crowded short (contrarian LONG signal)" if market_signals['global_long_pct'] < 20 else "Normal distribution"}
"""

        context = f"""
# Trade Setup Analysis Request

Symbol: {symbol}
Current Price: ${current_price:.4f}
Proposed Direction: {direction}

## Order Flow Analysis (Pre-Filter)
Confidence: {confidence}%
Confluences Detected: {len(confluences)}

### Key Confluences:
{chr(10).join(f"• {c}" for c in confluences[:7])}

{ob_text}

Aggressive Volume:
- Buy: {buy_vol:.2f} ({buy_ratio:.1f}%)
- Sell: {sell_vol:.2f} ({100-buy_ratio:.1f}%)
{market_signals_text}
## Market Structure (4H)
Recent Candles:
{self._format_recent_candles(df)}

## Volatility Context
Market State: {volatility_status.upper()}
Note: Expanding volatility = trending, Consolidating = choppy/range-bound

## Your Task
Analyze this setup and decide:
1. APPROVE: Strong setup, high probability, clear direction
2. REJECT: Unclear, contradictory, or low conviction

Consider:
- Do order flow signals align?
- Do market signals support the direction? (funding, OI trend, smart money)
- Is market structure supportive?
- Is risk/reward favorable?
- Any red flags (e.g., fighting smart money, crowded positioning)?

Respond in JSON format with your decision.
"""

        return context.strip()

    def _format_recent_candles(self, df: pd.DataFrame, n: int = 5) -> str:
        """Format recent candles for GPT context"""
        recent = df.tail(n)
        lines = []
        for idx, row in recent.iterrows():
            change = ((row['close'] - row['open']) / row['open'] * 100)
            emoji = "🟢" if change > 0 else "🔴"
            lines.append(f"{emoji} O:{row['open']:.2f} H:{row['high']:.2f} L:{row['low']:.2f} C:{row['close']:.2f} ({change:+.2f}%)")
        return "\n".join(lines)

    def _check_htf_structure(self, df: pd.DataFrame, signal_direction: str) -> tuple[bool, str]:
        """Check higher timeframe structure alignment"""

        if len(df) < 50:
            return True, 'UNKNOWN'

        # Calculate EMAs
        ema20 = df['close'].ewm(span=20).mean().iloc[-1]
        ema50 = df['close'].ewm(span=50).mean().iloc[-1]
        current_price = df['close'].iloc[-1]

        # Determine HTF direction
        if ema20 > ema50 and current_price > ema20:
            htf_direction = 'LONG'
        elif ema20 < ema50 and current_price < ema20:
            htf_direction = 'SHORT'
        else:
            htf_direction = 'NEUTRAL'

        # Check alignment
        aligned = (signal_direction == htf_direction) or (htf_direction == 'NEUTRAL')

        return aligned, htf_direction

    def _check_volatility_expansion(self, df: pd.DataFrame) -> bool:
        """Check if volatility is expanding"""

        if len(df) < 35:
            return True  # Assume yes if not enough data

        # Calculate ATR
        high = df['high']
        low = df['low']
        close = df['close']

        tr1 = high - low
        tr2 = abs(high - close.shift())
        tr3 = abs(low - close.shift())

        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr_current = tr.rolling(14).mean().iloc[-1]
        atr_avg = tr.rolling(14).mean().rolling(20).mean().iloc[-1]

        # Check if expanding
        is_expanding = atr_current > atr_avg * 1.2

        return is_expanding
