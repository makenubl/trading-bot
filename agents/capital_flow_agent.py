"""
Capital Flow & Dominance Agent
===============================
Tracks where money is moving – not price noise.

Integrates:
  - CapitalFlowTracker (CoinGecko total mcap + BTC.D)
  - BTC Dominance Service (enhanced delta tracking)

Gate rule:
  Rising BTC.D fast  →  No new alt longs.
"""
from __future__ import annotations

from typing import Any, Dict

from agents.base import BaseAgent, AgentVerdict, Signal
from services.btc_dominance_service import BTCDominanceService
from utils.logger import get_logger

logger = get_logger("agent.capital_flow")


class CapitalFlowAgent(BaseAgent):
    NAME = "capital_flow"

    def __init__(self, capital_flow_tracker):
        super().__init__()
        self.tracker = capital_flow_tracker    # core.capital_flow.CapitalFlowTracker
        self.dom_service = BTCDominanceService()

    # ------------------------------------------------------------------
    def analyze(self, context: Dict[str, Any]) -> AgentVerdict:
        state = self.tracker.update()
        regime = state.regime.value

        # Enrich with dominance service
        dom = self.dom_service.update(state.btc_dominance, state.total_mcap_usd)

        veto = False
        veto_reason = ""
        shorts_only = False
        reasons = []
        alt_allowed = state.alt_safe

        # Capital flow classification
        if regime == "ALT_SEASON":
            reasons.append("Capital rotating into alts – alts favoured")
            alt_allowed = True

        elif regime == "BTC_ACCUMULATION":
            reasons.append("BTC absorbing capital – alts risky but tradeable")
            alt_allowed = True  # BTC_ACCUMULATION is not hostile

        elif regime == "RISK_OFF":
            reasons.append("Risk-off: total down + BTC.D up – alts dangerous, shorts only")
            alt_allowed = False
            shorts_only = True

        elif regime == "CAPITULATION":
            reasons.append("Full capitulation – shorts only, profit from downturn")
            alt_allowed = False
            shorts_only = True

        # BTC.D hard rule: if dominance rising fast → block alt longs
        if dom["dominance_accel"] > 0.5:  # BTC.D accelerating strongly
            alt_allowed = False
            reasons.append(f"BTC.D accelerating +{dom['dominance_accel']:.2f}%/h – blocking alt longs")

        # Confidence based on data freshness & clarity
        conf = 0.7 if state.update_count > 0 else 0.3
        if regime in ("RISK_OFF", "CAPITULATION"):
            conf = min(1.0, conf + 0.2)
        if regime == "ALT_SEASON":
            conf = min(1.0, conf + 0.1)

        return AgentVerdict(
            agent_name=self.NAME,
            signal=Signal.NO_TRADE,  # Capital agent doesn't pick direction
            confidence=conf,
            allow_trade=not veto,
            veto=veto,
            veto_reason=veto_reason,
            reasons=reasons,
            data={
                "regime": regime,
                "alt_allowed": alt_allowed,
                "total_mcap": state.total_mcap_usd,
                "mcap_change_24h": state.total_mcap_change_24h,
                "btc_dominance": state.btc_dominance,
                "btc_d_rising": state.btc_dominance_rising,
                "dominance_trend": dom["dominance_trend"],
                "dominance_accel": dom["dominance_accel"],
                "risk_state": dom["risk_state"],
                "shorts_only": shorts_only,
            },
        )
