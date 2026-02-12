"""
GPT-Powered Trading Strategy
v1.0.0 — AI-Driven Decision Making with Technical Pre-Filtering

Flow:
  1. Technical pre-filter scans all pairs for "interesting" setups
     (RSI extremes, volume spikes, BB touch, momentum, EMA alignment)
  2. Only pairs passing ≥2 pre-filter conditions are sent to GPT
  3. GPT receives full market context and returns BUY / SELL / HOLD
  4. Bot executes GPT's decision with ATR-based risk management

This keeps OpenAI API costs low (only call GPT when there's something worth analysing)
while letting the AI make the final nuanced decision.
"""
import json
import math
import time
from typing import Optional, Dict, List, Tuple
from dataclasses import dataclass

import pandas as pd
from openai import OpenAI

from config import settings
from indicators import TechnicalIndicators
from strategies.strategy import BaseStrategy, TradingSignal, SignalType
from utils.logger import get_logger

logger = get_logger(__name__)


# ────────────────────────────────────────────────────────────────────────────
# GPT Configuration  (overridable via settings / env)
# ────────────────────────────────────────────────────────────────────────────
GPT_MODEL = getattr(settings, 'GPT_STRATEGY_MODEL', None) or getattr(settings, 'OPENAI_MODEL', 'gpt-4o-mini')
GPT_TEMPERATURE = float(getattr(settings, 'GPT_STRATEGY_TEMPERATURE', 0.2))
GPT_MAX_TOKENS = int(getattr(settings, 'GPT_STRATEGY_MAX_TOKENS', 1200))
GPT_COOLDOWN_SECONDS = int(getattr(settings, 'GPT_STRATEGY_COOLDOWN', 10))

# Pre-filter thresholds
PRE_FILTER_MIN_CONDITIONS = int(getattr(settings, 'GPT_PRE_FILTER_MIN', 2))

# SL / TP defaults when GPT doesn't specify
DEFAULT_SL_ATR_MULT = float(getattr(settings, 'GPT_SL_ATR_MULT', 1.5))
DEFAULT_TP_ATR_MULT = float(getattr(settings, 'GPT_TP_ATR_MULT', 2.5))


@dataclass
class PreFilterResult:
    """Result of technical pre-filtering for a single bar."""
    passed: bool
    conditions_met: int
    reasons: List[str]
    bias: str  # "LONG", "SHORT", or "MIXED"


class GPTStrategy(BaseStrategy):
    """
    GPT-Powered Trading Strategy

    1.  Technical pre-filter gates on indicator extremes so we only
        call the OpenAI API when a coin is showing *something* interesting.
    2.  Rich market context (OHLCV summary, indicators, funding, recent
        candles) is packed into a structured prompt.
    3.  GPT returns a JSON verdict: BUY / SELL / HOLD with confidence,
        reasoning, and optional SL/TP overrides.
    4.  The verdict is converted into a TradingSignal for the bot.
    """

    STRATEGY_VERSION = "1.0.0"

    # Universe — same Quality 8 as V4+; can be overridden via settings
    UNIVERSE = getattr(settings, 'GPT_UNIVERSE', None) or [
        "ONDOUSDT", "XRPUSDT", "IMXUSDT", "FILUSDT",
        "DOGEUSDT", "LDOUSDT", "SOLUSDT", "MANAUSDT",
    ]

    def __init__(self, exchange=None):
        self.exchange = exchange
        self.indicators = TechnicalIndicators()
        self._client: Optional[OpenAI] = None
        self._last_gpt_call: float = 0  # rate-limit tracker
        self._gpt_call_count: int = 0
        self._gpt_errors: int = 0

        # Lazy-init OpenAI client
        api_key = getattr(settings, 'OPENAI_API_KEY', '') or ''
        if api_key:
            self._client = OpenAI(api_key=api_key)
            logger.info(f"GPTStrategy: OpenAI client initialized (model={GPT_MODEL})")
        else:
            logger.warning("GPTStrategy: No OPENAI_API_KEY — strategy will return NEUTRAL for all pairs")

        logger.info(
            f"Initialized {self.get_name()} v{self.STRATEGY_VERSION} "
            f"| pre-filter ≥{PRE_FILTER_MIN_CONDITIONS} conditions | universe={len(self.UNIVERSE)} coins"
        )

    # ── BaseStrategy interface ──────────────────────────────────────────
    def get_name(self) -> str:
        return "GPT AI Strategy"

    def analyze(
        self,
        df: pd.DataFrame,
        symbol: str,
        funding_rate: Optional[float] = None,
        predicted_funding: Optional[float] = None,
    ) -> Optional[TradingSignal]:
        """Main analysis pipeline: pre-filter → GPT → signal."""

        if len(df) < 100:
            return None

        # Only trade our universe
        if symbol not in self.UNIVERSE:
            return None

        # Ensure indicators are present
        if 'ema_fast' not in df.columns:
            df = TechnicalIndicators.add_all_indicators(df)

        # ── STEP 1: Technical Pre-Filter ────────────────────────────────
        pf = self._pre_filter(df, symbol)
        if not pf.passed:
            return self._neutral_signal(df, symbol, ["Pre-filter: no interesting setup"])

        logger.info(
            f"GPT pre-filter PASS {symbol}: {pf.conditions_met} conditions, "
            f"bias={pf.bias} | {', '.join(pf.reasons)}"
        )

        # ── STEP 2: Rate-limit GPT calls ───────────────────────────────
        if not self._client:
            return self._neutral_signal(df, symbol, ["No OpenAI key"])

        now = time.time()
        if now - self._last_gpt_call < GPT_COOLDOWN_SECONDS:
            wait = GPT_COOLDOWN_SECONDS - (now - self._last_gpt_call)
            logger.debug(f"GPT rate-limit: waiting {wait:.1f}s before calling")
            time.sleep(wait)

        # ── STEP 3: Build context & call GPT ────────────────────────────
        try:
            context = self._build_market_context(df, symbol, funding_rate, predicted_funding, pf)
            verdict = self._call_gpt(context, symbol)
            self._last_gpt_call = time.time()
            self._gpt_call_count += 1
        except Exception as e:
            logger.error(f"GPT call failed for {symbol}: {e}")
            self._gpt_errors += 1
            return self._neutral_signal(df, symbol, [f"GPT error: {e}"])

        # ── STEP 4: Convert verdict → TradingSignal ────────────────────
        return self._verdict_to_signal(verdict, df, symbol)

    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        """GPT strategy doesn't use an HTF gate — GPT already factors in context."""
        return True

    # ════════════════════════════════════════════════════════════════════
    # PRE-FILTER  (cheap, runs on every scan; only passes go to GPT)
    # ════════════════════════════════════════════════════════════════════
    def _pre_filter(self, df: pd.DataFrame, symbol: str) -> PreFilterResult:
        """
        Lightweight technical gate.  We look for *any* of these conditions
        that suggest something interesting is happening — we don't insist
        on direction because GPT will decide that.

        Conditions checked:
          1. RSI extreme          (<30 or >70)
          2. BB touch / penetration (bb_position <0.05 or >0.95)
          3. Volume spike         (volume_ratio ≥ 1.8)
          4. Strong momentum      (|price_change_5| ≥ 1.5%)
          5. EMA alignment        (fast>med>slow or fast<med<slow)
          6. MACD crossover       (histogram flipped sign vs 2 bars ago)
          7. Stochastic extreme   (stoch_k <15 or >85)
          8. ADX trend strength   (adx ≥ 30 = strong trend)
        """
        latest = df.iloc[-1]
        prev2 = df.iloc[-3] if len(df) >= 3 else latest

        reasons: List[str] = []
        long_hints = 0
        short_hints = 0

        # 1. RSI
        rsi = float(latest.get('rsi', 50))
        if rsi < 30:
            reasons.append(f"RSI oversold ({rsi:.1f})")
            long_hints += 1
        elif rsi > 70:
            reasons.append(f"RSI overbought ({rsi:.1f})")
            short_hints += 1

        # 2. Bollinger Band position
        bb_pos = float(latest.get('bb_position', 0.5))
        if bb_pos < 0.05:
            reasons.append(f"Near lower BB ({bb_pos:.2f})")
            long_hints += 1
        elif bb_pos > 0.95:
            reasons.append(f"Near upper BB ({bb_pos:.2f})")
            short_hints += 1

        # 3. Volume spike
        vol_ratio = float(latest.get('volume_ratio', 1.0))
        if vol_ratio >= 1.8:
            reasons.append(f"Volume spike ({vol_ratio:.1f}x)")
            # Volume alone is direction-neutral

        # 4. Strong short-term momentum
        pct5 = float(latest.get('price_change_5', 0))
        if pct5 >= 1.5:
            reasons.append(f"Strong up-move 5bar ({pct5:.2f}%)")
            long_hints += 1
        elif pct5 <= -1.5:
            reasons.append(f"Strong down-move 5bar ({pct5:.2f}%)")
            short_hints += 1

        # 5. EMA alignment
        trend = int(latest.get('trend', 0))
        if trend == 1:
            reasons.append("EMA bullish alignment")
            long_hints += 1
        elif trend == -1:
            reasons.append("EMA bearish alignment")
            short_hints += 1

        # 6. MACD histogram flip
        macd_now = float(latest.get('macd_hist', 0))
        macd_prev = float(prev2.get('macd_hist', 0))
        if macd_prev <= 0 < macd_now:
            reasons.append("MACD hist flipped bullish")
            long_hints += 1
        elif macd_prev >= 0 > macd_now:
            reasons.append("MACD hist flipped bearish")
            short_hints += 1

        # 7. Stochastic extreme
        stoch_k = float(latest.get('stoch_k', 50))
        if stoch_k < 15:
            reasons.append(f"Stochastic oversold ({stoch_k:.1f})")
            long_hints += 1
        elif stoch_k > 85:
            reasons.append(f"Stochastic overbought ({stoch_k:.1f})")
            short_hints += 1

        # 8. Strong ADX
        adx = float(latest.get('adx', 0))
        if adx >= 30:
            reasons.append(f"Strong trend (ADX {adx:.1f})")
            # ADX alone is direction-neutral

        conditions_met = len(reasons)

        # Determine directional bias for GPT prompt
        if long_hints > short_hints:
            bias = "LONG"
        elif short_hints > long_hints:
            bias = "SHORT"
        else:
            bias = "MIXED"

        return PreFilterResult(
            passed=conditions_met >= PRE_FILTER_MIN_CONDITIONS,
            conditions_met=conditions_met,
            reasons=reasons,
            bias=bias,
        )

    # ════════════════════════════════════════════════════════════════════
    # GPT INTERACTION
    # ════════════════════════════════════════════════════════════════════
    def _build_market_context(
        self,
        df: pd.DataFrame,
        symbol: str,
        funding_rate: Optional[float],
        predicted_funding: Optional[float],
        pf: PreFilterResult,
    ) -> str:
        """Assemble a rich but token-efficient market context for GPT."""
        latest = df.iloc[-1]
        price = float(latest['close'])
        atr = float(latest.get('atr', price * 0.01))
        atr_pct = float(latest.get('atr_pct', 1.0))

        # Recent candle summary (last 10 bars compressed)
        recent = df.tail(10)
        candles_summary = []
        for _, row in recent.iterrows():
            ts = row.name if hasattr(row.name, 'strftime') else ''
            c = f"O={float(row['open']):.4f} H={float(row['high']):.4f} " \
                f"L={float(row['low']):.4f} C={float(row['close']):.4f} " \
                f"V={float(row['volume']):.0f}"
            candles_summary.append(c)

        # Price action stats
        high_20 = float(df['high'].tail(20).max())
        low_20 = float(df['low'].tail(20).min())
        range_20 = (high_20 - low_20) / low_20 * 100

        # Indicator snapshot
        indicators = TechnicalIndicators.get_latest_indicators(df)

        funding_str = "N/A"
        if funding_rate is not None:
            funding_str = f"{funding_rate*100:.4f}%"
        pred_funding_str = "N/A"
        if predicted_funding is not None:
            pred_funding_str = f"{predicted_funding*100:.4f}%"

        context = f"""## {symbol} — MARKET SNAPSHOT

### Current State
- Price: {price:.6f}
- ATR(14): {atr:.6f} ({atr_pct:.2f}%)
- 20-bar range: {low_20:.6f} – {high_20:.6f} ({range_20:.2f}%)

### Technical Indicators
- RSI(14): {indicators.get('rsi', 'N/A'):.1f}
- MACD Histogram: {indicators.get('macd_hist', 'N/A')}
- BB Position: {indicators.get('bb_position', 'N/A'):.3f} (0=lower, 1=upper)
- BB Width: {float(latest.get('bb_width', 0)):.4f}
- ADX: {indicators.get('adx', 'N/A'):.1f}
- Stoch %K: {indicators.get('stoch_k', 'N/A'):.1f}
- EMA9: {indicators.get('ema_fast', 'N/A'):.6f}
- EMA21: {indicators.get('ema_medium', 'N/A'):.6f}
- EMA50: {indicators.get('ema_slow', 'N/A'):.6f}
- Trend: {indicators.get('trend', 'N/A')} (1=up, -1=down, 0=neutral)
- Volume Ratio: {indicators.get('volume_ratio', 'N/A'):.2f}x
- 1-bar change: {indicators.get('price_change_1', 0):.2f}%
- 5-bar change: {indicators.get('price_change_5', 0):.2f}%

### Funding Rate (Perpetual Futures)
- Current: {funding_str}
- Predicted next: {pred_funding_str}
(positive = longs pay shorts; negative = shorts pay longs)

### Pre-Filter Assessment
- Conditions triggered: {pf.conditions_met}
- Technical bias: {pf.bias}
- Signals: {', '.join(pf.reasons)}

### Last 10 Candles (15m)
{chr(10).join(candles_summary)}

### Trading Parameters
- Leverage: {settings.LEVERAGE}x
- Risk per trade: {settings.RISK_PER_TRADE}%
- Timeframe: {settings.PRIMARY_TIMEFRAME}
"""
        return context

    def _get_system_prompt(self) -> str:
        """System prompt that turns GPT into a disciplined futures trader."""
        return """You are an elite cryptocurrency perpetual futures trader with 10+ years of experience.
You analyse technical data and make precise BUY/SELL/HOLD decisions.

## YOUR RULES
1. You trade Binance USDT-M perpetual futures on the 15-minute timeframe.
2. You MUST be selective — only call BUY or SELL when you see a clear, high-probability setup.
3. Risk management is paramount: always define a stop-loss and take-profit.
4. Consider: indicator confluence, trend alignment, volume confirmation, and funding rate.
5. If indicators conflict or the setup is marginal, respond with HOLD.
6. For CONDITIONAL setups, specify exact trigger conditions.

## RESPONSE FORMAT (strict JSON)
```json
{
  "decision": "BUY" | "SELL" | "HOLD",
  "confidence": 0.0 to 1.0,
  "reasoning": "Concise 2-3 sentence explanation",
  "stop_loss_pct": 0.8,        // % distance from entry (e.g. 0.8 means 0.8%)
  "take_profit_pct": 1.5,      // % distance from entry
  "strength": 0.0 to 1.0,      // signal strength
  "key_levels": {
    "support": 0.0,
    "resistance": 0.0
  },
  "risk_notes": "Any specific risk warnings"
}
```

## IMPORTANT
- Be CONSERVATIVE. Only high-confidence setups.
- If RSI, MACD, and BB all agree → stronger signal.
- Volume must confirm the move (volume_ratio ≥ 1.3 preferred).
- Against-trend trades need MUCH stronger signals.
- ALWAYS respond with valid JSON only. No text outside JSON."""

    def _call_gpt(self, context: str, symbol: str) -> Dict:
        """Call GPT and return parsed verdict."""
        if not self._client:
            return {"decision": "HOLD", "confidence": 0, "reasoning": "No API key"}

        response = self._client.chat.completions.create(
            model=GPT_MODEL,
            messages=[
                {"role": "system", "content": self._get_system_prompt()},
                {"role": "user", "content": context},
            ],
            temperature=GPT_TEMPERATURE,
            max_tokens=GPT_MAX_TOKENS,
            response_format={"type": "json_object"},
        )

        raw = response.choices[0].message.content
        verdict = json.loads(raw)

        logger.info(
            f"GPT verdict {symbol}: {verdict.get('decision', 'UNKNOWN')} "
            f"(conf={verdict.get('confidence', 0):.0%}) — "
            f"{verdict.get('reasoning', '')[:120]}"
        )

        return verdict

    # ════════════════════════════════════════════════════════════════════
    # SIGNAL CONSTRUCTION
    # ════════════════════════════════════════════════════════════════════
    def _verdict_to_signal(
        self,
        verdict: Dict,
        df: pd.DataFrame,
        symbol: str,
    ) -> Optional[TradingSignal]:
        """Convert GPT verdict into a TradingSignal the bot can execute."""
        decision = verdict.get("decision", "HOLD").upper().strip()
        confidence = float(verdict.get("confidence", 0))
        reasoning = verdict.get("reasoning", "")
        strength = float(verdict.get("strength", confidence))

        latest = df.iloc[-1]
        price = float(latest['close'])
        atr = float(latest.get('atr', price * 0.01))
        if not math.isfinite(atr) or atr <= 0:
            atr = price * 0.01

        # Minimum confidence gate
        min_conf = float(getattr(settings, 'GPT_MIN_CONFIDENCE', 0.60))
        if confidence < min_conf:
            logger.info(f"GPT {symbol}: {decision} rejected — confidence {confidence:.0%} < {min_conf:.0%}")
            return self._neutral_signal(df, symbol, [f"GPT {decision} low confidence ({confidence:.0%})"])

        if decision == "HOLD":
            return self._neutral_signal(df, symbol, [f"GPT says HOLD: {reasoning[:80]}"])

        # Map decision to signal type
        if decision == "BUY":
            signal_type = SignalType.LONG
        elif decision == "SELL":
            signal_type = SignalType.SHORT
        else:
            logger.warning(f"GPT returned unknown decision '{decision}' for {symbol}")
            return self._neutral_signal(df, symbol, [f"GPT unknown decision: {decision}"])

        # SL / TP from GPT or defaults
        sl_pct = float(verdict.get("stop_loss_pct", 0)) / 100
        tp_pct = float(verdict.get("take_profit_pct", 0)) / 100

        if sl_pct <= 0 or sl_pct > 0.05:  # sanity: 0 < SL ≤ 5%
            sl_pct = DEFAULT_SL_ATR_MULT * atr / price
        if tp_pct <= 0 or tp_pct > 0.10:  # sanity: 0 < TP ≤ 10%
            tp_pct = DEFAULT_TP_ATR_MULT * atr / price

        if signal_type == SignalType.LONG:
            stop_loss = price * (1 - sl_pct)
            take_profit = price * (1 + tp_pct)
        else:  # SHORT
            stop_loss = price * (1 + sl_pct)
            take_profit = price * (1 - tp_pct)

        risk_notes = verdict.get("risk_notes", "")
        reasons = [
            f"GPT {decision} (conf={confidence:.0%})",
            reasoning[:100],
        ]
        if risk_notes:
            reasons.append(f"Risk: {risk_notes[:60]}")

        signal = TradingSignal(
            symbol=symbol,
            signal_type=signal_type,
            strength=strength,
            entry_price=price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            reasons=reasons,
            indicators=TechnicalIndicators.get_latest_indicators(df),
            timestamp=df.index[-1],
        )

        logger.info(
            f"GPT SIGNAL: {symbol} {decision} strength={strength:.2f} "
            f"SL={sl_pct*100:.2f}% TP={tp_pct*100:.2f}% "
            f"(calls={self._gpt_call_count}, errors={self._gpt_errors})"
        )
        return signal

    # ════════════════════════════════════════════════════════════════════
    # HELPERS
    # ════════════════════════════════════════════════════════════════════
    def _neutral_signal(
        self,
        df: pd.DataFrame,
        symbol: str,
        reasons: List[str],
    ) -> TradingSignal:
        """Return a NEUTRAL (no-trade) signal."""
        price = float(df.iloc[-1]['close'])
        return TradingSignal(
            symbol=symbol,
            signal_type=SignalType.NEUTRAL,
            strength=0.0,
            entry_price=price,
            stop_loss=0.0,
            take_profit=0.0,
            reasons=reasons,
            indicators=TechnicalIndicators.get_latest_indicators(df),
            timestamp=df.index[-1],
        )
