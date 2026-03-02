"""
Strategy Selection Agent
=========================
Chooses exactly ONE strategy at runtime.

Allowed strategies:
  - trend_follow     (BTC breakout continuation)
  - short_bias       (BTC trend short)
  - mean_revert      (BTC range, low freq)
  - alt_momentum     (selective alt trades during ALT_SEASON)
  - NO TRADE

Optimises for survival, not activity.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List

from agents.base import BaseAgent, AgentVerdict, Signal
from config import settings
from utils.logger import get_logger

logger = get_logger("agent.strategy")


# Regime → strategy config mapping (deterministic)
STRATEGY_MAP = {
    "BTC_TREND_UP": {
        "strategy_name": "trend_follow",
        "signal": Signal.LONG,
        "sides": ["LONG"],
        "max_leverage": 5,
        "size_mult": 1.0,
        "alt_allowed": True,    # Router controls which alts via whitelist
        "btc_only": False,
    },
    "BTC_TREND_DOWN": {
        "strategy_name": "short_bias",
        "signal": Signal.SHORT,
        "sides": ["SHORT"],
        "max_leverage": 4,
        "size_mult": 0.8,
        "alt_allowed": True,   # Allow BTC-correlated alt shorts (router whitelists)
        "btc_only": False,     # Router controls which alts via whitelist
    },
    "BTC_RANGE": {
        "strategy_name": "mean_revert",
        "signal": Signal.NO_TRADE,  # Both sides allowed, decided by engine
        "sides": ["LONG", "SHORT"],
        "max_leverage": 3,
        "size_mult": 0.6,
        "alt_allowed": True,
        "btc_only": False,
    },
    "BTC_VOLATILE": {
        "strategy_name": "NO_TRADE",
        "signal": Signal.NO_TRADE,
        "sides": [],
        "max_leverage": 1,
        "size_mult": 0.0,
        "alt_allowed": False,
        "btc_only": True,
    },
}


class StrategyAgent(BaseAgent):
    NAME = "strategy"

    def __init__(self, auditor=None):
        super().__init__()
        self._auditor = auditor        # auditor provides learned adjustments
        self._last_strategy = ""
        self._strategy_changes = 0

    def analyze(self, context: Dict[str, Any]) -> AgentVerdict:
        btc_v = context.get("btc_verdict")
        cap_v = context.get("capital_verdict")

        if not btc_v or not cap_v:
            return AgentVerdict(
                agent_name=self.NAME,
                signal=Signal.NO_TRADE,
                confidence=0.0,
                reasons=["Missing BTC or Capital verdict"],
            )

        regime = btc_v.data.get("regime", "UNKNOWN")
        btc_conf = btc_v.confidence
        alt_allowed = cap_v.data.get("alt_allowed", False)
        cap_regime = cap_v.data.get("regime", "UNKNOWN")

        # Look up strategy config
        config = STRATEGY_MAP.get(regime, STRATEGY_MAP["BTC_VOLATILE"])
        strategy_name = config["strategy_name"]

        # If NO_TRADE strategy selected → immediate no-trade
        if strategy_name == "NO_TRADE" or config["size_mult"] <= 0:
            return AgentVerdict(
                agent_name=self.NAME,
                signal=Signal.NO_TRADE,
                confidence=0.0,
                reasons=[f"Regime {regime} → NO_TRADE strategy"],
            )

        # Apply learned adjustments from auditor
        size_mult = config["size_mult"]
        max_lev = min(config["max_leverage"], getattr(settings, 'LEVERAGE', 5))
        if self._auditor:
            adj = self._auditor.get_adjustments(strategy_name, regime)
            size_mult *= adj.get("size_factor", 1.0)
            if adj.get("confidence_penalty", 0) > 0:
                btc_conf = max(0, btc_conf - adj["confidence_penalty"])

        # Merge alt permission: trust the router + config together.
        # If EITHER config or capital-agent allows alts, let them through.
        # The router's is_symbol_allowed() does the final per-symbol gating.
        final_alt = alt_allowed or config["alt_allowed"]
        btc_only = config["btc_only"] and not final_alt

        # During BTC_TREND_DOWN shorts, force alts ON even in RISK_OFF/CAPITULATION
        shorts_only = cap_v.data.get("shorts_only", False)
        if shorts_only and config["alt_allowed"]:
            btc_only = False
            final_alt = True  # Router / signal engine will restrict to safe alts

        # Special: ALT_SEASON + BTC_RANGE → allow alt momentum trades
        if cap_regime == "ALT_SEASON" and regime == "BTC_RANGE":
            strategy_name = "alt_momentum"
            btc_only = False
            final_alt = True
            size_mult = min(size_mult, 0.5)  # Conservative on alts

        # Decide signal direction
        sig = config["signal"]
        if sig == Signal.NO_TRADE and len(config["sides"]) > 0:
            # mean_revert / alt_momentum: direction decided by engine later
            sig = Signal.LONG  # placeholder; engine decides actual direction

        # Track strategy changes
        if strategy_name != self._last_strategy:
            self._strategy_changes += 1
            logger.info(f"[Strategy] Switch: {self._last_strategy or 'none'} -> {strategy_name}")
            self._last_strategy = strategy_name

        # Confidence = BTC regime confidence * strategy relevance
        confidence = btc_conf * 0.85

        return AgentVerdict(
            agent_name=self.NAME,
            signal=sig,
            confidence=confidence,
            allow_trade=True,
            reasons=[
                f"Regime {regime} → {strategy_name}",
                f"Sides={config['sides']} lev={max_lev}x size={size_mult:.0%}",
                f"Alts={'ON' if final_alt else 'OFF'} btc_only={btc_only}",
            ],
            data={
                "strategy_name": strategy_name,
                "allowed_sides": config["sides"],
                "leverage": max_lev,
                "size_mult": size_mult,
                "btc_only": btc_only,
                "alt_allowed": final_alt,
                "symbol": "",   # Filled by supervisor / scanner
            },
        )
