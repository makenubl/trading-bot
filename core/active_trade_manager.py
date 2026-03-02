"""
Active Trade Manager  (Regime-Reactive Position Management)
============================================================
Monitors open trades and reacts to BTC regime changes:

    - Reduce exposure  if BTC turns hostile
    - Exit early        if capital flow invalidates thesis
    - Scale out partial if structure supports
    - Trail stops       only when trend supports
    - War/Macro mode    emergency de-risk

Runs inside the position_monitor thread (every 5 s cycle).
"""
from __future__ import annotations

import time
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional, Dict, List

from config import settings
from utils.logger import get_logger
from core.btc_regime_engine import BTCRegime, BTCRegimeState
from core.strategy_router import RouteAction

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Trade management actions
# ---------------------------------------------------------------------------

@dataclass
class TradeManagementAction:
    symbol: str
    action: str            # "hold" | "tighten_sl" | "exit" | "partial_close" | "trail"
    reason: str
    new_sl: Optional[float] = None
    close_pct: float = 0.0  # 0-1, fraction to close for partial


class ActiveTradeManager:
    """
    Regime-reactive trade manager.  Called repeatedly from position_monitor.
    Evaluates every open position against current BTC regime + route action
    and returns a list of management actions.
    """

    TIGHTEN_FACTOR = 0.5     # Move SL 50 % closer to entry on tighten
    PARTIAL_CLOSE_PCT = 0.5  # Close 50 % of position on partial-close
    MIN_ACTION_INTERVAL = 30 # Seconds between actions on same symbol

    def __init__(self):
        self._lock = threading.Lock()
        self._last_action_time: Dict[str, float] = {}
        self._regime_when_entered: Dict[str, str] = {}  # symbol → regime at entry
        logger.info("[ActiveTrade] Active Trade Manager initialised")

    # ------------------------------------------------------------------
    # Record entry regime (called when trade opens)
    # ------------------------------------------------------------------

    def record_entry(self, symbol: str, regime: str):
        """Store the BTC regime when a position was opened."""
        with self._lock:
            self._regime_when_entered[symbol] = regime

    def record_exit(self, symbol: str):
        """Clean up when position closes."""
        with self._lock:
            self._regime_when_entered.pop(symbol, None)
            self._last_action_time.pop(symbol, None)

    # ------------------------------------------------------------------
    # Evaluate all open positions
    # ------------------------------------------------------------------

    def evaluate(
        self,
        open_positions: Dict[str, dict],
        btc_state: BTCRegimeState,
        route_action: RouteAction,
        current_prices: Dict[str, float] | None = None,
    ) -> List[TradeManagementAction]:
        """
        Evaluate all positions and return management actions.

        Args:
            open_positions: {symbol: {side, entry_price, quantity, unrealized_pnl, ...}}
            btc_state: current BTC regime state
            route_action: current strategy router action
            current_prices: {symbol: price} from WS

        Returns:
            List of TradeManagementAction
        """
        if not open_positions:
            return []

        actions: List[TradeManagementAction] = []
        now = time.time()

        with self._lock:
            for symbol, pos in open_positions.items():
                # Rate limit per symbol
                last = self._last_action_time.get(symbol, 0)
                if now - last < self.MIN_ACTION_INTERVAL:
                    continue

                action = self._evaluate_single(
                    symbol, pos, btc_state, route_action, current_prices
                )
                if action and action.action != "hold":
                    actions.append(action)
                    self._last_action_time[symbol] = now

        return actions

    # ------------------------------------------------------------------
    # Single position evaluation
    # ------------------------------------------------------------------

    def _evaluate_single(
        self,
        symbol: str,
        pos: dict,
        btc: BTCRegimeState,
        route: RouteAction,
        prices: Dict[str, float] | None,
    ) -> TradeManagementAction:

        side = (pos.get('side') or '').upper()
        entry_price = float(pos.get('entry_price', 0) or 0)
        pnl = float(pos.get('unrealized_pnl', 0) or 0)
        current_price = (prices or {}).get(symbol, entry_price)
        entry_regime = self._regime_when_entered.get(symbol, "UNKNOWN")

        # ---- War mode: exit everything ----
        if route.war_mode:
            return TradeManagementAction(
                symbol=symbol,
                action="exit",
                reason=f"WAR_MODE: closing {symbol} {side}",
            )

        # ---- Route says exit_all ----
        if route.trade_action == "exit_all":
            return TradeManagementAction(
                symbol=symbol,
                action="exit",
                reason=f"ROUTE_EXIT_ALL: {route.reason}",
            )

        # ---- Regime-vs-side mismatch ----
        if side == "LONG" and btc.regime == BTCRegime.BTC_TREND_DOWN:
            # Long open during BTC downtrend → exit immediately
            return TradeManagementAction(
                symbol=symbol,
                action="exit",
                reason=f"LONG vs BTC_TREND_DOWN — regime invalidates thesis",
            )

        if side == "SHORT" and btc.regime == BTCRegime.BTC_TREND_UP:
            return TradeManagementAction(
                symbol=symbol,
                action="exit",
                reason=f"SHORT vs BTC_TREND_UP — regime invalidates thesis",
            )

        # ---- Alt in BTC-only mode: tighten or close ----
        is_alt = symbol.upper() != "BTCUSDT"
        if is_alt and route.btc_only:
            if pnl > 0:
                # In profit → tighten stop to lock profit
                new_sl = self._calc_tightened_sl(side, entry_price, current_price)
                return TradeManagementAction(
                    symbol=symbol,
                    action="tighten_sl",
                    reason=f"Alt {symbol} in btc_only mode — tightening SL (in profit ${pnl:.2f})",
                    new_sl=new_sl,
                )
            else:
                # In loss → exit
                return TradeManagementAction(
                    symbol=symbol,
                    action="exit",
                    reason=f"Alt {symbol} in btc_only mode with loss ${pnl:.2f} — exiting",
                )

        # ---- Route says reduce ----
        if route.trade_action == "reduce":
            if pnl > 0:
                return TradeManagementAction(
                    symbol=symbol,
                    action="partial_close",
                    reason=f"REDUCE: partial close {symbol} (profit ${pnl:.2f})",
                    close_pct=self.PARTIAL_CLOSE_PCT,
                )
            else:
                new_sl = self._calc_tightened_sl(side, entry_price, current_price)
                return TradeManagementAction(
                    symbol=symbol,
                    action="tighten_sl",
                    reason=f"REDUCE: tighten SL on {symbol} (loss ${pnl:.2f})",
                    new_sl=new_sl,
                )

        # ---- Regime changed from entry regime (not direct mismatch, but drift) ----
        if entry_regime != btc.regime.value and entry_regime != "UNKNOWN":
            if btc.regime == BTCRegime.BTC_VOLATILE:
                new_sl = self._calc_tightened_sl(side, entry_price, current_price)
                return TradeManagementAction(
                    symbol=symbol,
                    action="tighten_sl",
                    reason=f"Regime drifted {entry_regime}→{btc.regime.value}: tightening SL",
                    new_sl=new_sl,
                )

        # ---- Trailing stop hint ----
        if route.trail_stops and pnl > 0:
            # Don't return action here — trailing is handled by order_manager
            pass

        # ---- Default: hold ----
        return TradeManagementAction(
            symbol=symbol,
            action="hold",
            reason="No management action needed",
        )

    # ------------------------------------------------------------------
    # SL calculation helpers
    # ------------------------------------------------------------------

    def _calc_tightened_sl(self, side: str, entry_price: float, current_price: float) -> float:
        """Move SL closer to current price (50 % of remaining distance)."""
        if entry_price <= 0 or current_price <= 0:
            return 0.0

        if side == "LONG":
            # SL below current price; move it up
            new_sl = current_price - (current_price - entry_price) * self.TIGHTEN_FACTOR
            return max(new_sl, entry_price)   # Never worse than entry (breakeven at worst)
        else:
            # SHORT: SL above current price; move it down
            new_sl = current_price + (entry_price - current_price) * self.TIGHTEN_FACTOR
            return min(new_sl, entry_price)
