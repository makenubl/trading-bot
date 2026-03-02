"""
BTC-Led Regime Engine  (Master Controller)
==========================================
Continuously classifies BTC into one of four regimes:

    BTC_TREND_UP   – clear uptrend  → BTC breakout longs
    BTC_TREND_DOWN – clear downtrend → BTC shorts + selective alt shorts
    BTC_RANGE      – sideways chop  → mean reversion (low freq)
    BTC_VOLATILE   – war / macro    → BTC-only breakout, reduced size

Uses multi-timeframe price structure (15 m + 1 h), ATR expansion,
funding rate direction, open-interest changes and VWAP positioning.

The regime is **recalculated every scan cycle** (not only at entry).
"""
from __future__ import annotations

import time
import math
import json
import os
import threading
from enum import Enum
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Optional, Dict, List

import numpy as np
import pandas as pd

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Regime enum
# ---------------------------------------------------------------------------

class BTCRegime(Enum):
    BTC_TREND_UP = "BTC_TREND_UP"
    BTC_TREND_DOWN = "BTC_TREND_DOWN"
    BTC_RANGE = "BTC_RANGE"
    BTC_VOLATILE = "BTC_VOLATILE"
    UNKNOWN = "UNKNOWN"


# ---------------------------------------------------------------------------
# Regime state dataclass
# ---------------------------------------------------------------------------

@dataclass
class BTCRegimeState:
    regime: BTCRegime = BTCRegime.UNKNOWN
    confidence: float = 0.0          # 0-1
    btc_price: float = 0.0
    # Structure
    ema21_15m: float = 0.0
    ema50_15m: float = 0.0
    ema21_1h: float = 0.0
    ema50_1h: float = 0.0
    vwap: float = 0.0
    trend_strength: float = 0.0      # -1 (strong down) to +1 (strong up)
    # Volatility
    atr_14: float = 0.0
    atr_ratio: float = 1.0           # current ATR / 20-bar avg ATR
    atr_expanding: bool = False
    # Derivatives
    funding_rate: float = 0.0
    funding_extreme: bool = False     # |funding| > 0.05 %
    oi_change_pct: float = 0.0       # OI change over last hour
    oi_expanding: bool = False
    # Metadata
    last_updated: Optional[str] = None
    update_count: int = 0
    prev_regime: str = "UNKNOWN"
    reason: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["regime"] = self.regime.value
        return d


# ---------------------------------------------------------------------------
# BTC Regime Engine
# ---------------------------------------------------------------------------

class BTCRegimeEngine:
    """
    Master controller that every other module reads before making a decision.
    Refreshes on every call to ``classify()`` (or from cache if < MIN_REFRESH_SEC).
    """

    SYMBOL = "BTCUSDT"
    MIN_REFRESH_SEC = 15          # Don't re-fetch if analysed < 15 s ago
    STATE_FILE = os.path.join("data", "btc_regime_state.json")

    def __init__(self, exchange=None):
        self.exchange = exchange
        self.state = BTCRegimeState()
        self._lock = threading.Lock()
        self._last_classify_time = 0.0
        self._oi_history: List[float] = []   # rolling window for OI trend
        self._load_state()
        logger.info("[BTC-Regime] Engine initialised")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_exchange(self, exchange):
        self.exchange = exchange

    def classify(self, force: bool = False) -> BTCRegimeState:
        """Return latest BTC regime.  Re-analyses if stale or *force*."""
        now = time.time()
        if not force and (now - self._last_classify_time) < self.MIN_REFRESH_SEC:
            return self.state

        if self.exchange is None:
            logger.warning("[BTC-Regime] No exchange – returning cached state")
            return self.state

        with self._lock:
            try:
                self._run_analysis()
                self._last_classify_time = time.time()
            except Exception as e:
                logger.error(f"[BTC-Regime] Analysis failed: {e}")
                if self.state.regime == BTCRegime.UNKNOWN:
                    self.state.regime = BTCRegime.BTC_VOLATILE  # safest default
                    self.state.reason = f"analysis_error: {e}"
        return self.state

    @property
    def regime(self) -> BTCRegime:
        return self.state.regime

    @property
    def is_stable(self) -> bool:
        """True when BTC is trending or ranging (not volatile/unknown)."""
        return self.state.regime in (BTCRegime.BTC_TREND_UP,
                                     BTCRegime.BTC_TREND_DOWN,
                                     BTCRegime.BTC_RANGE)

    # ------------------------------------------------------------------
    # Core analysis
    # ------------------------------------------------------------------

    def _run_analysis(self):
        # ── 1. Fetch data ────────────────────────────────────────────
        df_15m = self.exchange.get_klines(self.SYMBOL, "15m", 200)
        df_1h  = self.exchange.get_klines(self.SYMBOL, "1h",  100)

        if df_15m is None or len(df_15m) < 100:
            logger.warning("[BTC-Regime] Insufficient 15m data")
            return
        if df_1h is None or len(df_1h) < 50:
            logger.warning("[BTC-Regime] Insufficient 1h data")
            return

        # ── 2. Compute indicators ────────────────────────────────────
        df_15m = self._add_indicators(df_15m)
        df_1h  = self._add_indicators(df_1h)

        last_15 = df_15m.iloc[-1]
        last_1h = df_1h.iloc[-1]
        btc_price = float(last_15["close"])

        # VWAP (session-based – approximate with rolling 96 bars = 24 h on 15 m)
        vwap = self._calc_vwap(df_15m, window=96)

        # ATR expansion
        atr_14 = float(last_15["atr_14"])
        avg_atr = float(df_15m["atr_14"].rolling(20).mean().iloc[-1])
        atr_ratio = atr_14 / avg_atr if avg_atr > 0 and not math.isnan(avg_atr) else 1.0
        atr_expanding = atr_ratio > 1.3

        # ── 3. Funding rate ──────────────────────────────────────────
        funding_rate = 0.0
        funding_extreme = False
        try:
            fr_data = self.exchange.get_funding_rate(self.SYMBOL)
            funding_rate = fr_data.get("current_rate", 0.0)
            funding_extreme = abs(funding_rate) > 0.0005  # > 0.05 %
        except Exception:
            pass

        # ── 4. Open interest trend ───────────────────────────────────
        oi_change_pct = 0.0
        oi_expanding = False
        try:
            oi_now = self.exchange.get_open_interest(self.SYMBOL)
            self._oi_history.append(oi_now)
            if len(self._oi_history) > 60:
                self._oi_history = self._oi_history[-60:]
            if len(self._oi_history) >= 6:
                oi_old = self._oi_history[-6]          # ~6 cycles back
                if oi_old > 0:
                    oi_change_pct = ((oi_now - oi_old) / oi_old) * 100
                    oi_expanding = oi_change_pct > 3   # > 3 % growth
        except Exception:
            pass

        # ── 5. Multi-TF trend strength ───────────────────────────────
        ts_15 = self._trend_score(df_15m)
        ts_1h  = self._trend_score(df_1h)
        trend_strength = 0.6 * ts_1h + 0.4 * ts_15    # 1 h is primary
        trend_strength = max(-1.0, min(1.0, trend_strength))

        # VWAP bias
        vwap_bias = 0.0
        if vwap > 0:
            vwap_bias = (btc_price - vwap) / vwap * 100  # % above/below VWAP
            # Nudge trend strength up/down based on VWAP
            trend_strength += max(-0.15, min(0.15, vwap_bias / 3.0))
            trend_strength = max(-1.0, min(1.0, trend_strength))

        # ── 6. Classify ──────────────────────────────────────────────
        prev_regime = self.state.regime
        regime, confidence, reason = self._classify_regime(
            trend_strength, atr_ratio, atr_expanding,
            funding_rate, funding_extreme,
            oi_change_pct, oi_expanding,
            btc_price, vwap,
        )

        # ── 7. Update state ──────────────────────────────────────────
        self.state = BTCRegimeState(
            regime=regime,
            confidence=confidence,
            btc_price=btc_price,
            ema21_15m=float(last_15.get("ema_21", 0)),
            ema50_15m=float(last_15.get("ema_50", 0)),
            ema21_1h=float(last_1h.get("ema_21", 0)),
            ema50_1h=float(last_1h.get("ema_50", 0)),
            vwap=vwap,
            trend_strength=trend_strength,
            atr_14=atr_14,
            atr_ratio=atr_ratio,
            atr_expanding=atr_expanding,
            funding_rate=funding_rate,
            funding_extreme=funding_extreme,
            oi_change_pct=oi_change_pct,
            oi_expanding=oi_expanding,
            last_updated=datetime.now(timezone.utc).isoformat(),
            update_count=self.state.update_count + 1,
            prev_regime=prev_regime.value,
            reason=reason,
        )

        # Log regime change
        if prev_regime != regime:
            logger.warning(
                f"[BTC-Regime] CHANGE: {prev_regime.value} -> {regime.value} | "
                f"BTC=${btc_price:,.0f} | trend={trend_strength:+.2f} "
                f"ATR_r={atr_ratio:.2f} FR={funding_rate*100:.4f}% "
                f"OI_d={oi_change_pct:+.1f}% | {reason}"
            )
        else:
            logger.info(
                f"[BTC-Regime] {regime.value} (conf={confidence:.0%}) | "
                f"BTC=${btc_price:,.0f} trend={trend_strength:+.2f} "
                f"ATR_r={atr_ratio:.2f}"
            )

        self._save_state()

    # ------------------------------------------------------------------
    # Regime classification logic
    # ------------------------------------------------------------------

    @staticmethod
    def _classify_regime(
        trend: float,
        atr_ratio: float,
        atr_expanding: bool,
        funding: float,
        funding_extreme: bool,
        oi_change: float,
        oi_expanding: bool,
        price: float,
        vwap: float,
    ) -> tuple:
        """Returns (BTCRegime, confidence, reason_str)."""

        reasons: list[str] = []

        # ── VOLATILE first (overrides everything) ────────────────────
        # High ATR expansion + extreme funding OR rapid OI change
        vol_score = 0.0
        if atr_ratio > 1.8:
            vol_score += 0.4
            reasons.append(f"ATR_HIGH({atr_ratio:.2f})")
        if atr_expanding and atr_ratio > 1.5:
            vol_score += 0.2
        if funding_extreme:
            vol_score += 0.2
            reasons.append("FR_EXTREME")
        if abs(oi_change) > 8:
            vol_score += 0.2
            reasons.append(f"OI_SPIKE({oi_change:+.1f}%)")

        if vol_score >= 0.6:
            return BTCRegime.BTC_VOLATILE, min(1.0, vol_score), " | ".join(reasons) or "volatile_cluster"

        reasons.clear()

        # ── TREND UP ─────────────────────────────────────────────────
        if trend >= 0.35:
            conf = min(1.0, 0.4 + abs(trend) * 0.4)
            reasons.append(f"trend={trend:+.2f}")
            if price > vwap > 0:
                conf = min(1.0, conf + 0.1)
                reasons.append("above_VWAP")
            if oi_expanding and funding > 0:
                conf = min(1.0, conf + 0.1)
                reasons.append("OI_up+FR_pos")
            return BTCRegime.BTC_TREND_UP, conf, " | ".join(reasons)

        # ── TREND DOWN ───────────────────────────────────────────────
        if trend <= -0.35:
            conf = min(1.0, 0.4 + abs(trend) * 0.4)
            reasons.append(f"trend={trend:+.2f}")
            if vwap > 0 and price < vwap:
                conf = min(1.0, conf + 0.1)
                reasons.append("below_VWAP")
            if oi_expanding and funding < 0:
                conf = min(1.0, conf + 0.1)
                reasons.append("OI_up+FR_neg")
            return BTCRegime.BTC_TREND_DOWN, conf, " | ".join(reasons)

        # ── RANGE (default) ──────────────────────────────────────────
        conf = min(1.0, 0.5 + (1 - atr_ratio) * 0.3)
        reasons.append(f"trend={trend:+.2f}(flat)")
        if atr_ratio < 1.0:
            reasons.append("low_vol")
        return BTCRegime.BTC_RANGE, max(0.3, conf), " | ".join(reasons)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _add_indicators(df: pd.DataFrame) -> pd.DataFrame:
        """Add EMAs, ATR, and ADX to a DataFrame."""
        df = df.copy()
        df["ema_21"] = df["close"].ewm(span=21, adjust=False).mean()
        df["ema_50"] = df["close"].ewm(span=50, adjust=False).mean()
        df["ema_9"]  = df["close"].ewm(span=9, adjust=False).mean()

        # ATR (14)
        high, low, close = df["high"], df["low"], df["close"]
        tr1 = high - low
        tr2 = (high - close.shift(1)).abs()
        tr3 = (low - close.shift(1)).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        df["atr_14"] = tr.ewm(span=14, adjust=False).mean()
        return df

    @staticmethod
    def _calc_vwap(df: pd.DataFrame, window: int = 96) -> float:
        """Approximate session VWAP over *window* bars."""
        tail = df.tail(window).copy()
        if "volume" not in tail.columns or tail["volume"].sum() == 0:
            return 0.0
        typical = (tail["high"] + tail["low"] + tail["close"]) / 3
        vwap = (typical * tail["volume"]).sum() / tail["volume"].sum()
        return float(vwap) if not math.isnan(vwap) else 0.0

    @staticmethod
    def _trend_score(df: pd.DataFrame) -> float:
        """
        Returns a value in [-1, +1] measuring trend direction & strength.
        Combines EMA alignment + price momentum + slope.
        """
        if len(df) < 50:
            return 0.0
        last = df.iloc[-1]
        price = float(last["close"])
        ema9  = float(last.get("ema_9", price))
        ema21 = float(last.get("ema_21", price))
        ema50 = float(last.get("ema_50", price))

        score = 0.0

        # EMA alignment: ema9 > ema21 > ema50 = +0.4 (reversed = -0.4)
        if ema9 > ema21 > ema50:
            score += 0.4
        elif ema9 < ema21 < ema50:
            score -= 0.4
        elif ema9 > ema21:
            score += 0.15
        elif ema9 < ema21:
            score -= 0.15

        # Price vs EMA50
        if ema50 > 0:
            dist = (price - ema50) / ema50 * 100
            score += max(-0.3, min(0.3, dist / 3.0))

        # Recent momentum (last 5 bars close change)
        closes = df["close"].tail(6).values
        if len(closes) == 6 and closes[0] > 0:
            mom = (closes[-1] - closes[0]) / closes[0] * 100
            score += max(-0.3, min(0.3, mom / 2.0))

        return max(-1.0, min(1.0, score))

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _save_state(self):
        try:
            os.makedirs(os.path.dirname(self.STATE_FILE), exist_ok=True)
            with open(self.STATE_FILE, "w") as f:
                json.dump(self.state.to_dict(), f, indent=2, default=str)
        except Exception as e:
            logger.debug(f"[BTC-Regime] State save failed: {e}")

    def _load_state(self):
        try:
            if os.path.exists(self.STATE_FILE):
                with open(self.STATE_FILE) as f:
                    d = json.load(f)
                self.state.regime = BTCRegime(d.get("regime", "UNKNOWN"))
                self.state.btc_price = d.get("btc_price", 0)
                self.state.confidence = d.get("confidence", 0)
                self.state.trend_strength = d.get("trend_strength", 0)
                self.state.update_count = d.get("update_count", 0)
                logger.info(f"[BTC-Regime] Restored: {self.state.regime.value}")
        except Exception:
            pass
