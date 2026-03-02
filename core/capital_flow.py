"""
Capital Flow & Dominance Module
================================
Tracks BTC dominance and total crypto market cap to detect capital rotation:

    TOTAL up   + BTC.D up   -> BTC accumulation   (alts = risky)
    TOTAL up   + BTC.D down -> Alt season          (alts = favoured)
    TOTAL down + BTC.D up   -> Risk-off flight     (alts = dangerous)
    TOTAL down + BTC.D down -> Full capitulation   (alts = very dangerous)

Data source: CoinGecko ``/global`` endpoint (free, no key, 50 req/min).
Cached aggressively (5 min) to stay well within rate limits.
"""
from __future__ import annotations

import os
import json
import time
import math
import threading
from enum import Enum
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Optional, List

from utils.logger import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Flow regime
# ---------------------------------------------------------------------------

class CapitalFlowRegime(Enum):
    BTC_ACCUMULATION  = "BTC_ACCUMULATION"     # TOTAL up  + BTC.D up
    ALT_SEASON        = "ALT_SEASON"           # TOTAL up  + BTC.D down
    RISK_OFF          = "RISK_OFF"             # TOTAL down + BTC.D up
    CAPITULATION      = "CAPITULATION"         # TOTAL down + BTC.D down
    UNKNOWN           = "UNKNOWN"


@dataclass
class CapitalFlowState:
    regime: CapitalFlowRegime = CapitalFlowRegime.UNKNOWN
    total_mcap_usd: float = 0.0
    total_mcap_change_24h: float = 0.0         # % change
    btc_dominance: float = 0.0                 # 0-100 %
    btc_dominance_prev: float = 0.0
    btc_dominance_rising: bool = False
    alt_safe: bool = False                     # master gate for alt trades
    reason: str = ""
    last_updated: Optional[str] = None
    update_count: int = 0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["regime"] = self.regime.value
        return d


# ---------------------------------------------------------------------------
# Capital Flow Tracker
# ---------------------------------------------------------------------------

class CapitalFlowTracker:
    """
    Fetches global crypto market data (CoinGecko) and classifies the
    capital rotation regime.  Used as a **gate** for altcoin trades.
    """

    CACHE_TTL = 300           # 5 min
    STATE_FILE = os.path.join("data", "capital_flow_state.json")

    def __init__(self):
        self.state = CapitalFlowState()
        self._lock = threading.Lock()
        self._last_fetch = 0.0
        self._dom_history: List[float] = []    # rolling BTC.D samples
        self._mcap_history: List[float] = []   # rolling TOTAL samples
        self._load_state()
        logger.info("[CapFlow] Capital Flow Tracker initialised")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def update(self, force: bool = False) -> CapitalFlowState:
        """Refresh capital flow data.  Returns cached if recent."""
        now = time.time()
        if not force and (now - self._last_fetch) < self.CACHE_TTL:
            return self.state

        with self._lock:
            try:
                self._fetch_and_classify()
                self._last_fetch = time.time()
            except Exception as e:
                logger.error(f"[CapFlow] Fetch failed: {e}")
                if self.state.regime == CapitalFlowRegime.UNKNOWN:
                    # Fail safe: block alts until we know
                    self.state.alt_safe = False
                    self.state.reason = f"fetch_error: {e}"
        return self.state

    @property
    def alt_safe(self) -> bool:
        return self.state.alt_safe

    # ------------------------------------------------------------------
    # Fetch + classify
    # ------------------------------------------------------------------

    def _fetch_and_classify(self):
        import urllib.request

        url = "https://api.coingecko.com/api/v3/global"
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read())

        data = body.get("data", {})
        total_mcap = data.get("total_market_cap", {}).get("usd", 0)
        mcap_change = data.get("market_cap_change_percentage_24h_usd", 0)
        btc_dom = data.get("market_cap_percentage", {}).get("btc", 0)

        # Track history
        self._dom_history.append(btc_dom)
        self._mcap_history.append(total_mcap)
        if len(self._dom_history) > 288:       # ~24 h at 5-min intervals
            self._dom_history = self._dom_history[-288:]
            self._mcap_history = self._mcap_history[-288:]

        # Dominance trend (short-term)
        btc_d_prev = self._dom_history[-2] if len(self._dom_history) >= 2 else btc_dom
        btc_d_rising = btc_dom >= btc_d_prev

        # Longer-term dominance direction (last 12 samples = ~1 h)
        if len(self._dom_history) >= 12:
            d_old = sum(self._dom_history[-12:-6]) / 6
            d_new = sum(self._dom_history[-6:]) / 6
            btc_d_rising = d_new >= d_old

        # Market cap trend
        mcap_up = mcap_change >= 0

        # Classify
        prev_regime = self.state.regime
        reasons: list[str] = []

        if mcap_up and btc_d_rising:
            regime = CapitalFlowRegime.BTC_ACCUMULATION
            alt_safe = False
            reasons.append("TOTAL_UP + BTC.D_UP => BTC absorbing capital")
        elif mcap_up and not btc_d_rising:
            regime = CapitalFlowRegime.ALT_SEASON
            alt_safe = True
            reasons.append("TOTAL_UP + BTC.D_DOWN => capital rotating into alts")
        elif not mcap_up and btc_d_rising:
            regime = CapitalFlowRegime.RISK_OFF
            alt_safe = False
            reasons.append("TOTAL_DOWN + BTC.D_UP => risk-off flight to BTC")
        else:
            regime = CapitalFlowRegime.CAPITULATION
            alt_safe = False
            reasons.append("TOTAL_DOWN + BTC.D_DOWN => full market exodus")

        self.state = CapitalFlowState(
            regime=regime,
            total_mcap_usd=total_mcap,
            total_mcap_change_24h=mcap_change,
            btc_dominance=btc_dom,
            btc_dominance_prev=btc_d_prev,
            btc_dominance_rising=btc_d_rising,
            alt_safe=alt_safe,
            reason=" | ".join(reasons),
            last_updated=datetime.now(timezone.utc).isoformat(),
            update_count=self.state.update_count + 1,
        )

        if prev_regime != regime:
            logger.warning(
                f"[CapFlow] CHANGE: {prev_regime.value} -> {regime.value} | "
                f"TOTAL=${total_mcap/1e12:.2f}T ({mcap_change:+.1f}%) "
                f"BTC.D={btc_dom:.1f}% | alts_safe={alt_safe} | "
                f"{' | '.join(reasons)}"
            )
        else:
            logger.info(
                f"[CapFlow] {regime.value} | "
                f"TOTAL=${total_mcap/1e12:.2f}T ({mcap_change:+.1f}%) "
                f"BTC.D={btc_dom:.1f}% | alts_safe={alt_safe}"
            )

        self._save_state()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _save_state(self):
        try:
            os.makedirs(os.path.dirname(self.STATE_FILE), exist_ok=True)
            with open(self.STATE_FILE, "w") as f:
                json.dump(self.state.to_dict(), f, indent=2, default=str)
        except Exception as e:
            logger.debug(f"[CapFlow] save error: {e}")

    def _load_state(self):
        try:
            if os.path.exists(self.STATE_FILE):
                with open(self.STATE_FILE) as f:
                    d = json.load(f)
                self.state.regime = CapitalFlowRegime(d.get("regime", "UNKNOWN"))
                self.state.btc_dominance = d.get("btc_dominance", 0)
                self.state.total_mcap_usd = d.get("total_mcap_usd", 0)
                self.state.alt_safe = d.get("alt_safe", False)
                logger.info(f"[CapFlow] Restored: {self.state.regime.value}")
        except Exception:
            pass
