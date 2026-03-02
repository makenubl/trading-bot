"""
Risk & Trade Manager Agent
============================
MONITOR, PROTECT, CLOSE — never OPEN.

Responsibilities:
  • Pre-trade gate: can we afford a new position?
  • Open position health: regime mismatch, drawdown, liq proximity
  • Emergency kill-switch: war mode, max drawdown
  • Produce EXIT signals when conditions mandate closing
  • Rate-limit trade frequency
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Dict, List

from agents.base import BaseAgent, AgentVerdict, Signal
from config import settings
from utils.logger import get_logger

logger = get_logger("agent.risk")


class RiskAgent(BaseAgent):
    NAME = "risk"

    def __init__(self, risk_manager, futures_risk=None, active_trade_mgr=None,
                 exchange=None):
        super().__init__()
        self.risk_manager = risk_manager
        self.futures_risk = futures_risk
        self.active_trade_mgr = active_trade_mgr
        self.exchange = exchange

        # Emergency state
        self._war_mode = False
        self._war_reason = ""

    def analyze(self, context: Dict[str, Any]) -> AgentVerdict:
        """
        Evaluate risk state. This agent CAN veto new trades and CAN
        emit EXIT signals for existing positions.
        """
        reasons: List[str] = []
        allow = True
        veto = False
        veto_reason = ""
        signal = Signal.NO_TRADE
        confidence = 0.7  # default moderate confidence in risk assessment

        # ── 1. War-mode check ──
        route_action = context.get("route_action")
        if route_action and getattr(route_action, 'war_mode', False):
            self._war_mode = True
            self._war_reason = "BTC-Led war mode"
            return AgentVerdict(
                agent_name=self.NAME,
                signal=Signal.EXIT,
                confidence=1.0,
                allow_trade=False,
                veto=True,
                veto_reason="WAR MODE — close all positions",
                reasons=["War mode activated by strategy router"],
                data={"action": "exit_all", "war_mode": True},
            )

        # ── 2. Risk manager gate ──
        can_trade, rm_reason = self.risk_manager.can_trade()
        if not can_trade:
            reasons.append(f"RiskManager: {rm_reason}")
            allow = False

        # ── 3. Futures risk engine gate ──
        if self.futures_risk:
            can_trade_v2, fre_reason = self.futures_risk.can_trade()
            if not can_trade_v2:
                reasons.append(f"FuturesRisk: {fre_reason}")
                allow = False

        # ── 4. Open position health ──
        exit_signals = self._check_open_positions(context)
        if exit_signals:
            # If we need to exit, that takes priority
            return AgentVerdict(
                agent_name=self.NAME,
                signal=Signal.EXIT,
                confidence=0.9,
                allow_trade=False,
                veto=True,
                veto_reason="Positions need closing",
                reasons=[f"EXIT: {es['reason']}" for es in exit_signals],
                data={
                    "action": "exit",
                    "exit_signals": exit_signals,
                    "open_risk": self._get_risk_summary(),
                },
            )

        # ── 5. Drawdown check ──
        dd_pct = self._get_drawdown_pct()
        if dd_pct > 3.0:
            reasons.append(f"Drawdown {dd_pct:.1f}% — reducing exposure")
            confidence = max(0.3, confidence - dd_pct * 0.05)
            if dd_pct > 5.0:
                allow = False
                veto = True
                veto_reason = f"Drawdown {dd_pct:.1f}% exceeds threshold"

        # ── 6. Consecutive losses ──
        consec = self._get_consecutive_losses()
        if consec >= 3:
            reasons.append(f"Consecutive losses: {consec}")
            confidence -= consec * 0.08
            if consec >= 5:
                allow = False
                veto = True
                veto_reason = f"{consec} consecutive losses — pause trading"

        # ── 7. Daily PnL check ──
        daily_pnl = self._get_daily_pnl()
        if daily_pnl < 0:
            reasons.append(f"Daily PnL: ${daily_pnl:.4f}")
            confidence -= 0.05

        # ── 8. Position count ──
        n_pos = len(self.risk_manager.open_positions)
        max_pos = getattr(settings, 'MAX_OPEN_POSITIONS', 1)
        if n_pos >= max_pos:
            allow = False
            reasons.append(f"Max positions reached ({n_pos}/{max_pos})")

        # ── Compile result ──
        if not reasons:
            reasons.append("All risk checks passed")

        if not allow and not veto:
            veto = True
            veto_reason = reasons[0] if reasons else "Risk check failed"

        # EXIT is only for war-mode / position-health (handled above via
        # early returns).  Gating conditions (bad hours, drawdown, max
        # positions, etc.) are vetoes — use NO_TRADE so supervisor still
        # lets the scan-phase write engine_status.
        return AgentVerdict(
            agent_name=self.NAME,
            signal=Signal.NO_TRADE,
            confidence=max(0.1, confidence),
            allow_trade=allow,
            veto=veto,
            veto_reason=veto_reason,
            reasons=reasons,
            data={
                "can_trade": allow,
                "drawdown_pct": dd_pct,
                "consecutive_losses": consec,
                "daily_pnl": daily_pnl,
                "open_positions": n_pos,
                "max_positions": max_pos,
                "risk_level": self._get_risk_level(),
            },
        )

    # ------------------------------------------------------------------
    # Position health checks
    # ------------------------------------------------------------------

    def _check_open_positions(self, context: Dict[str, Any]) -> List[dict]:
        """Check if any open positions need closing."""
        exits = []

        if not self.risk_manager.open_positions:
            return exits

        btc_verdict = context.get("btc_verdict")
        regime = btc_verdict.data.get("regime", "UNKNOWN") if btc_verdict else "UNKNOWN"

        for symbol, pos in self.risk_manager.open_positions.items():
            side = (pos.get('side') or '').upper()

            # Regime mismatch → exit
            if side == "LONG" and regime == "BTC_TREND_DOWN":
                exits.append({
                    "symbol": symbol,
                    "reason": f"LONG vs BTC_TREND_DOWN regime mismatch",
                    "urgency": "high",
                })
            elif side == "SHORT" and regime == "BTC_TREND_UP":
                exits.append({
                    "symbol": symbol,
                    "reason": f"SHORT vs BTC_TREND_UP regime mismatch",
                    "urgency": "high",
                })

            # Large unrealized loss → consider exit
            pnl = float(pos.get('unrealized_pnl', 0) or 0)
            balance = self.risk_manager.current_capital
            if balance > 0 and pnl < 0:
                loss_pct = abs(pnl) / balance * 100
                if loss_pct > 3.0:
                    exits.append({
                        "symbol": symbol,
                        "reason": f"Unrealized loss {loss_pct:.1f}% of balance",
                        "urgency": "medium",
                    })

        return exits

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_drawdown_pct(self) -> float:
        try:
            if self.futures_risk:
                return float(getattr(self.futures_risk.daily_state,
                                     'current_drawdown_pct', 0) or 0)
            return float(getattr(self.risk_manager.daily_stats,
                                'max_drawdown', 0) or 0)
        except Exception:
            return 0.0

    def _get_consecutive_losses(self) -> int:
        try:
            if self.futures_risk:
                return int(getattr(self.futures_risk.daily_state,
                                   'consecutive_losses', 0) or 0)
            return 0
        except Exception:
            return 0

    def _get_daily_pnl(self) -> float:
        try:
            return float(getattr(self.risk_manager.daily_stats,
                                'realized_pnl', 0) or 0)
        except Exception:
            return 0.0

    def _get_risk_level(self) -> str:
        try:
            if self.futures_risk:
                return self.futures_risk.get_risk_level().value
        except Exception:
            pass
        return "NORMAL"

    def _get_risk_summary(self) -> dict:
        return {
            "drawdown_pct": self._get_drawdown_pct(),
            "consecutive_losses": self._get_consecutive_losses(),
            "daily_pnl": self._get_daily_pnl(),
            "risk_level": self._get_risk_level(),
            "open_positions": len(self.risk_manager.open_positions),
        }

    # ------------------------------------------------------------------
    # Public: execute exit signals
    # ------------------------------------------------------------------

    def execute_exits(self, exit_signals: List[dict], order_manager) -> int:
        """
        Close positions identified by risk analysis.

        Returns:
            Number of positions closed.
        """
        closed = 0
        for es in exit_signals:
            symbol = es.get("symbol")
            reason = es.get("reason", "risk_agent")
            try:
                logger.warning(f"[Risk] Closing {symbol}: {reason}")
                order_manager.close_position(symbol, reason=f"RiskAgent: {reason}")
                if self.active_trade_mgr:
                    try:
                        self.active_trade_mgr.record_exit(symbol)
                    except Exception:
                        pass
                closed += 1
            except Exception as e:
                logger.error(f"[Risk] Failed to close {symbol}: {e}")
        return closed
