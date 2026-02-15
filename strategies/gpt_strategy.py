"""
GPT-Powered Trading Strategy v2.1.0
AI-Driven Decision Making with Full Market Intelligence + Conditional Trades

Major upgrade from v2.0.0:
  - Conditional trade system: when GPT says HOLD with trigger_conditions,
    the bot saves them and checks on subsequent scans. If conditions are met
    AND market hasn't fundamentally changed, the trade executes WITHOUT
    calling GPT again (saving API cost).
  - Conditionals expire after 1 hour (4 × 15-min candles)

v2.0.0 features retained:
  - Supports all GPT models including reasoning (gpt-5/5-mini/5.2) and non-reasoning (gpt-4.1-*)
  - Enriched market data: MA7/MA25/MA99, EMA9/21/50, DI+/DI-, OBV trend, VWAP,
    multi-bar momentum, swing highs/lows, 15 candles with volume
  - Expanded universe: 20 most liquid Binance Futures coins
  - Enhanced system prompt with MA crossover rules and trigger conditions
  - Proper reasoning model support (hidden tokens, JSON extraction)

Flow:
  1. Check pending conditional trades first (no GPT call needed)
  2. Technical pre-filter scans all pairs for "interesting" setups
  3. Only pairs passing >=2 pre-filter conditions are sent to GPT
  4. GPT receives FULL market context (MAs, indicators, candles, funding)
  5. GPT returns structured JSON with decision, confidence, SL/TP, triggers
  6. HOLD verdicts with trigger_conditions are saved for future evaluation
  7. Bot executes GPT's decision with ATR-based risk management

Every step is logged in detail.
"""
import json
import math
import time
from typing import Optional, Dict, List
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
GPT_MODEL = getattr(settings, 'GPT_STRATEGY_MODEL', None) or getattr(settings, 'OPENAI_MODEL', 'gpt-5-mini')
GPT_TEMPERATURE = float(getattr(settings, 'GPT_STRATEGY_TEMPERATURE', 0.2))
GPT_MAX_TOKENS = int(getattr(settings, 'GPT_STRATEGY_MAX_TOKENS', 1200))
GPT_COOLDOWN_SECONDS = int(getattr(settings, 'GPT_STRATEGY_COOLDOWN', 10))

# Reasoning model detection — these models use hidden reasoning tokens
# and require different API parameters (no temperature, no response_format,
# use max_completion_tokens instead of max_tokens, need 4096+ tokens)
REASONING_MODELS = {'gpt-5', 'gpt-5-mini', 'gpt-5-nano', 'gpt-5.1', 'gpt-5.2',
                    'o3', 'o3-mini', 'o4-mini', 'o1', 'o1-mini'}
IS_REASONING_MODEL = any(GPT_MODEL.startswith(prefix) for prefix in REASONING_MODELS)
GPT_REASONING_TOKENS = int(getattr(settings, 'GPT_REASONING_MAX_TOKENS', 4096))

# Model pricing for cost estimation (input $/1M, output $/1M)
MODEL_PRICING = {
    'gpt-5-mini':  (0.25, 2.00),
    'gpt-5-nano':  (0.05, 0.40),
    'gpt-5':       (1.25, 10.00),
    'gpt-5.1':     (1.25, 10.00),
    'gpt-5.2':     (1.75, 14.00),
    'gpt-4.1-mini': (0.40, 1.60),
    'gpt-4.1-nano': (0.10, 0.40),
    'gpt-4.1':     (2.00, 8.00),
}

# Pre-filter thresholds
PRE_FILTER_MIN_CONDITIONS = int(getattr(settings, 'GPT_PRE_FILTER_MIN', 2))

# Conditional trade settings
CONDITIONAL_EXPIRY_SECONDS = int(getattr(settings, 'GPT_CONDITIONAL_EXPIRY', 3600))  # 1 hour
CONDITIONAL_PRICE_DRIFT_MAX = float(getattr(settings, 'GPT_CONDITIONAL_DRIFT', 0.02))  # 2% max price drift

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
    GPT-Powered Trading Strategy v2.0.0 — Full Market Intelligence

    Enriched data sent to GPT:
    - MA7/MA25/MA99 + crossover status
    - EMA9/21/50 + trend alignment
    - RSI, MACD (line+signal+histogram), Stoch K/D
    - BB position/width, ADX with DI+/DI-
    - OBV trend, Volume ratio, VWAP
    - Multi-bar momentum (1/3/5/10 bars)
    - Swing high/low, 15 candles OHLCV
    - Funding rate (current + predicted + direction)
    """

    STRATEGY_VERSION = "2.2.2"  # Multi-Timeframe: Added 4h candle analysis per symbol for true HTF confluence

    # ── CORE UNIVERSE: always scanned every cycle ──────────────────────
    # Comprehensive list: majors, L1/L2, meme, AI, DeFi, new listings,
    # trending coins — everything that can make money.
    # Dynamic scanner coins are ALSO accepted (not limited to this list).
    CORE_UNIVERSE = getattr(settings, 'GPT_UNIVERSE', None) or [
        # ── Majors (high liquidity, tight spreads) ──
        "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT",
        "DOGEUSDT", "ADAUSDT", "AVAXUSDT", "LINKUSDT", "BCHUSDT",
        # ── Hot L1s / L2s ──
        "SUIUSDT", "APTUSDT", "NEARUSDT", "SEIUSDT", "MOVEUSDT",
        "TONUSDT", "ICPUSDT", "HBARUSDT", "DOTUSDT", "XLMUSDT",
        # ── Meme / Culture coins (explosive moves) ──
        "1000PEPEUSDT", "WIFUSDT", "FARTCOINUSDT", "MOODENGUSDT",
        "1000BONKUSDT", "TRUMPUSDT", "PENGUUSDT", "FLOKIUSDT",
        "1000SHIBUSDT", "PUMPUSDT",
        # ── AI / DePIN narrative ──
        "TAOUSDT", "VIRTUALUSDT", "FETUSDT", "RENDERUSDT",
        "WLDUSDT", "ARCUSDT",
        # ── DeFi / Infrastructure ──
        "UNIUSDT", "AAVEUSDT", "ENAUSDT", "CRVUSDT", "LDOUSDT",
        "ONDOUSDT", "STGUSDT",
        # ── Mid-cap movers (good volatility) ──
        "HYPEUSDT", "FILUSDT", "AXSUSDT", "ZROUSDT", "IMXUSDT",
        "MANAUSDT", "LTCUSDT", "ZECUSDT", "XMRUSDT", "DASHUSDT",
        "TRXUSDT", "ARBUSDT", "OPUSDT",
        # ── New / trending listings ──
        "BERAUSDT", "PIPPINUSDT", "RIVERUSDT", "TAKEUSDT",
        "MEUSDT", "ASTERUSDT", "TNSRUSDT", "POWERUSDT",
        "CLOUSDT", "FHEUSDT", "AZTECUSDT", "TOSHIUSDT",
        "LINEAUSDT", "WLFIUSDT", "KITEUSDT", "ESPUSDT",
        "IPUSDT", "DYMUSDT", "TRIAUSDT", "LPTUSDT",
        "ZAMAUSDT", "0GUSDT",
        # ── Extras with decent volume ──
        "DUSKUSDT", "STABLEUSDT", "MYXUSDT", "LITUSDT",
        "XPLUSDT",
    ]

    def __init__(self, exchange=None):
        self.exchange = exchange
        self.indicators = TechnicalIndicators()
        self._client: Optional[OpenAI] = None
        self._last_gpt_call: float = 0
        self._gpt_call_count: int = 0
        self._gpt_errors: int = 0
        self._pending_conditionals: Dict[str, dict] = {}  # symbol -> conditional trade data
        self._conditionals_triggered: int = 0
        self._conditionals_expired: int = 0

        # Market direction caching (1-hour TTL)
        self._market_direction_cache: Optional[dict] = None
        self._market_direction_cache_time: float = 0
        self._market_direction_cache_seconds = 3600  # 1 hour

        # 4h HTF data caching (15-min TTL per symbol)
        self._htf_cache: Dict[str, dict] = {}  # symbol -> 4h analysis
        self._htf_cache_time: Dict[str, float] = {}  # symbol -> timestamp
        self._htf_cache_seconds = 900  # 15 minutes

        api_key = getattr(settings, 'OPENAI_API_KEY', '') or ''
        if api_key:
            self._client = OpenAI(api_key=api_key)
            logger.info(f"{'='*60}")
            logger.info(f"GPTStrategy: OpenAI client CONNECTED")
            logger.info(f"  Model      : {GPT_MODEL}")
            logger.info(f"  Reasoning  : {'YES — using max_completion_tokens=' + str(GPT_REASONING_TOKENS) if IS_REASONING_MODEL else 'NO — standard model'}")
            if not IS_REASONING_MODEL:
                logger.info(f"  Temperature: {GPT_TEMPERATURE}")
                logger.info(f"  Max tokens : {GPT_MAX_TOKENS}")
            logger.info(f"  Cooldown   : {GPT_COOLDOWN_SECONDS}s between calls")
            logger.info(f"  API key    : {api_key[:12]}...{api_key[-4:]}")
            logger.info(f"{'='*60}")
        else:
            logger.warning("GPTStrategy: No OPENAI_API_KEY — will return NEUTRAL for all")

        logger.info(
            f"Initialized {self.get_name()} v{self.STRATEGY_VERSION} "
            f"| pre-filter >= {PRE_FILTER_MIN_CONDITIONS} conditions "
            f"| core universe = {len(self.CORE_UNIVERSE)} coins (+ dynamic scanner)"
        )
        logger.info(f"  Core coins: {', '.join(self.CORE_UNIVERSE[:15])}... +{len(self.CORE_UNIVERSE)-15} more")

    def get_name(self) -> str:
        return "GPT AI Strategy"

    def _detect_market_direction(self) -> dict:
        """
        Detect overall market direction using BTC as proxy.
        Returns: {'direction': 'BULLISH'|'BEARISH'|'NEUTRAL', 'confidence': 0.0-1.0, 'btc_trend': float}
        Cached for 1 hour to minimize API calls.
        """
        # Check cache
        now = time.time()
        if self._market_direction_cache and (now - self._market_direction_cache_time < self._market_direction_cache_seconds):
            return self._market_direction_cache

        try:
            # Fetch BTC 4h candles (last 50 = ~8 days)
            btc_df = self.exchange.get_klines('BTCUSDT', '4h', limit=50)

            if btc_df is None or len(btc_df) < 20:
                return {'direction': 'NEUTRAL', 'confidence': 0.5, 'btc_trend': 0.0, 'btc_price': 0}

            # Extract close prices and calculate EMAs
            close_prices = btc_df['close'].tolist()
            current_price = close_prices[-1]

            def calc_ema(prices, period):
                if len(prices) < period:
                    return sum(prices) / len(prices)
                multiplier = 2 / (period + 1)
                ema = sum(prices[:period]) / period
                for price in prices[period:]:
                    ema = (price * multiplier) + (ema * (1 - multiplier))
                return ema

            ema50 = calc_ema(close_prices, min(50, len(close_prices)))
            ema200 = calc_ema(close_prices, min(200, len(close_prices))) if len(close_prices) >= 20 else ema50

            # Determine direction
            if ema50 > ema200 and current_price > ema50:
                direction = 'BULLISH'
                confidence = min(((current_price - ema200) / ema200) * 10, 1.0)
            elif ema50 < ema200 and current_price < ema50:
                direction = 'BEARISH'
                confidence = min(((ema200 - current_price) / ema200) * 10, 1.0)
            else:
                direction = 'NEUTRAL'
                confidence = 0.5

            btc_trend = (ema50 - ema200) / ema200

            result = {
                'direction': direction,
                'confidence': confidence,
                'btc_trend': btc_trend,
                'btc_price': current_price,
                'ema50': ema50,
                'ema200': ema200,
            }

            # Cache result
            self._market_direction_cache = result
            self._market_direction_cache_time = now
            return result

        except Exception as e:
            logger.error(f"Error detecting market direction: {e}")
            return {'direction': 'NEUTRAL', 'confidence': 0.5, 'btc_trend': 0.0, 'btc_price': 0}

    def _get_htf_analysis(self, symbol: str) -> dict:
        """
        Fetch and analyze 4h candles for the specific symbol.
        Returns: {'trend': 'BULLISH'|'BEARISH'|'NEUTRAL', 'rsi_4h': float, 'macd_4h': str,
                  'support_4h': float, 'resistance_4h': float, 'volume_trend': str, 'last_5_candles': str}
        Cached for 15 minutes per symbol.
        """
        now = time.time()

        # Check cache
        if symbol in self._htf_cache and symbol in self._htf_cache_time:
            if now - self._htf_cache_time[symbol] < self._htf_cache_seconds:
                return self._htf_cache[symbol]

        try:
            # Fetch 4h candles (last 50 = ~8 days)
            df_4h = self.exchange.get_klines(symbol, '4h', limit=50)

            if df_4h is None or len(df_4h) < 20:
                return {
                    'trend': 'NEUTRAL', 'rsi_4h': 50, 'macd_4h': 'neutral',
                    'support_4h': 0, 'resistance_4h': 0, 'volume_trend': 'neutral',
                    'last_5_candles': 'insufficient data'
                }

            # Add technical indicators
            df_4h = TechnicalIndicators.add_all_indicators(df_4h)
            latest_4h = df_4h.iloc[-1]
            prev_4h = df_4h.iloc[-2] if len(df_4h) >= 2 else latest_4h

            # Current price
            current_price = float(latest_4h['close'])

            # Calculate EMAs for trend
            close_prices = df_4h['close'].tolist()

            def calc_ema(prices, period):
                if len(prices) < period:
                    return sum(prices) / len(prices)
                multiplier = 2 / (period + 1)
                ema = sum(prices[:period]) / period
                for price in prices[period:]:
                    ema = (price * multiplier) + (ema * (1 - multiplier))
                return ema

            ema20_4h = calc_ema(close_prices, min(20, len(close_prices)))
            ema50_4h = calc_ema(close_prices, min(50, len(close_prices)))

            # Determine 4h trend
            if current_price > ema20_4h > ema50_4h:
                trend_4h = 'BULLISH'
            elif current_price < ema20_4h < ema50_4h:
                trend_4h = 'BEARISH'
            else:
                trend_4h = 'NEUTRAL'

            # RSI on 4h
            rsi_4h = float(latest_4h.get('rsi', 50))

            # MACD on 4h
            macd_hist_4h = float(latest_4h.get('macd_hist', 0))
            macd_prev_4h = float(prev_4h.get('macd_hist', 0))

            if macd_hist_4h > 0 and macd_hist_4h > macd_prev_4h:
                macd_4h = 'bullish and expanding'
            elif macd_hist_4h > 0 and macd_hist_4h < macd_prev_4h:
                macd_4h = 'bullish but weakening'
            elif macd_hist_4h < 0 and macd_hist_4h < macd_prev_4h:
                macd_4h = 'bearish and expanding'
            elif macd_hist_4h < 0 and macd_hist_4h > macd_prev_4h:
                macd_4h = 'bearish but weakening'
            else:
                macd_4h = 'neutral'

            # Support/Resistance from 4h swing levels (last 20 candles = ~3 days)
            highs_4h = df_4h['high'].tail(20)
            lows_4h = df_4h['low'].tail(20)
            resistance_4h = float(highs_4h.max())
            support_4h = float(lows_4h.min())

            # Volume trend on 4h
            vol_ratio_4h = float(latest_4h.get('volume_ratio', 1.0))
            if vol_ratio_4h >= 1.3:
                volume_trend = 'high (strong conviction)'
            elif vol_ratio_4h <= 0.7:
                volume_trend = 'low (weak conviction)'
            else:
                volume_trend = 'average'

            # Last 5 4h candles for GPT to see structure
            last_5_4h = df_4h.tail(5)
            candles_4h = []
            for _, row in last_5_4h.iterrows():
                o, h, l, c = float(row['open']), float(row['high']), float(row['low']), float(row['close'])
                pct_change = ((c - o) / o * 100)
                candles_4h.append(f"O:{o:.4f} H:{h:.4f} L:{l:.4f} C:{c:.4f} ({pct_change:+.2f}%)")

            result = {
                'trend': trend_4h,
                'rsi_4h': rsi_4h,
                'macd_4h': macd_4h,
                'support_4h': support_4h,
                'resistance_4h': resistance_4h,
                'volume_trend': volume_trend,
                'ema20_4h': ema20_4h,
                'ema50_4h': ema50_4h,
                'last_5_candles': '\n   '.join(candles_4h),
                'current_vs_ema20': ((current_price - ema20_4h) / ema20_4h * 100),
            }

            # Cache result
            self._htf_cache[symbol] = result
            self._htf_cache_time[symbol] = now

            return result

        except Exception as e:
            logger.error(f"Error getting 4h analysis for {symbol}: {e}")
            return {
                'trend': 'NEUTRAL', 'rsi_4h': 50, 'macd_4h': 'neutral',
                'support_4h': 0, 'resistance_4h': 0, 'volume_trend': 'neutral',
                'last_5_candles': 'error fetching data'
            }

    # ────────────────────────────────────────────────────────────────────
    # MAIN PIPELINE
    # ────────────────────────────────────────────────────────────────────
    def analyze(
        self,
        df: pd.DataFrame,
        symbol: str,
        funding_rate: Optional[float] = None,
        predicted_funding: Optional[float] = None,
    ) -> Optional[TradingSignal]:

        if len(df) < 100:
            logger.debug(f"[{symbol}] SKIP — only {len(df)} candles (need 100+)")
            return None

        # v2.2.0: Accept ANY coin — no rigid universe gate.
        # CORE_UNIVERSE defines 'always scan' list; dynamic scanner coins also accepted.

        if 'ema_fast' not in df.columns:
            df = TechnicalIndicators.add_all_indicators(df)

        latest = df.iloc[-1]
        price = float(latest['close'])

        logger.info(f"{'─'*60}")
        logger.info(f"[{symbol}] ANALYZING | Price: ${price:.4f} | Candles: {len(df)}")

        # ── STEP 0: Check pending conditional trades ────────────────────
        conditional_signal = self._check_pending_conditional(df, symbol, funding_rate, predicted_funding)
        if conditional_signal is not None:
            return conditional_signal

        # ── STEP 1: Technical Pre-Filter ────────────────────────────────
        logger.info(f"[{symbol}] STEP 1: Running technical pre-filter...")
        pf = self._pre_filter(df, symbol)

        if not pf.passed:
            logger.info(
                f"[{symbol}] PRE-FILTER FAIL — "
                f"{pf.conditions_met}/{PRE_FILTER_MIN_CONDITIONS} conditions "
                f"(need >= {PRE_FILTER_MIN_CONDITIONS})"
            )
            if pf.reasons:
                logger.info(f"[{symbol}]   Only found: {', '.join(pf.reasons)}")
            else:
                logger.info(f"[{symbol}]   No interesting conditions detected")
            logger.info(f"[{symbol}]   -> Skipping GPT call (saving API cost)")
            return self._neutral_signal(df, symbol, ["Pre-filter: no interesting setup"])

        logger.info(
            f"[{symbol}] PRE-FILTER PASS — "
            f"{pf.conditions_met} conditions met, bias={pf.bias}"
        )
        for i, r in enumerate(pf.reasons, 1):
            logger.info(f"[{symbol}]   {i}. {r}")

        # ── STEP 2: Rate-limit ──────────────────────────────────────────
        if not self._client:
            logger.warning(f"[{symbol}] STEP 2: No OpenAI API key — cannot call GPT")
            return self._neutral_signal(df, symbol, ["No OpenAI key"])

        now = time.time()
        if now - self._last_gpt_call < GPT_COOLDOWN_SECONDS:
            wait = GPT_COOLDOWN_SECONDS - (now - self._last_gpt_call)
            logger.info(f"[{symbol}] STEP 2: Rate-limit — waiting {wait:.1f}s")
            time.sleep(wait)
        else:
            logger.info(f"[{symbol}] STEP 2: Rate-limit OK — proceeding")

        # ── STEP 3: Build context & call GPT ────────────────────────────
        logger.info(f"[{symbol}] STEP 3: Building market context for GPT...")
        try:
            context = self._build_market_context(
                df, symbol, funding_rate, predicted_funding, pf
            )

            # Log the FULL prompt being sent
            logger.info(f"[{symbol}] ┌──── DATA SENT TO GPT ({GPT_MODEL}) ────")
            for line in context.strip().split('\n'):
                logger.info(f"[{symbol}] │ {line}")
            logger.info(f"[{symbol}] └──── END OF PROMPT ────")

            logger.info(f"[{symbol}] Calling GPT API ({GPT_MODEL})...")
            call_start = time.time()
            verdict = self._call_gpt(context, symbol)
            call_duration = time.time() - call_start
            self._last_gpt_call = time.time()
            self._gpt_call_count += 1

            logger.info(
                f"[{symbol}] GPT responded in {call_duration:.1f}s "
                f"(total calls: {self._gpt_call_count}, errors: {self._gpt_errors})"
            )

        except Exception as e:
            logger.error(f"[{symbol}] STEP 3: GPT CALL FAILED: {e}")
            self._gpt_errors += 1
            logger.error(f"[{symbol}]   Total errors so far: {self._gpt_errors}")
            return self._neutral_signal(df, symbol, [f"GPT error: {e}"])

        # ── STEP 4: Convert verdict → TradingSignal ────────────────────
        logger.info(f"[{symbol}] STEP 4: Converting GPT verdict to trading signal...")
        signal = self._verdict_to_signal(verdict, df, symbol)

        if signal and signal.signal_type != SignalType.NEUTRAL:
            logger.info(f"[{symbol}] {'='*50}")
            logger.info(f"[{symbol}] TRADE SIGNAL GENERATED: {signal.signal_type.name}")
            logger.info(f"[{symbol}]   Entry : ${signal.entry_price:.4f}")
            logger.info(
                f"[{symbol}]   SL    : ${signal.stop_loss:.4f} "
                f"({abs(signal.stop_loss - signal.entry_price) / signal.entry_price * 100:.2f}%)"
            )
            logger.info(
                f"[{symbol}]   TP    : ${signal.take_profit:.4f} "
                f"({abs(signal.take_profit - signal.entry_price) / signal.entry_price * 100:.2f}%)"
            )
            logger.info(f"[{symbol}]   Strength: {signal.strength:.2f}")
            logger.info(f"[{symbol}]   Reasons : {' | '.join(signal.reasons)}")
            logger.info(f"[{symbol}] {'='*50}")
        else:
            reason = signal.reasons[0] if signal and signal.reasons else 'neutral'
            logger.info(f"[{symbol}] NO TRADE — {reason}")

        return signal

    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        return True

    # ════════════════════════════════════════════════════════════════════
    # PRE-FILTER
    # ════════════════════════════════════════════════════════════════════
    def _pre_filter(self, df: pd.DataFrame, symbol: str) -> PreFilterResult:
        """
        Lightweight technical gate — 8 conditions checked.
        """
        latest = df.iloc[-1]
        prev2 = df.iloc[-3] if len(df) >= 3 else latest

        reasons: List[str] = []
        long_hints = 0
        short_hints = 0

        rsi = float(latest.get('rsi', 50))
        bb_pos = float(latest.get('bb_position', 0.5))
        vol_ratio = float(latest.get('volume_ratio', 1.0))
        pct5 = float(latest.get('price_change_5', 0))
        trend = int(latest.get('trend', 0))
        macd_now = float(latest.get('macd_hist', 0))
        macd_prev = float(prev2.get('macd_hist', 0))
        stoch_k = float(latest.get('stoch_k', 50))
        adx = float(latest.get('adx', 0))

        logger.info(
            f"[{symbol}]   Indicators: RSI={rsi:.1f} BB={bb_pos:.3f} "
            f"Vol={vol_ratio:.2f}x Pct5={pct5:.2f}% Trend={trend} "
            f"MACD_H={macd_now:.6f} StochK={stoch_k:.1f} ADX={adx:.1f}"
        )

        # 1. RSI
        if rsi < 30:
            reasons.append(f"RSI oversold ({rsi:.1f})")
            long_hints += 1
        elif rsi > 70:
            reasons.append(f"RSI overbought ({rsi:.1f})")
            short_hints += 1

        # 2. Bollinger Band position
        if bb_pos < 0.05:
            reasons.append(f"Near lower BB ({bb_pos:.2f})")
            long_hints += 1
        elif bb_pos > 0.95:
            reasons.append(f"Near upper BB ({bb_pos:.2f})")
            short_hints += 1

        # 3. Volume spike
        if vol_ratio >= 1.8:
            reasons.append(f"Volume spike ({vol_ratio:.1f}x)")

        # 4. Strong short-term momentum
        if pct5 >= 1.5:
            reasons.append(f"Strong up-move 5bar ({pct5:.2f}%)")
            long_hints += 1
        elif pct5 <= -1.5:
            reasons.append(f"Strong down-move 5bar ({pct5:.2f}%)")
            short_hints += 1

        # 5. EMA alignment
        if trend == 1:
            reasons.append("EMA bullish alignment")
            long_hints += 1
        elif trend == -1:
            reasons.append("EMA bearish alignment")
            short_hints += 1

        # 6. MACD histogram flip
        if macd_prev <= 0 < macd_now:
            reasons.append("MACD hist flipped bullish")
            long_hints += 1
        elif macd_prev >= 0 > macd_now:
            reasons.append("MACD hist flipped bearish")
            short_hints += 1

        # 7. Stochastic extreme
        if stoch_k < 15:
            reasons.append(f"Stochastic oversold ({stoch_k:.1f})")
            long_hints += 1
        elif stoch_k > 85:
            reasons.append(f"Stochastic overbought ({stoch_k:.1f})")
            short_hints += 1

        # 8. Strong ADX
        if adx >= 30:
            reasons.append(f"Strong trend (ADX {adx:.1f})")

        conditions_met = len(reasons)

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
        latest = df.iloc[-1]
        prev = df.iloc[-2] if len(df) >= 2 else latest
        price = float(latest['close'])
        atr = float(latest.get('atr', price * 0.01))
        atr_pct = float(latest.get('atr_pct', 1.0))

        # ── Moving averages (MA7, MA25, MA99) ──
        close_series = df['close']
        ma7 = float(close_series.rolling(7).mean().iloc[-1]) if len(df) >= 7 else price
        ma25 = float(close_series.rolling(25).mean().iloc[-1]) if len(df) >= 25 else price
        ma99 = float(close_series.rolling(99).mean().iloc[-1]) if len(df) >= 99 else price

        ma7_vs_ma25 = "ABOVE" if ma7 > ma25 else "BELOW"
        ma25_vs_ma99 = "ABOVE" if ma25 > ma99 else "BELOW"
        price_vs_ma99 = "ABOVE" if price > ma99 else "BELOW"

        # MA crossover detection
        if len(df) >= 26:
            prev_ma7 = float(close_series.rolling(7).mean().iloc[-2])
            prev_ma25 = float(close_series.rolling(25).mean().iloc[-2])
            if prev_ma7 <= prev_ma25 and ma7 > ma25:
                ma_cross = "MA7 just CROSSED ABOVE MA25 (bullish crossover!)"
            elif prev_ma7 >= prev_ma25 and ma7 < ma25:
                ma_cross = "MA7 just CROSSED BELOW MA25 (bearish crossover!)"
            else:
                ma_cross = "No recent MA crossover"
        else:
            ma_cross = "Insufficient data"

        # ── EMAs ──
        ema9 = float(latest.get('ema_fast', price))
        ema21 = float(latest.get('ema_medium', price))
        ema50 = float(latest.get('ema_slow', price))
        trend = int(latest.get('trend', 0))

        # ── RSI ──
        rsi = float(latest.get('rsi', 50))

        # ── MACD ──
        macd_line = float(latest.get('macd', 0))
        macd_signal = float(latest.get('macd_signal', 0))
        macd_hist = float(latest.get('macd_hist', 0))
        prev_macd_hist = float(prev.get('macd_hist', 0))
        macd_expanding = "expanding" if abs(macd_hist) > abs(prev_macd_hist) else "contracting"

        # ── Bollinger Bands ──
        bb_upper = float(latest.get('bb_upper', price * 1.02))
        bb_middle = float(latest.get('bb_middle', price))
        bb_lower = float(latest.get('bb_lower', price * 0.98))
        bb_pos = float(latest.get('bb_position', 0.5))
        bb_width = float(latest.get('bb_width', 0))

        # ── ADX with DI lines ──
        adx = float(latest.get('adx', 0))
        try:
            import ta as ta_lib
            di_plus = float(ta_lib.trend.adx_pos(df['high'], df['low'], df['close'], window=14).iloc[-1])
            di_minus = float(ta_lib.trend.adx_neg(df['high'], df['low'], df['close'], window=14).iloc[-1])
        except Exception:
            di_plus = 0.0
            di_minus = 0.0

        # ── Stochastic ──
        stoch_k = float(latest.get('stoch_k', 50))
        stoch_d = float(latest.get('stoch_d', 50))

        # ── Volume ──
        vol_ratio = float(latest.get('volume_ratio', 1.0))
        current_vol = float(latest.get('volume', 0))
        vol_ma = float(latest.get('volume_ma', current_vol)) if latest.get('volume_ma') else current_vol

        # ── OBV trend ──
        obv = float(latest.get('obv', 0))
        obv_ema = float(latest.get('obv_ema', obv))
        obv_trend = "RISING (bullish flow)" if obv > obv_ema else "FALLING (bearish flow)"

        # ── VWAP ──
        try:
            import ta as ta_lib
            vwap = float(ta_lib.volume.volume_weighted_average_price(
                df['high'], df['low'], df['close'], df['volume']
            ).iloc[-1])
        except Exception:
            vwap = price

        # ── Price momentum multi-bar ──
        pct1 = float(latest.get('price_change_1', 0))
        pct5 = float(latest.get('price_change_5', 0))
        pct3 = float(close_series.pct_change(3).iloc[-1] * 100) if len(df) >= 4 else 0
        pct10 = float(latest.get('price_change_10', 0)) if 'price_change_10' in latest.index else 0

        # ── Range ──
        high_20 = float(df['high'].tail(20).max())
        low_20 = float(df['low'].tail(20).min())
        range_20 = (high_20 - low_20) / low_20 * 100
        high_50 = float(df['high'].tail(50).max()) if len(df) >= 50 else high_20
        low_50 = float(df['low'].tail(50).min()) if len(df) >= 50 else low_20

        # ── Swing points ──
        highs = df['high'].tail(20)
        lows = df['low'].tail(20)
        swing_high = float(highs.max())
        swing_high_bars = int(len(highs) - highs.values.argmax() - 1)
        swing_low = float(lows.min())
        swing_low_bars = int(len(lows) - lows.values.argmin() - 1)

        # ── 15 candles ──
        recent = df.tail(15)
        candles = []
        for _, row in recent.iterrows():
            candles.append(
                f"{float(row['open']):.4f} {float(row['high']):.4f} "
                f"{float(row['low']):.4f} {float(row['close']):.4f} "
                f"V={float(row['volume']):,.0f}"
            )

        # ── Funding ──
        funding_str = f"{funding_rate*100:.4f}%" if funding_rate is not None else "N/A"
        pred_str = f"{predicted_funding*100:.4f}%" if predicted_funding is not None else "N/A"
        if funding_rate is not None:
            if funding_rate > 0.0005:
                fund_note = "Crowded longs — potential long squeeze"
            elif funding_rate < -0.0005:
                fund_note = "Crowded shorts — potential short squeeze"
            else:
                fund_note = "Neutral — no crowding signal"
        else:
            fund_note = "N/A"

        context = f"""## {symbol} — FULL MARKET SNAPSHOT

### Current State
- Price: {price:.6f}
- ATR(14): {atr:.6f} ({atr_pct:.2f}%)
- VWAP: {vwap:.6f} (price {'above' if price > vwap else 'below'} VWAP)
- 20-bar range: {low_20:.6f} - {high_20:.6f} ({range_20:.2f}%)
- 50-bar range: {low_50:.6f} - {high_50:.6f}

### Moving Averages
- MA7: {ma7:.6f} (price {'+' if price > ma7 else ''}{((price-ma7)/ma7*100):.2f}%)
- MA25: {ma25:.6f} (price {'+' if price > ma25 else ''}{((price-ma25)/ma25*100):.2f}%)
- MA99: {ma99:.6f} (price {'+' if price > ma99 else ''}{((price-ma99)/ma99*100):.2f}%)
- MA7 vs MA25: {ma7_vs_ma25} | MA25 vs MA99: {ma25_vs_ma99} | Price vs MA99: {price_vs_ma99}
- Crossover: {ma_cross}
- EMA9: {ema9:.6f} | EMA21: {ema21:.6f} | EMA50: {ema50:.6f}
- EMA Trend: {trend} (1=up, -1=down, 0=neutral)

### Momentum Indicators
- RSI(14): {rsi:.1f}
- MACD Line: {macd_line:.6f} | Signal: {macd_signal:.6f}
- MACD Histogram: {macd_hist:.6f} ({macd_expanding})
- Stoch %K: {stoch_k:.1f} | %D: {stoch_d:.1f}
- ADX: {adx:.1f} | +DI: {di_plus:.1f} | -DI: {di_minus:.1f}

### Volatility
- BB Upper: {bb_upper:.6f} | Middle: {bb_middle:.6f} | Lower: {bb_lower:.6f}
- BB Position: {bb_pos:.3f} (0=lower, 1=upper)
- BB Width: {bb_width:.4f}

### Volume Analysis
- Volume: {current_vol:,.0f} | MA(20): {vol_ma:,.0f}
- Volume Ratio: {vol_ratio:.2f}x {'(ABOVE avg)' if vol_ratio >= 1.0 else '(below avg)'}
- OBV: {obv:,.0f} - {obv_trend}

### Price Action
- 1-bar: {pct1:+.2f}% | 3-bar: {pct3:+.2f}% | 5-bar: {pct5:+.2f}% | 10-bar: {pct10:+.2f}%
- Swing High: {swing_high:.6f} ({swing_high_bars} bars ago)
- Swing Low: {swing_low:.6f} ({swing_low_bars} bars ago)

### Funding Rate
- Current: {funding_str} | Predicted: {pred_str}
- {fund_note}

### Pre-Filter
- Conditions: {pf.conditions_met} | Bias: {pf.bias}
- Signals: {', '.join(pf.reasons)}

### Last 15 Candles (15m O H L C V)
{chr(10).join(candles)}
"""

        # Add market direction
        market_dir = self._detect_market_direction()
        context += f"""
### Market Direction (BTC 4h Analysis)
- Direction: {market_dir['direction']} (confidence: {market_dir['confidence']:.0%})
- BTC Price: ${market_dir['btc_price']:,.2f}
- BTC Trend: {market_dir['btc_trend']:+.2%} (EMA50 vs EMA200)
- Interpretation: {'Bullish market environment' if market_dir['direction'] == 'BULLISH' else 'Bearish market environment' if market_dir['direction'] == 'BEARISH' else 'Neutral/choppy market'}
"""

        # Add 4h analysis for THIS specific symbol
        htf = self._get_htf_analysis(symbol)
        context += f"""
### {symbol} — 4h Higher Timeframe Analysis
- 4h Trend: {htf['trend']} (EMA20: ${htf['ema20_4h']:.4f}, EMA50: ${htf['ema50_4h']:.4f})
- Price vs 4h EMA20: {htf['current_vs_ema20']:+.2f}%
- 4h RSI: {htf['rsi_4h']:.1f}
- 4h MACD: {htf['macd_4h']}
- 4h Volume: {htf['volume_trend']}
- 4h Key Levels: Support ${htf['support_4h']:.4f} | Resistance ${htf['resistance_4h']:.4f}
- Last 5 4h Candles:
   {htf['last_5_candles']}

**Multi-Timeframe Confluence Check:**
- BTC Macro: {market_dir['direction']} | {symbol} 4h: {htf['trend']} | 15m Setup: {pf.bias}
- Alignment: {'✓ STRONG' if (market_dir['direction'] == 'BULLISH' and htf['trend'] == 'BULLISH' and pf.bias == 'LONG') or (market_dir['direction'] == 'BEARISH' and htf['trend'] == 'BEARISH' and pf.bias == 'SHORT') else '⚠ MIXED - counter-trend trade requires stronger confluence'}
"""

        # Add current open positions
        from risk.risk_manager import RiskManager
        try:
            rm = RiskManager(getattr(settings, 'STARTING_CAPITAL', 50))
            open_positions = rm.open_positions

            if open_positions:
                context += f"\n### Current Open Positions ({len(open_positions)} active)\n"
                for sym, pos in open_positions.items():
                    current_price = self.exchange.get_current_price(sym) if sym != symbol else price
                    pnl_pct = ((current_price - pos['entry_price']) / pos['entry_price'] * 100) * (1 if pos['side'] == 'LONG' else -1)

                    context += f"""- {sym}: {pos['side']} | Entry: ${pos['entry_price']:.4f} | Current: ${current_price:.4f} | PnL: {pnl_pct:+.2f}%
  SL: ${pos['stop_loss']:.4f} | TP: ${pos['take_profit']:.4f} | Size: {pos['quantity']}
"""
            else:
                context += "\n### Current Open Positions\n- None (portfolio empty)\n"
        except Exception as e:
            logger.warning(f"Could not fetch open positions: {e}")
            context += "\n### Current Open Positions\n- Unable to fetch\n"

        context += f"""
### Trading Parameters
- Leverage: {settings.LEVERAGE}x | Risk: {settings.RISK_PER_TRADE}% | TF: {settings.PRIMARY_TIMEFRAME}

### Decision Authority
YOU have the FINAL decision-making authority. The market direction and open positions are provided as CONTEXT ONLY.
You must make your own independent analysis and decision. Do NOT blindly follow market direction - if you see a strong counter-trend setup with proper risk management, you can take it.
"""

        return context

    def _get_system_prompt(self) -> str:
        return """You are an elite cryptocurrency perpetual futures trader with 10+ years of experience.
You analyse ALL available technical data and make precise BUY/SELL/HOLD decisions.

## YOUR RULES
1. You trade Binance USDT-M perpetual futures on the 15-minute timeframe.
2. You MUST be selective - only call BUY or SELL when you see a clear, high-probability setup.
3. Risk management is paramount: always define a stop-loss and take-profit.

4. Consider ALL of these factors in your analysis:

   **MARKET STRUCTURE (Critical)**
   - Break of Structure (BOS): Price breaking recent swing high/low indicates trend continuation
   - Change of Character (CHoCH): Failed to make new high/low suggests potential reversal
   - Trend context: Identify if we're in uptrend (higher highs/lows) or downtrend (lower highs/lows)
   - Recent swing levels provided in data - watch for breaks or rejections

   **LIQUIDITY ZONES**
   - Previous swing highs/lows act as liquidity magnets where stops cluster
   - Price often reacts strongly at these zones (rejection or breakout)
   - Consider if price is approaching, testing, or breaking key liquidity levels
   - Recent highs/lows are provided - use these as key decision points

   **HIGHER TIMEFRAME BIAS (HTF Context)**
   - You are provided BOTH: BTC 4h macro direction AND this symbol's 4h candles/indicators
   - Symbol 4h Trend: Most important - if 4h is BULLISH, favor 15m long setups; if BEARISH, favor 15m short setups
   - Multi-Timeframe Alignment: BTC macro + Symbol 4h + 15m setup all aligned = HIGHEST probability
   - 4h Support/Resistance: Use these as your primary SL/TP levels (more reliable than 15m levels)
   - 4h RSI & MACD: If 4h momentum confirms 15m setup = strong confluence
   - Counter-4h trades: If 15m signal OPPOSES 4h trend, you need EXCEPTIONAL confluence (CHoCH + liquidity sweep + 3+ indicators + high volume)

   **TECHNICAL INDICATORS (Confirmation Layer)**
   a) Moving Average alignment: MA7/MA25/MA99 crossovers are KEY signals
      - MA7 crossing ABOVE MA25 while price > MA99 = strong bullish
      - MA7 crossing BELOW MA25 while price < MA99 = strong bearish
      - Price above all MAs = uptrend; below all = downtrend
   b) RSI: <30 oversold (potential long), >70 overbought (potential short)
      - Divergence: Price makes new high but RSI doesn't = bearish; opposite = bullish
   c) MACD: histogram direction + line vs signal crossover
   d) Bollinger Bands: position + squeeze/expansion (squeeze = volatility compression)
   e) Volume: ratio >= 1.3 = confirmed move; low volume = unreliable
   f) ADX + DI: ADX>25 = trending; +DI>-DI = bullish, -DI>+DI = bearish
   g) Stochastic: extremes + %K/%D crossover
   h) OBV trend: confirms or diverges from price action
   i) Price vs VWAP: above = bullish bias; below = bearish bias

   **MARKET CONDITIONS**
   - Funding rate: positive = crowded longs (fade rallies); negative = crowded shorts (fade dips)
   - Volatility (ATR): High ATR = wider stops needed; Low ATR = tight range, wait for breakout
   - Candle patterns: engulfing, doji, hammers from OHLCV data

   **PORTFOLIO AWARENESS**
   - Open Positions: You'll be shown existing trades with their PnL, SL, TP
   - Make independent decisions per setup - don't avoid good trades just because you have positions
   - Consider correlation: if already long 3 coins and all pumping, be more selective on new longs

5. **YOU HAVE FINAL DECISION AUTHORITY**
   - All inputs (market direction, open positions, HTF bias) are CONTEXT, not commands
   - You CAN take counter-trend trades if you identify strong setups with proper risk management
   - Trust your analysis - if you see a high-probability setup, take it

6. **Decision Framework** (Use this mental model, but trust your judgment):
   - PERFECT ALIGNMENT: BTC bullish + 4h bullish + 15m long setup + BOS + volume = 70%+ confidence (BEST trades)
   - GOOD ALIGNMENT: 4h trend + 15m setup same direction + MA confluence + volume = 60%+ confidence
   - MIXED: 4h bullish but 15m short signal (or vice versa) = Needs CHoCH + liquidity sweep + 3+ indicators (50-60% max)
   - CHOPPY: 4h neutral/ranging + 15m unclear = HOLD until clear breakout of 4h support/resistance

7. If indicators conflict or the setup is marginal, respond with HOLD and specify trigger conditions.

## RESPONSE FORMAT (strict JSON)
{
  "decision": "BUY" or "SELL" or "HOLD",
  "confidence": 0.0 to 1.0,
  "reasoning": "Detailed explanation covering: market structure (BOS/CHoCH), HTF bias alignment, key liquidity levels, indicator confluence, and why you're confident in this setup",
  "stop_loss_pct": 0.5 to 3.0,
  "take_profit_pct": 1.0 to 5.0,
  "strength": 0.0 to 1.0,
  "key_levels": {"support": 0.0, "resistance": 0.0},
  "risk_notes": "Specific risks (e.g., 'Counter-HTF trade', 'Low volume', 'Crowded positioning via funding')",
  "trigger_conditions": "If HOLD, what exact conditions would trigger BUY/SELL (e.g., 'BUY if MA7 crosses MA25 AND volume > 1.5x AND price breaks $X resistance', 'SELL if RSI breaks 70 AND MACD turns negative AND price rejects $Y')"
}

## IMPORTANT REMINDERS
- BE SELECTIVE. High-probability setups only. When in doubt, HOLD.
- **4h Trend is King**: If 4h trend opposes your 15m signal, you need EXCEPTIONAL confluence to take the trade.
- **Use 4h Levels**: Prefer 4h support/resistance for SL/TP placement over 15m levels (more reliable, less noise).
- Structure > Indicators. If 4h structure is unclear (choppy, no clear trend), wait for clarity.
- Volume MUST confirm moves (>= 1.3x preferred). Low volume breakouts = fakeouts.
- **Multi-TF Confluence = Best Trades**: BTC + 4h + 15m all aligned = highest win rate setups.
- Stop-loss: Below 4h swing low (longs) or above 4h swing high (shorts) when possible.
- Take-profit: Target 4h resistance (longs) or 4h support (shorts) for primary TP.
- Consider funding: Negative funding + bearish 4h + bearish 15m = triple conviction short.
- ALWAYS respond with valid JSON only. No text outside the JSON object."""

    def _call_gpt(self, context: str, symbol: str) -> Dict:
        if not self._client:
            return {"decision": "HOLD", "confidence": 0, "reasoning": "No API key"}

        # Build API kwargs based on model type
        kwargs = dict(
            model=GPT_MODEL,
            messages=[
                {"role": "system", "content": self._get_system_prompt()},
                {"role": "user", "content": context},
            ],
        )

        if IS_REASONING_MODEL:
            # Reasoning models (gpt-5-*, o-series):
            #   - Use max_completion_tokens (NOT max_tokens)
            #   - Need 4096+ tokens (reasoning tokens are hidden but consume budget)
            #   - Do NOT support temperature or response_format
            kwargs['max_completion_tokens'] = GPT_REASONING_TOKENS
            logger.info(
                f"[{symbol}] Sending to REASONING model {GPT_MODEL} "
                f"| max_completion_tokens={GPT_REASONING_TOKENS}"
            )
        else:
            # Non-reasoning models (gpt-4.1-*):
            #   - Use max_tokens, temperature, response_format normally
            kwargs['temperature'] = GPT_TEMPERATURE
            kwargs['max_tokens'] = GPT_MAX_TOKENS
            kwargs['response_format'] = {"type": "json_object"}
            logger.info(
                f"[{symbol}] Sending to model {GPT_MODEL} "
                f"| temp={GPT_TEMPERATURE} | max_tokens={GPT_MAX_TOKENS}"
            )

        response = self._client.chat.completions.create(**kwargs)

        raw = response.choices[0].message.content

        # Handle empty content (reasoning model used all tokens for thinking)
        if not raw or not raw.strip():
            reasoning_tokens = 0
            if hasattr(response.usage, 'completion_tokens_details') and response.usage.completion_tokens_details:
                details = response.usage.completion_tokens_details
                if hasattr(details, 'reasoning_tokens'):
                    reasoning_tokens = details.reasoning_tokens or 0
            logger.warning(
                f"[{symbol}] GPT returned EMPTY content! "
                f"(reasoning tokens used: {reasoning_tokens}/{GPT_REASONING_TOKENS}) "
                f"— model spent all budget on hidden reasoning. "
                f"Increase GPT_REASONING_MAX_TOKENS or use a non-reasoning model."
            )
            return {"decision": "HOLD", "confidence": 0, "reasoning": "Model returned empty (reasoning budget exhausted)"}

        # Log token usage & cost
        usage = response.usage
        if usage:
            reasoning_tokens = 0
            if hasattr(usage, 'completion_tokens_details') and usage.completion_tokens_details:
                details = usage.completion_tokens_details
                if hasattr(details, 'reasoning_tokens'):
                    reasoning_tokens = details.reasoning_tokens or 0
            visible_tokens = usage.completion_tokens - reasoning_tokens

            logger.info(
                f"[{symbol}] Token usage: "
                f"input={usage.prompt_tokens}, "
                f"output={usage.completion_tokens} "
                f"(reasoning={reasoning_tokens}, visible={visible_tokens}), "
                f"total={usage.total_tokens}"
            )
            # Use actual model pricing
            price_in, price_out = MODEL_PRICING.get(GPT_MODEL, (0.40, 1.60))
            cost_in = (usage.prompt_tokens / 1_000_000) * price_in
            cost_out = (usage.completion_tokens / 1_000_000) * price_out
            logger.info(
                f"[{symbol}] Estimated cost: "
                f"${cost_in + cost_out:.6f} "
                f"(in=${cost_in:.6f}, out=${cost_out:.6f})"
            )

        # Log raw GPT response
        logger.info(f"[{symbol}] ┌──── GPT RAW RESPONSE ────")
        for line in raw.strip().split('\n'):
            logger.info(f"[{symbol}] │ {line}")
        logger.info(f"[{symbol}] └──── END RESPONSE ────")

        # Reasoning models may wrap JSON in markdown fences or add preamble text
        json_str = raw.strip()
        if '```' in json_str:
            # Extract content between code fences
            lines = json_str.split('\n')
            inside = False
            extracted = []
            for line in lines:
                if line.strip().startswith('```'):
                    inside = not inside
                    continue
                if inside:
                    extracted.append(line)
            if extracted:
                json_str = '\n'.join(extracted)
        # Also try extracting first { ... } block if there's text before JSON
        if not json_str.startswith('{'):
            start = json_str.find('{')
            end = json_str.rfind('}')
            if start != -1 and end != -1:
                json_str = json_str[start:end+1]

        verdict = json.loads(json_str)

        # Log parsed verdict
        decision = verdict.get('decision', 'UNKNOWN')
        confidence = verdict.get('confidence', 0)
        reasoning = verdict.get('reasoning', '')
        sl_pct = verdict.get('stop_loss_pct', 'N/A')
        tp_pct = verdict.get('take_profit_pct', 'N/A')
        strength = verdict.get('strength', 'N/A')
        risk_notes = verdict.get('risk_notes', '')
        key_levels = verdict.get('key_levels', {})

        logger.info(f"[{symbol}] GPT VERDICT:")
        logger.info(f"[{symbol}]   Decision   : {decision}")
        if isinstance(confidence, (int, float)):
            logger.info(f"[{symbol}]   Confidence : {confidence:.0%}")
        else:
            logger.info(f"[{symbol}]   Confidence : {confidence}")
        logger.info(f"[{symbol}]   Strength   : {strength}")
        logger.info(f"[{symbol}]   SL %       : {sl_pct}%")
        logger.info(f"[{symbol}]   TP %       : {tp_pct}%")
        logger.info(f"[{symbol}]   Reasoning  : {reasoning}")
        if risk_notes:
            logger.info(f"[{symbol}]   Risk notes : {risk_notes}")
        if key_levels:
            logger.info(
                f"[{symbol}]   Support    : {key_levels.get('support', 'N/A')} | "
                f"Resistance : {key_levels.get('resistance', 'N/A')}"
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
        decision = verdict.get("decision", "HOLD").upper().strip()
        confidence = float(verdict.get("confidence", 0))
        reasoning = verdict.get("reasoning", "")
        strength = float(verdict.get("strength", confidence))

        latest = df.iloc[-1]
        price = float(latest['close'])
        atr = float(latest.get('atr', price * 0.01))
        if not math.isfinite(atr) or atr <= 0:
            atr = price * 0.01

        min_conf = float(getattr(settings, 'GPT_MIN_CONFIDENCE', 0.60))
        if confidence < min_conf:
            logger.info(
                f"[{symbol}] REJECTED — confidence {confidence:.0%} < "
                f"minimum {min_conf:.0%}"
            )
            return self._neutral_signal(
                df, symbol, [f"GPT {decision} low confidence ({confidence:.0%})"]
            )

        if decision == "HOLD":
            logger.info(f"[{symbol}] GPT says HOLD — no trade")
            logger.info(f"[{symbol}]   Reason: {reasoning[:120]}")
            # Save trigger conditions for conditional trade system
            trigger_conditions = verdict.get("trigger_conditions", "")
            if trigger_conditions and isinstance(trigger_conditions, str) and len(trigger_conditions) > 10:
                self._save_conditional(symbol, verdict, df)
            return self._neutral_signal(
                df, symbol, [f"GPT says HOLD: {reasoning[:80]}"]
            )

        if decision == "BUY":
            signal_type = SignalType.LONG
        elif decision == "SELL":
            signal_type = SignalType.SHORT
        else:
            logger.warning(f"[{symbol}] GPT returned unknown decision '{decision}'")
            return self._neutral_signal(
                df, symbol, [f"GPT unknown decision: {decision}"]
            )

        # SL / TP from GPT or defaults
        sl_pct = float(verdict.get("stop_loss_pct", 0)) / 100
        tp_pct = float(verdict.get("take_profit_pct", 0)) / 100

        sl_source = "GPT"
        tp_source = "GPT"

        if sl_pct <= 0 or sl_pct > 0.05:
            sl_pct = DEFAULT_SL_ATR_MULT * atr / price
            sl_source = f"ATR default ({DEFAULT_SL_ATR_MULT}x)"
        if tp_pct <= 0 or tp_pct > 0.10:
            tp_pct = DEFAULT_TP_ATR_MULT * atr / price
            tp_source = f"ATR default ({DEFAULT_TP_ATR_MULT}x)"

        logger.info(
            f"[{symbol}] SL source: {sl_source} ({sl_pct*100:.2f}%) | "
            f"TP source: {tp_source} ({tp_pct*100:.2f}%)"
        )

        if signal_type == SignalType.LONG:
            stop_loss = price * (1 - sl_pct)
            take_profit = price * (1 + tp_pct)
        else:
            stop_loss = price * (1 + sl_pct)
            take_profit = price * (1 - tp_pct)

        risk_notes = verdict.get("risk_notes", "")
        reasons = [
            f"GPT {decision} (conf={confidence:.0%})",
            reasoning[:100],
        ]
        if risk_notes:
            reasons.append(f"Risk: {risk_notes[:60]}")

        return TradingSignal(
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

    # ════════════════════════════════════════════════════════════════════
    # CONDITIONAL TRADE SYSTEM
    # ════════════════════════════════════════════════════════════════════
    def _save_conditional(self, symbol: str, verdict: Dict, df: pd.DataFrame) -> None:
        """Save GPT HOLD trigger_conditions for future evaluation."""
        latest = df.iloc[-1]
        price = float(latest['close'])
        trigger_conditions = verdict.get("trigger_conditions", "")

        # Store market snapshot at time of HOLD for drift detection
        conditional = {
            "symbol": symbol,
            "trigger_conditions": trigger_conditions,
            "reasoning": verdict.get("reasoning", ""),
            "confidence": float(verdict.get("confidence", 0)),
            "sl_pct": float(verdict.get("stop_loss_pct", 0)),
            "tp_pct": float(verdict.get("take_profit_pct", 0)),
            "strength": float(verdict.get("strength", verdict.get("confidence", 0))),
            "key_levels": verdict.get("key_levels", {}),
            "risk_notes": verdict.get("risk_notes", ""),
            "timestamp": time.time(),
            "saved_price": price,
            "saved_rsi": float(latest.get('rsi', 50)),
            "saved_trend": int(latest.get('trend', 0)),
            "saved_macd_hist": float(latest.get('macd_hist', 0)),
            "saved_adx": float(latest.get('adx', 0)),
        }

        self._pending_conditionals[symbol] = conditional
        logger.info(f"[{symbol}] 📋 CONDITIONAL SAVED — will auto-check on future scans")
        logger.info(f"[{symbol}]   Price at save: ${price:.4f}")
        logger.info(f"[{symbol}]   Triggers: {trigger_conditions[:150]}")
        logger.info(f"[{symbol}]   Expires in: {CONDITIONAL_EXPIRY_SECONDS}s ({CONDITIONAL_EXPIRY_SECONDS//60} min)")
        logger.info(f"[{symbol}]   Pending conditionals: {len(self._pending_conditionals)}")

    def _check_pending_conditional(
        self,
        df: pd.DataFrame,
        symbol: str,
        funding_rate: Optional[float] = None,
        predicted_funding: Optional[float] = None,
    ) -> Optional[TradingSignal]:
        """
        Check if a pending conditional trade should trigger.
        Returns a TradingSignal if conditions are met, None to continue normal flow.
        """
        if symbol not in self._pending_conditionals:
            return None

        cond = self._pending_conditionals[symbol]
        now = time.time()
        age = now - cond["timestamp"]

        # ── Expiry check ──
        if age > CONDITIONAL_EXPIRY_SECONDS:
            logger.info(
                f"[{symbol}] ⏰ CONDITIONAL EXPIRED after {age:.0f}s "
                f"(limit: {CONDITIONAL_EXPIRY_SECONDS}s)"
            )
            del self._pending_conditionals[symbol]
            self._conditionals_expired += 1
            return None  # Continue with normal GPT flow

        logger.info(f"[{symbol}] 🔍 CHECKING CONDITIONAL (age: {age:.0f}s / {CONDITIONAL_EXPIRY_SECONDS}s)")
        logger.info(f"[{symbol}]   Trigger: {cond['trigger_conditions'][:150]}")

        latest = df.iloc[-1]
        price = float(latest['close'])
        saved_price = cond["saved_price"]
        price_drift = abs(price - saved_price) / saved_price

        # ── Price drift check — market moved too far ──
        if price_drift > CONDITIONAL_PRICE_DRIFT_MAX:
            logger.info(
                f"[{symbol}] ❌ CONDITIONAL DISCARDED — price drifted {price_drift:.2%} "
                f"(${saved_price:.4f} → ${price:.4f}, max: {CONDITIONAL_PRICE_DRIFT_MAX:.0%})"
            )
            del self._pending_conditionals[symbol]
            return None  # Continue with fresh GPT analysis

        # ── Trend reversal check — market fundamentally changed ──
        current_trend = int(latest.get('trend', 0))
        saved_trend = cond["saved_trend"]
        current_macd_hist = float(latest.get('macd_hist', 0))
        saved_macd_hist = cond["saved_macd_hist"]

        # Trend flipped completely (bullish→bearish or vice versa)
        if saved_trend != 0 and current_trend != 0 and saved_trend != current_trend:
            logger.info(
                f"[{symbol}] ❌ CONDITIONAL DISCARDED — trend reversed "
                f"({saved_trend} → {current_trend})"
            )
            del self._pending_conditionals[symbol]
            return None

        # MACD histogram sign flipped (momentum reversed)
        if saved_macd_hist != 0 and current_macd_hist != 0:
            if (saved_macd_hist > 0) != (current_macd_hist > 0):
                logger.info(
                    f"[{symbol}] ❌ CONDITIONAL DISCARDED — MACD histogram flipped "
                    f"({saved_macd_hist:.6f} → {current_macd_hist:.6f})"
                )
                del self._pending_conditionals[symbol]
                return None

        # ── Evaluate trigger conditions against current market ──
        triggered, trigger_reasons = self._evaluate_trigger_conditions(
            cond["trigger_conditions"], df, symbol
        )

        if not triggered:
            logger.info(
                f"[{symbol}] ⏳ CONDITIONAL NOT YET TRIGGERED — "
                f"conditions not met, keeping for next scan"
            )
            return None  # Keep conditional, skip normal GPT call for this symbol

        # ── Trigger conditions MET! Execute the trade ──
        logger.info(f"[{symbol}] {'='*50}")
        logger.info(f"[{symbol}] ✅ CONDITIONAL TRIGGERED — executing without GPT call!")
        logger.info(f"[{symbol}]   Original triggers: {cond['trigger_conditions'][:120]}")
        logger.info(f"[{symbol}]   Matched: {', '.join(trigger_reasons)}")
        logger.info(f"[{symbol}]   Age: {age:.0f}s | Price drift: {price_drift:.2%}")
        logger.info(f"[{symbol}] {'='*50}")

        # Remove from pending
        del self._pending_conditionals[symbol]
        self._conditionals_triggered += 1

        # Build a synthetic verdict from saved GPT analysis + current conditions
        # Determine direction from trigger analysis
        direction = self._infer_direction_from_triggers(
            cond["trigger_conditions"], trigger_reasons, df
        )

        if direction == "NEUTRAL":
            logger.info(f"[{symbol}] ⚠️ Could not determine direction from triggers — skipping")
            return None

        # Build verdict similar to what GPT would return
        synthetic_verdict = {
            "decision": direction,
            "confidence": min(cond["confidence"] + 0.05, 0.95),  # Slight confidence bump since conditions met
            "reasoning": f"Conditional trigger: {cond['trigger_conditions'][:100]}. Matched: {', '.join(trigger_reasons[:3])}",
            "stop_loss_pct": cond["sl_pct"] if cond["sl_pct"] > 0 else None,
            "take_profit_pct": cond["tp_pct"] if cond["tp_pct"] > 0 else None,
            "strength": min(cond["strength"] + 0.05, 0.95),
            "key_levels": cond["key_levels"],
            "risk_notes": f"Auto-triggered conditional ({age:.0f}s old). {cond['risk_notes']}",
        }

        signal = self._verdict_to_signal(synthetic_verdict, df, symbol)
        if signal and signal.signal_type != SignalType.NEUTRAL:
            signal.reasons.insert(0, f"⚡ CONDITIONAL TRIGGER (saved {age:.0f}s ago)")
        return signal

    def _evaluate_trigger_conditions(
        self,
        trigger_text: str,
        df: pd.DataFrame,
        symbol: str,
    ) -> tuple:
        """
        Parse GPT's trigger_conditions text and check against current indicators.
        Returns (triggered: bool, reasons: list[str]).

        GPT trigger conditions are natural language like:
        "RSI drops below 30", "Price breaks above MA25", "Volume spike above 1.5x",
        "MACD histogram turns positive", "Price reaches 1.3200 support"
        """
        latest = df.iloc[-1]
        price = float(latest['close'])
        rsi = float(latest.get('rsi', 50))
        vol_ratio = float(latest.get('volume_ratio', 1.0))
        macd_hist = float(latest.get('macd_hist', 0))
        stoch_k = float(latest.get('stoch_k', 50))
        adx = float(latest.get('adx', 0))
        bb_pos = float(latest.get('bb_position', 0.5))
        trend = int(latest.get('trend', 0))

        # MAs
        close_series = df['close']
        ma7 = float(close_series.rolling(7).mean().iloc[-1]) if len(df) >= 7 else price
        ma25 = float(close_series.rolling(25).mean().iloc[-1]) if len(df) >= 25 else price
        ma99 = float(close_series.rolling(99).mean().iloc[-1]) if len(df) >= 99 else price

        trigger_lower = trigger_text.lower()
        matched = []
        checks_performed = 0

        # ── RSI conditions ──
        if 'rsi' in trigger_lower:
            checks_performed += 1
            if ('below 30' in trigger_lower or 'under 30' in trigger_lower or 'oversold' in trigger_lower) and rsi < 30:
                matched.append(f"RSI oversold ({rsi:.1f})")
            elif ('above 70' in trigger_lower or 'over 70' in trigger_lower or 'overbought' in trigger_lower) and rsi > 70:
                matched.append(f"RSI overbought ({rsi:.1f})")
            elif ('below 40' in trigger_lower or 'under 40' in trigger_lower) and rsi < 40:
                matched.append(f"RSI below 40 ({rsi:.1f})")
            elif ('above 60' in trigger_lower or 'over 60' in trigger_lower) and rsi > 60:
                matched.append(f"RSI above 60 ({rsi:.1f})")
            elif ('drops' in trigger_lower or 'falls' in trigger_lower or 'declines' in trigger_lower) and rsi < 45:
                matched.append(f"RSI declining ({rsi:.1f})")
            elif ('rises' in trigger_lower or 'increases' in trigger_lower) and rsi > 55:
                matched.append(f"RSI rising ({rsi:.1f})")

        # ── MACD conditions ──
        if 'macd' in trigger_lower:
            checks_performed += 1
            if ('positive' in trigger_lower or 'bullish' in trigger_lower or 'above' in trigger_lower) and macd_hist > 0:
                matched.append(f"MACD histogram positive ({macd_hist:.6f})")
            elif ('negative' in trigger_lower or 'bearish' in trigger_lower or 'below' in trigger_lower) and macd_hist < 0:
                matched.append(f"MACD histogram negative ({macd_hist:.6f})")
            elif 'crossover' in trigger_lower or 'cross' in trigger_lower:
                # Check for recent MACD crossover
                if len(df) >= 3:
                    prev_hist = float(df.iloc[-2].get('macd_hist', 0))
                    if prev_hist <= 0 < macd_hist:
                        matched.append("MACD bullish crossover")
                    elif prev_hist >= 0 > macd_hist:
                        matched.append("MACD bearish crossover")

        # ── Volume conditions ──
        if 'volume' in trigger_lower:
            checks_performed += 1
            if ('spike' in trigger_lower or 'surge' in trigger_lower or 'increase' in trigger_lower):
                if vol_ratio >= 1.3:
                    matched.append(f"Volume spike ({vol_ratio:.2f}x)")
            elif 'above' in trigger_lower:
                # Try to extract volume threshold
                if vol_ratio >= 1.3:
                    matched.append(f"Volume above average ({vol_ratio:.2f}x)")

        # ── MA crossover / price vs MA conditions ──
        if 'ma' in trigger_lower or 'moving average' in trigger_lower:
            checks_performed += 1
            if ('above ma25' in trigger_lower or 'breaks ma25' in trigger_lower or 'crosses ma25' in trigger_lower) and price > ma25:
                matched.append(f"Price above MA25 (${ma25:.4f})")
            elif ('below ma25' in trigger_lower or 'breaks below ma25' in trigger_lower) and price < ma25:
                matched.append(f"Price below MA25 (${ma25:.4f})")
            elif ('above ma99' in trigger_lower or 'breaks ma99' in trigger_lower) and price > ma99:
                matched.append(f"Price above MA99 (${ma99:.4f})")
            elif ('below ma99' in trigger_lower or 'breaks below ma99' in trigger_lower) and price < ma99:
                matched.append(f"Price below MA99 (${ma99:.4f})")
            elif ('ma7 above ma25' in trigger_lower or 'ma7 crosses above ma25' in trigger_lower) and ma7 > ma25:
                matched.append(f"MA7 above MA25")
            elif ('ma7 below ma25' in trigger_lower or 'ma7 crosses below ma25' in trigger_lower) and ma7 < ma25:
                matched.append(f"MA7 below MA25")

        # ── Price level conditions ──
        if 'price' in trigger_lower or 'break' in trigger_lower or 'reach' in trigger_lower:
            checks_performed += 1
            # Extract price levels from trigger text
            import re
            price_matches = re.findall(r'(?:above|breaks?|reaches?|hits?)\s+\$?([\d.]+)', trigger_lower)
            for pm in price_matches:
                try:
                    level = float(pm)
                    if level > 0:
                        if price > level and ('above' in trigger_lower or 'break' in trigger_lower):
                            matched.append(f"Price above ${level:.4f}")
                        elif price < level and ('below' in trigger_lower or 'drops' in trigger_lower):
                            matched.append(f"Price below ${level:.4f}")
                except ValueError:
                    pass

        # ── Bollinger Band conditions ──
        if 'bollinger' in trigger_lower or 'bb' in trigger_lower:
            checks_performed += 1
            if ('lower' in trigger_lower or 'squeeze' in trigger_lower) and bb_pos < 0.1:
                matched.append(f"BB lower band touch ({bb_pos:.3f})")
            elif ('upper' in trigger_lower) and bb_pos > 0.9:
                matched.append(f"BB upper band touch ({bb_pos:.3f})")

        # ── Stochastic conditions ──
        if 'stoch' in trigger_lower:
            checks_performed += 1
            if ('oversold' in trigger_lower or 'below 20' in trigger_lower) and stoch_k < 20:
                matched.append(f"Stochastic oversold ({stoch_k:.1f})")
            elif ('overbought' in trigger_lower or 'above 80' in trigger_lower) and stoch_k > 80:
                matched.append(f"Stochastic overbought ({stoch_k:.1f})")

        # ── ADX / trend strength conditions ──
        if 'adx' in trigger_lower or 'trend strength' in trigger_lower:
            checks_performed += 1
            if ('above 25' in trigger_lower or 'strong' in trigger_lower) and adx > 25:
                matched.append(f"ADX strong trend ({adx:.1f})")
            elif ('above 30' in trigger_lower) and adx > 30:
                matched.append(f"ADX very strong ({adx:.1f})")

        # ── EMA trend conditions ──
        if 'ema' in trigger_lower or 'trend' in trigger_lower:
            checks_performed += 1
            if ('bullish' in trigger_lower or 'uptrend' in trigger_lower) and trend == 1:
                matched.append("EMA bullish alignment")
            elif ('bearish' in trigger_lower or 'downtrend' in trigger_lower) and trend == -1:
                matched.append("EMA bearish alignment")

        # Determine if triggered: need at least 1 match out of conditions checked
        # If we couldn't parse any conditions, don't trigger (safety)
        if checks_performed == 0:
            logger.info(f"[{symbol}]   Could not parse trigger conditions — skipping")
            return False, []

        triggered = len(matched) >= 1
        logger.info(
            f"[{symbol}]   Trigger eval: {len(matched)}/{checks_performed} "
            f"conditions matched {'✅' if triggered else '❌'}"
        )
        for m in matched:
            logger.info(f"[{symbol}]     ✓ {m}")

        return triggered, matched

    def _infer_direction_from_triggers(
        self,
        trigger_text: str,
        matched_reasons: List[str],
        df: pd.DataFrame,
    ) -> str:
        """
        Determine trade direction (BUY/SELL) from trigger conditions and current market.
        Returns "BUY", "SELL", or "NEUTRAL".
        """
        trigger_lower = trigger_text.lower()
        reasons_lower = ' '.join(matched_reasons).lower()
        combined = trigger_lower + ' ' + reasons_lower

        long_signals = 0
        short_signals = 0

        # Bullish indicators
        if any(w in combined for w in ['oversold', 'bullish', 'buy', 'long', 'support', 'bounce']):
            long_signals += 1
        if 'rsi' in combined and any(w in combined for w in ['below 30', 'oversold', 'declining']):
            long_signals += 1
        if 'macd' in combined and any(w in combined for w in ['positive', 'bullish crossover']):
            long_signals += 1
        if any(w in combined for w in ['above ma', 'breaks above', 'ma7 above']):
            long_signals += 1
        if 'stochastic oversold' in combined:
            long_signals += 1
        if 'ema bullish' in combined:
            long_signals += 1

        # Bearish indicators
        if any(w in combined for w in ['overbought', 'bearish', 'sell', 'short', 'resistance', 'rejection']):
            short_signals += 1
        if 'rsi' in combined and any(w in combined for w in ['above 70', 'overbought', 'rising']):
            short_signals += 1
        if 'macd' in combined and any(w in combined for w in ['negative', 'bearish crossover']):
            short_signals += 1
        if any(w in combined for w in ['below ma', 'breaks below', 'ma7 below']):
            short_signals += 1
        if 'stochastic overbought' in combined:
            short_signals += 1
        if 'ema bearish' in combined:
            short_signals += 1

        # Also consider current market conditions
        latest = df.iloc[-1]
        trend = int(latest.get('trend', 0))
        rsi = float(latest.get('rsi', 50))

        if trend == 1:
            long_signals += 1
        elif trend == -1:
            short_signals += 1

        logger.info(
            f"  Direction inference: long_signals={long_signals}, "
            f"short_signals={short_signals}"
        )

        if long_signals > short_signals:
            return "BUY"
        elif short_signals > long_signals:
            return "SELL"
        else:
            return "NEUTRAL"

    # ════════════════════════════════════════════════════════════════════
    # HELPERS
    # ════════════════════════════════════════════════════════════════════
    def _neutral_signal(
        self,
        df: pd.DataFrame,
        symbol: str,
        reasons: List[str],
    ) -> TradingSignal:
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
