"""
BTC Dominance Signal Service  (Standalone, Reusable)
=====================================================
Continuously computes BTC dominance signals and feeds all agents.

Outputs
-------
{
  "btc_dominance": 54.3,
  "dominance_trend": "RISING | FALLING | FLAT",
  "dominance_accel": 0.12,          # 2nd derivative (% per hour)
  "risk_state": "ALT_FRIENDLY | BTC_ONLY | RISK_OFF | NO_TRADING",
  "confidence": 0.0–1.0
}

Signal logic (core):
  BTC.D rising  + TOTAL flat    → BTC_ONLY
  BTC.D rising  + TOTAL falling → RISK_OFF
  BTC.D falling + TOTAL rising  → ALT_FRIENDLY
  TOTAL collapsing fast         → NO_TRADING

Hard rule:
  If BTC.D is rising fast → No new alt longs.
"""
from __future__ import annotations

import time
import threading
from typing import Dict, List, Optional


class BTCDominanceService:
    """
    Local-history-based BTC dominance tracker.
    Fed by CapitalFlowTracker's CoinGecko data each cycle.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._dom_history: List[tuple[float, float]] = []   # [(ts, btc_d)]
        self._mcap_history: List[tuple[float, float]] = []  # [(ts, total_mcap)]
        self._last_result: Dict = self._default()

    @staticmethod
    def _default() -> Dict:
        return {
            "btc_dominance": 0.0,
            "dominance_trend": "FLAT",
            "dominance_delta_1h": 0.0,
            "dominance_delta_4h": 0.0,
            "dominance_delta_24h": 0.0,
            "dominance_accel": 0.0,
            "risk_state": "BTC_ONLY",
            "confidence": 0.0,
        }

    def update(self, btc_d: float, total_mcap: float) -> Dict:
        """Feed new observations and return enriched signal."""
        now = time.time()
        with self._lock:
            self._dom_history.append((now, btc_d))
            self._mcap_history.append((now, total_mcap))
            # Keep 24 h of data (~288 samples at 5-min intervals)
            cutoff = now - 86_400
            self._dom_history = [(t, v) for t, v in self._dom_history if t > cutoff]
            self._mcap_history = [(t, v) for t, v in self._mcap_history if t > cutoff]

            result = self._compute(btc_d, total_mcap, now)
            self._last_result = result
            return result

    def _compute(self, btc_d: float, total_mcap: float, now: float) -> Dict:
        # ── Deltas over 1h / 4h / 24h ──
        d_1h = self._delta(self._dom_history, now, 3600)
        d_4h = self._delta(self._dom_history, now, 14400)
        d_24h = self._delta(self._dom_history, now, 86400)

        m_1h = self._delta(self._mcap_history, now, 3600)

        # ── Trend ──
        if d_1h > 0.15:
            trend = "RISING"
        elif d_1h < -0.15:
            trend = "FALLING"
        else:
            trend = "FLAT"

        # ── Acceleration (2nd derivative): change of 1h-delta over 1h ──
        accel = self._acceleration(self._dom_history, now, 3600)

        # ── Risk state (core logic) ──
        mcap_delta_pct = m_1h  # approximate 1h % change not exact but directional

        if total_mcap > 0 and len(self._mcap_history) >= 2:
            mcap_prev = self._mcap_history[-2][1] if len(self._mcap_history) >= 2 else total_mcap
            mcap_change = ((total_mcap - mcap_prev) / mcap_prev * 100) if mcap_prev > 0 else 0
        else:
            mcap_change = 0

        # Use 24h data for broader signal
        mcap_d24 = self._delta(self._mcap_history, now, 86400)

        risk_state = "BTC_ONLY"
        if d_1h > 0.1 and mcap_d24 < -1:
            risk_state = "RISK_OFF"
        elif mcap_d24 < -5:
            risk_state = "NO_TRADING"
        elif d_1h < -0.1 and mcap_d24 > 0:
            risk_state = "ALT_FRIENDLY"
        elif d_1h > 0.1:
            risk_state = "BTC_ONLY"
        else:
            risk_state = "ALT_FRIENDLY" if d_1h < 0 else "BTC_ONLY"

        # ── Confidence = data coverage ──
        samples = len(self._dom_history)
        conf = min(1.0, samples / 12)  # Need ~1h of data for decent signal

        return {
            "btc_dominance": btc_d,
            "dominance_trend": trend,
            "dominance_delta_1h": round(d_1h, 4),
            "dominance_delta_4h": round(d_4h, 4),
            "dominance_delta_24h": round(d_24h, 4),
            "dominance_accel": round(accel, 4),
            "risk_state": risk_state,
            "confidence": round(conf, 2),
        }

    # ------------------------------------------------------------------
    # Utility
    # ------------------------------------------------------------------

    @staticmethod
    def _delta(history: List[tuple], now: float, seconds: int) -> float:
        """Returns the change in value over the past *seconds*."""
        if len(history) < 2:
            return 0.0
        current = history[-1][1]
        target_ts = now - seconds
        # Find closest sample to target_ts
        best = history[0]
        for ts, val in history:
            if ts <= target_ts:
                best = (ts, val)
            else:
                break
        if best[1] == 0:
            return 0.0
        return current - best[1]

    @staticmethod
    def _acceleration(history: List[tuple], now: float, period: int) -> float:
        """
        2nd derivative: how fast the 1h-delta itself is changing.
        Positive = dominance accelerating upward.
        """
        if len(history) < 4:
            return 0.0

        # Current 1h delta
        half = period // 2
        current = history[-1][1]

        target_half = now - half
        target_full = now - period

        val_half = history[0][1]
        val_full = history[0][1]

        for ts, v in history:
            if ts <= target_half:
                val_half = v
            if ts <= target_full:
                val_full = v

        delta_recent = current - val_half      # change in last half-period
        delta_older = val_half - val_full      # change in prior half-period

        return delta_recent - delta_older      # acceleration

    @property
    def last_result(self) -> Dict:
        return self._last_result
