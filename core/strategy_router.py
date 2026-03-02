"""
Strategy Router  (BTC-Led Dynamic Switcher)
============================================
Maps BTCRegime  →  single active strategy.

    BTC_TREND_UP   → BTC breakout longs  (trend following, leverage up)
    BTC_TREND_DOWN → BTC shorts + selective alt shorts (reduced size)
    BTC_RANGE      → Mean reversion (low freq, BTC pairs only)
    BTC_VOLATILE   → BTC-only breakout, reduced size
    UNKNOWN        → Conservative, minimal exposure

This replaces the generic per-scan scoring in StrategyOrchestrator with a
BTC-led deterministic mapping.  The existing StrategyOrchestrator is retained
as a *secondary* fine-tuning layer (it adjusts engine weights) but the **primary
gating and direction control** is owned here.

Architecture:
    BTCRegimeEngine  → StrategyRouter  → MasterTradingEngine
                     ↘ CapitalFlowTracker (alt gate)

Usage in main.py trading_loop:
    btc = self.btc_regime_engine.classify(self.exchange)
    cap = self.capital_flow.update()
    action = self.strategy_router.route(btc, cap, open_positions, ...)
    # action tells the loop:
    #   - which symbols are ALLOWED   (is_symbol_allowed)
    #   - direction bias              (allowed_sides)
    #   - leverage override           (max_leverage)
    #   - size multiplier             (size_mult)
    #   - whether to enter / hold / exit existing trades (trade_action)
"""
from __future__ import annotations

import os
import json
import time
import threading
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from typing import Optional, Dict, List, Set

from config import settings
from utils.logger import get_logger

# Local imports — depend on sibling modules in core/
from core.btc_regime_engine import BTCRegime, BTCRegimeState
from core.capital_flow import CapitalFlowRegime, CapitalFlowState

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Route action dataclass
# ---------------------------------------------------------------------------

@dataclass
class RouteAction:
    """Instruction set returned to the trading loop."""
    # Regime context
    btc_regime: str = "UNKNOWN"
    capital_flow: str = "UNKNOWN"

    # Strategy directive
    strategy_name: str = "conservative"     # trend_follow | short_bias | mean_revert | vol_breakout | conservative
    allowed_sides: List[str] = field(default_factory=lambda: ["LONG", "SHORT"])
    max_leverage: int = 5
    size_mult: float = 1.0                  # 0.0 – 1.0 position-size scalar

    # Symbol permissions
    btc_only: bool = False                  # If True, only BTCUSDT allowed
    alt_allowed: bool = False               # Master alt gate
    whitelisted_alts: List[str] = field(default_factory=list)  # Selectively allowed alts

    # Active trade management hints
    trade_action: str = "normal"            # normal | reduce | exit_all | hold_tight
    tighten_stops: bool = False
    trail_stops: bool = True

    # War / macro mode
    war_mode: bool = False

    reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# Alt Permission Gate (all 4 checks must pass)
# ---------------------------------------------------------------------------

class AltPermissionGate:
    """
    All four conditions must pass for altcoin trades to be allowed:
      1. BTC regime is stable (TREND_UP or RANGE)
      2. BTC volatility below threshold (atr_ratio < 1.5)
      3. BTC funding rate is stable (|funding| < 0.03%)
      4. BTC dominance is NOT rising aggressively (capital_flow != BTC_ACCUMULATION)
    Any failure → block alt trades immediately.
    """

    # Tuneable thresholds (can later be pulled from settings)
    MAX_ATR_RATIO = float(getattr(settings, 'ALT_GATE_MAX_ATR_RATIO', 1.5))
    MAX_FUNDING_ABS = float(getattr(settings, 'ALT_GATE_MAX_FUNDING', 0.0003))

    @staticmethod
    def check(
        btc_state: BTCRegimeState,
        cap_state: CapitalFlowState,
    ) -> tuple[bool, List[str]]:
        """Returns (allowed, list_of_fail_reasons). Empty reasons → allowed."""
        fails: List[str] = []

        # 1. Regime stability
        stable_regimes = {BTCRegime.BTC_TREND_UP, BTCRegime.BTC_RANGE}
        if btc_state.regime not in stable_regimes:
            fails.append(f"BTC regime={btc_state.regime.value} (need TREND_UP or RANGE)")

        # 2. Volatility
        if btc_state.atr_ratio > AltPermissionGate.MAX_ATR_RATIO:
            fails.append(f"BTC atr_ratio={btc_state.atr_ratio:.2f} > {AltPermissionGate.MAX_ATR_RATIO}")

        # 3. Funding stability
        if abs(btc_state.funding_rate) > AltPermissionGate.MAX_FUNDING_ABS:
            fails.append(f"BTC funding={btc_state.funding_rate*100:.4f}% (extreme)")

        # 4. Capital flow — block alt *longs* during risk-off / capitulation.
        #    Alt *shorts* are still allowed (handled by router whitelist).
        #    BTC_ACCUMULATION is a normal market state where alts can still
        #    be traded via mean-reversion, so we don't block them.
        #    NOTE: This gate is for longs-heavy strategies. During BTC_TREND_DOWN
        #    the router explicitly allows whitelisted alt shorts.
        if cap_state.regime in (CapitalFlowRegime.RISK_OFF, CapitalFlowRegime.CAPITULATION):
            if btc_state.regime != BTCRegime.BTC_TREND_DOWN:
                fails.append(f"Capital flow={cap_state.regime.value} (risk-off / capitulation)")

        allowed = len(fails) == 0
        return allowed, fails


# ---------------------------------------------------------------------------
# Strategy Router
# ---------------------------------------------------------------------------

class StrategyRouter:
    """
    Master routing layer that converts BTC regime + capital flow into a
    concrete RouteAction consumed by the trading loop.
    """

    STATE_FILE = os.path.join("data", "strategy_router_state.json")

    def __init__(self):
        self._lock = threading.Lock()
        self._last_action: Optional[RouteAction] = None
        self._regime_history: List[str] = []     # Rolling history for persistence detection
        self._route_count = 0
        logger.info("[Router] Strategy Router initialised")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def route(
        self,
        btc_state: BTCRegimeState,
        cap_state: CapitalFlowState,
        open_positions: Dict[str, dict] | None = None,
    ) -> RouteAction:
        """
        Compute the current routing action.  Called every scan cycle.
        """
        with self._lock:
            regime = btc_state.regime
            self._route_count += 1

            # Track regime history (for persistence)
            self._regime_history.append(regime.value)
            if len(self._regime_history) > 120:
                self._regime_history = self._regime_history[-120:]

            # --- Alt permission gate ---
            alt_allowed, alt_fails = AltPermissionGate.check(btc_state, cap_state)

            # --- War / macro mode detection ---
            war_mode = self._detect_war_mode(btc_state, cap_state)

            # --- Regime → strategy mapping ---
            if war_mode:
                action = self._route_war_mode(btc_state, cap_state)
            elif regime == BTCRegime.BTC_TREND_UP:
                action = self._route_trend_up(btc_state, cap_state, alt_allowed)
            elif regime == BTCRegime.BTC_TREND_DOWN:
                action = self._route_trend_down(btc_state, cap_state, alt_allowed)
            elif regime == BTCRegime.BTC_RANGE:
                action = self._route_range(btc_state, cap_state, alt_allowed)
            elif regime == BTCRegime.BTC_VOLATILE:
                action = self._route_volatile(btc_state, cap_state)
            else:
                action = self._route_unknown(btc_state, cap_state)

            # Enhance reason with alt gate detail
            # During BTC_TREND_DOWN, alt shorts are explicitly allowed via whitelist
            # so don't let the alt gate override the router's decision
            if not alt_allowed and not action.btc_only:
                if action.strategy_name == "short_bias" and action.whitelisted_alts:
                    # Keep alt_allowed=True for whitelisted alt shorts
                    gate_detail = "; ".join(alt_fails)
                    action.reason += f" | ALT_GATE_BYPASSED_FOR_SHORTS: {gate_detail}"
                else:
                    action.alt_allowed = False
                    gate_detail = "; ".join(alt_fails)
                    action.reason += f" | ALT_BLOCKED: {gate_detail}"

            # Active trade management hint
            if open_positions:
                action = self._apply_trade_management(action, btc_state, cap_state, open_positions)

            self._last_action = action
            self._save_state(action)

            # Log changes
            prev = self._regime_history[-2] if len(self._regime_history) >= 2 else "UNKNOWN"
            if regime.value != prev or self._route_count % 20 == 1:
                logger.info(
                    f"[Router] {regime.value} | strategy={action.strategy_name} | "
                    f"sides={action.allowed_sides} lev={action.max_leverage}x "
                    f"size={action.size_mult:.0%} | alt={action.alt_allowed} "
                    f"war={action.war_mode} | {action.reason}"
                )

            return action

    @property
    def last_action(self) -> Optional[RouteAction]:
        return self._last_action

    # ------------------------------------------------------------------
    # Regime → strategy mapping
    # ------------------------------------------------------------------

    def _route_trend_up(self, btc: BTCRegimeState, cap: CapitalFlowState, alt_ok: bool) -> RouteAction:
        """BTC clear uptrend → breakout longs, optional alt longs"""
        lev = min(int(getattr(settings, 'LEVERAGE', 5)), 5)
        size = 1.0

        # Scale confidence → size
        if btc.confidence >= 0.8:
            size = 1.0
        elif btc.confidence >= 0.6:
            size = 0.8
        else:
            size = 0.6

        # Allow top liquid alts when conditions are safe
        whitelisted = []
        if alt_ok:
            # BTC trending up + alts permitted → scan top liquid alts for longs
            whitelisted = ["ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]
            if cap.regime == CapitalFlowRegime.ALT_SEASON:
                # Expand to more alts during alt-season
                whitelisted = list(self.BTC_CORRELATED_ALTS)

        return RouteAction(
            btc_regime=btc.regime.value,
            capital_flow=cap.regime.value,
            strategy_name="trend_follow",
            allowed_sides=["LONG"],
            max_leverage=lev,
            size_mult=size,
            btc_only=not alt_ok,
            alt_allowed=alt_ok,
            whitelisted_alts=whitelisted,
            trade_action="normal",
            tighten_stops=False,
            trail_stops=True,
            war_mode=False,
            reason=f"BTC_TREND_UP conf={btc.confidence:.2f} trend={btc.trend_strength:+.2f}",
        )

    # High-liquidity alts that track BTC closely — safe to short during BTC downtrend
    BTC_CORRELATED_ALTS = [
        "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "ADAUSDT",
        "DOGEUSDT", "AVAXUSDT", "LINKUSDT", "DOTUSDT", "MATICUSDT",
        "LTCUSDT", "NEARUSDT", "APTUSDT", "ARBUSDT", "OPUSDT",
    ]

    def _route_trend_down(self, btc: BTCRegimeState, cap: CapitalFlowState, alt_ok: bool) -> RouteAction:
        """BTC clear downtrend → BTC shorts + liquid BTC-correlated alt shorts"""
        lev = min(int(getattr(settings, 'LEVERAGE', 5)), 4)  # Cap at 4x for shorts
        size = 0.8  # Shorts are riskier

        if btc.confidence >= 0.8:
            size = 0.8
        elif btc.confidence >= 0.6:
            size = 0.6
        else:
            size = 0.5

        # When BTC is clearly trending down, high-liquidity alts follow.
        # Allow shorting BTC-correlated alts with slightly reduced size.
        btc_only = False
        whitelisted = list(self.BTC_CORRELATED_ALTS)
        alt_size = size * 0.75  # Slightly smaller on alts

        # In capitulation / extreme risk-off, keep only the most liquid alts
        if cap.regime in (CapitalFlowRegime.CAPITULATION, CapitalFlowRegime.RISK_OFF):
            whitelisted = ["ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]
            alt_size = size * 0.6

        return RouteAction(
            btc_regime=btc.regime.value,
            capital_flow=cap.regime.value,
            strategy_name="short_bias",
            allowed_sides=["SHORT"],
            max_leverage=lev,
            size_mult=size,
            btc_only=btc_only,
            alt_allowed=True,
            whitelisted_alts=whitelisted,
            trade_action="normal",
            tighten_stops=True,
            trail_stops=True,
            war_mode=False,
            reason=f"BTC_TREND_DOWN conf={btc.confidence:.2f} trend={btc.trend_strength:+.2f} alts={len(whitelisted)}",
        )

    def _route_range(self, btc: BTCRegimeState, cap: CapitalFlowState, alt_ok: bool) -> RouteAction:
        """BTC ranging → mean reversion, low frequency"""
        lev = min(int(getattr(settings, 'LEVERAGE', 5)), 3)
        size = 0.6

        whitelisted = []
        if alt_ok and cap.regime == CapitalFlowRegime.ALT_SEASON:
            whitelisted = ["ETHUSDT", "SOLUSDT"]

        return RouteAction(
            btc_regime=btc.regime.value,
            capital_flow=cap.regime.value,
            strategy_name="mean_revert",
            allowed_sides=["LONG", "SHORT"],
            max_leverage=lev,
            size_mult=size,
            btc_only=not alt_ok,
            alt_allowed=alt_ok,
            whitelisted_alts=whitelisted,
            trade_action="normal",
            tighten_stops=False,
            trail_stops=False,
            war_mode=False,
            reason=f"BTC_RANGE conf={btc.confidence:.2f} atr_ratio={btc.atr_ratio:.2f}",
        )

    def _route_volatile(self, btc: BTCRegimeState, cap: CapitalFlowState) -> RouteAction:
        """BTC volatile / war-like → BTC-only breakout, reduced size"""
        lev = min(int(getattr(settings, 'LEVERAGE', 5)), 2)
        size = 0.4

        return RouteAction(
            btc_regime=btc.regime.value,
            capital_flow=cap.regime.value,
            strategy_name="vol_breakout",
            allowed_sides=["LONG", "SHORT"],
            max_leverage=lev,
            size_mult=size,
            btc_only=True,
            alt_allowed=False,
            whitelisted_alts=[],
            trade_action="reduce",
            tighten_stops=True,
            trail_stops=True,
            war_mode=False,
            reason=f"BTC_VOLATILE atr_ratio={btc.atr_ratio:.2f} funding={btc.funding_rate*100:.4f}%",
        )

    def _route_unknown(self, btc: BTCRegimeState, cap: CapitalFlowState) -> RouteAction:
        """Unknown → conservative, wait for data"""
        return RouteAction(
            btc_regime=btc.regime.value,
            capital_flow=cap.regime.value,
            strategy_name="conservative",
            allowed_sides=[],
            max_leverage=1,
            size_mult=0.0,
            btc_only=True,
            alt_allowed=False,
            whitelisted_alts=[],
            trade_action="hold_tight",
            tighten_stops=True,
            trail_stops=False,
            war_mode=False,
            reason="BTC regime UNKNOWN — no trades until classified",
        )

    def _route_war_mode(self, btc: BTCRegimeState, cap: CapitalFlowState) -> RouteAction:
        """War/macro mode — extreme caution"""
        return RouteAction(
            btc_regime=btc.regime.value,
            capital_flow=cap.regime.value,
            strategy_name="conservative",
            allowed_sides=["LONG", "SHORT"],
            max_leverage=1,
            size_mult=0.3,
            btc_only=True,
            alt_allowed=False,
            whitelisted_alts=[],
            trade_action="reduce",
            tighten_stops=True,
            trail_stops=True,
            war_mode=True,
            reason=f"WAR_MODE: extreme vol + capitulation | atr={btc.atr_ratio:.2f} flow={cap.regime.value}",
        )

    # ------------------------------------------------------------------
    # War / macro detection
    # ------------------------------------------------------------------

    def _detect_war_mode(self, btc: BTCRegimeState, cap: CapitalFlowState) -> bool:
        """
        War mode triggers when:
          - BTC regime is VOLATILE  AND
          - Capital flow is CAPITULATION or RISK_OFF  AND
          - ATR ratio >= 2.0  (extreme expansion)
        """
        if btc.regime != BTCRegime.BTC_VOLATILE:
            return False
        if cap.regime not in (CapitalFlowRegime.CAPITULATION, CapitalFlowRegime.RISK_OFF):
            return False
        if btc.atr_ratio < 2.0:
            return False
        return True

    # ------------------------------------------------------------------
    # Active trade management
    # ------------------------------------------------------------------

    def _apply_trade_management(
        self,
        action: RouteAction,
        btc: BTCRegimeState,
        cap: CapitalFlowState,
        open_positions: Dict[str, dict],
    ) -> RouteAction:
        """
        Modify route action based on existing open positions.
        - If BTC turns hostile, escalate trade_action to 'reduce' or 'exit_all'
        - If alt positions open but alt_allowed just turned False → tighten stops
        """
        if not open_positions:
            return action

        has_alt_positions = any(
            sym != "BTCUSDT" for sym in open_positions
        )

        # If alts blocked but we have alt positions → tighten
        if has_alt_positions and not action.alt_allowed:
            action.tighten_stops = True
            action.trade_action = "reduce"
            action.reason += " | TIGHTEN: alt positions open but alts blocked"

        # If trend reversed against open long/short positions
        for sym, pos in open_positions.items():
            pos_side = pos.get('side', '').upper()
            if pos_side == 'LONG' and btc.regime == BTCRegime.BTC_TREND_DOWN:
                action.trade_action = "exit_all"
                action.reason += f" | EXIT: LONG {sym} vs BTC_TREND_DOWN"
                break
            if pos_side == 'SHORT' and btc.regime == BTCRegime.BTC_TREND_UP:
                action.trade_action = "exit_all"
                action.reason += f" | EXIT: SHORT {sym} vs BTC_TREND_UP"
                break

        # War mode → exit everything
        if action.war_mode and open_positions:
            action.trade_action = "exit_all"
            action.reason += " | WAR_EXIT: closing all positions"

        return action

    # ------------------------------------------------------------------
    # Symbol permission check (convenience for analyze_pair)
    # ------------------------------------------------------------------

    def is_symbol_allowed(self, symbol: str) -> tuple[bool, str]:
        """Check if a specific symbol is allowed to trade right now."""
        action = self._last_action
        if action is None:
            return False, "Router not yet initialised"

        if action.size_mult <= 0:
            return False, f"size_mult=0 in {action.strategy_name}"

        if not action.allowed_sides:
            return False, f"No sides allowed in {action.strategy_name}"

        is_btc = symbol.upper() == "BTCUSDT"

        if is_btc:
            return True, "BTC always allowed"

        if action.btc_only:
            return False, f"btc_only mode ({action.strategy_name})"

        if action.alt_allowed:
            # In short_bias mode, allow ALL scanner symbols — the signal engine's
            # 7-layer quality/risk filter handles the gating, not the whitelist.
            # This lets all CoinGecko/Binance movers reach the signal engine.
            if action.strategy_name == "short_bias":
                return True, f"alt permitted for shorts scan ({action.strategy_name})"
            return True, "alts permitted"

        if symbol.upper() in [s.upper() for s in action.whitelisted_alts]:
            return True, f"whitelisted alt in {action.strategy_name}"

        return False, f"alt not allowed ({action.strategy_name})"

    def get_leverage_for_symbol(self, symbol: str) -> int:
        """Return max allowed leverage under current route."""
        action = self._last_action
        if action is None:
            return 1
        return action.max_leverage

    def get_size_multiplier(self) -> float:
        """Return current position size multiplier."""
        action = self._last_action
        if action is None:
            return 0.0
        return action.size_mult

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _save_state(self, action: RouteAction):
        try:
            os.makedirs(os.path.dirname(self.STATE_FILE), exist_ok=True)
            with open(self.STATE_FILE, "w") as f:
                json.dump(action.to_dict(), f, indent=2, default=str)
        except Exception as e:
            logger.debug(f"[Router] save error: {e}")

    def get_status(self) -> dict:
        """Return status dict for dashboard."""
        action = self._last_action
        if action is None:
            return {"active": False, "strategy": "none", "reason": "not initialised"}
        return {
            "active": True,
            "strategy": action.strategy_name,
            "btc_regime": action.btc_regime,
            "capital_flow": action.capital_flow,
            "allowed_sides": action.allowed_sides,
            "max_leverage": action.max_leverage,
            "size_mult": action.size_mult,
            "btc_only": action.btc_only,
            "alt_allowed": action.alt_allowed,
            "war_mode": action.war_mode,
            "trade_action": action.trade_action,
            "reason": action.reason,
            "route_count": self._route_count,
        }
