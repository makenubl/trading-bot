"""
BTC Regime Agent  (Leader)
===========================
Defines market regime.  No trade exists without this agent.

Uses the existing BTCRegimeEngine for heavy lifting, but wraps it
in the agent contract with structured verdict output.
"""
from __future__ import annotations

from typing import Any, Dict

from agents.base import BaseAgent, AgentVerdict, Signal
from utils.logger import get_logger

logger = get_logger("agent.btc_regime")


class BTCRegimeAgent(BaseAgent):
    NAME = "btc_regime"

    def __init__(self, btc_regime_engine):
        super().__init__()
        self.engine = btc_regime_engine  # core.btc_regime_engine.BTCRegimeEngine

    # ------------------------------------------------------------------
    def analyze(self, context: Dict[str, Any]) -> AgentVerdict:
        state = self.engine.classify()
        regime = state.regime.value
        conf = state.confidence
        trend = state.trend_strength

        # Map regime → directional signal
        signal = Signal.NO_TRADE
        allow = True
        veto = False
        veto_reason = ""
        reasons = []

        if regime == "BTC_TREND_UP":
            signal = Signal.LONG
            reasons.append(f"BTC uptrend (trend={trend:+.2f} conf={conf:.0%})")

        elif regime == "BTC_TREND_DOWN":
            signal = Signal.SHORT
            reasons.append(f"BTC downtrend (trend={trend:+.2f} conf={conf:.0%})")

        elif regime == "BTC_RANGE":
            signal = Signal.NO_TRADE  # strategy agent will decide
            allow = True
            reasons.append(f"BTC ranging (trend={trend:+.2f} atr_r={state.atr_ratio:.2f})")

        elif regime == "BTC_VOLATILE":
            signal = Signal.NO_TRADE
            allow = False
            veto = True
            veto_reason = f"BTC VOLATILE – atr_ratio={state.atr_ratio:.2f}, not safe"
            reasons.append(veto_reason)

        else:  # UNKNOWN
            signal = Signal.NO_TRADE
            veto = True
            veto_reason = "BTC regime UNKNOWN – no trades until classified"
            reasons.append(veto_reason)

        # Funding extremes → extra caution
        if state.funding_extreme and not veto:
            reasons.append(f"Funding extreme: {state.funding_rate*100:.4f}%")
            conf = max(0, conf - 0.15)

        return AgentVerdict(
            agent_name=self.NAME,
            signal=signal,
            confidence=conf,
            allow_trade=allow,
            veto=veto,
            veto_reason=veto_reason,
            reasons=reasons,
            data={
                "regime": regime,
                "btc_price": state.btc_price,
                "trend_strength": trend,
                "atr_ratio": state.atr_ratio,
                "atr_expanding": state.atr_expanding,
                "funding_rate": state.funding_rate,
                "funding_extreme": state.funding_extreme,
                "oi_change_pct": state.oi_change_pct,
                "vwap": state.vwap,
            },
        )
