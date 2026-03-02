"""
Base Agent – contracts every agent implements.
"""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


class Signal(Enum):
    """Directional bias produced by agents."""
    LONG = "LONG"
    SHORT = "SHORT"
    NO_TRADE = "NO_TRADE"
    EXIT = "EXIT"
    REDUCE = "REDUCE"


@dataclass
class AgentVerdict:
    """Standardised output every agent returns."""
    agent_name: str
    timestamp: str = ""
    signal: Signal = Signal.NO_TRADE
    confidence: float = 0.0          # 0-1
    data: Dict[str, Any] = field(default_factory=dict)
    reasons: List[str] = field(default_factory=list)
    allow_trade: bool = False
    veto: bool = False               # Hard block (overrides everything)
    veto_reason: str = ""

    def __post_init__(self):
        if not self.timestamp:
            self.timestamp = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["signal"] = self.signal.value
        return d


class BaseAgent(ABC):
    """Every agent inherits from this."""

    NAME: str = "base"

    def __init__(self):
        self._last_run: float = 0.0
        self._run_count: int = 0
        self._errors: int = 0

    # ------------------------------------------------------------------
    @abstractmethod
    def analyze(self, context: Dict[str, Any]) -> AgentVerdict:
        """
        Main entry point.
        *context* carries shared data that the Supervisor populates
        before calling each agent.
        """
        ...

    # ------------------------------------------------------------------
    def safe_analyze(self, context: Dict[str, Any]) -> AgentVerdict:
        """Wrapper that catches exceptions so one agent never kills the loop."""
        try:
            self._run_count += 1
            self._last_run = time.time()
            return self.analyze(context)
        except Exception as exc:  # noqa: BLE001
            self._errors += 1
            return AgentVerdict(
                agent_name=self.NAME,
                signal=Signal.NO_TRADE,
                confidence=0.0,
                veto=True,
                veto_reason=f"Agent crash: {exc}",
                reasons=[f"EXCEPTION: {exc}"],
            )

    # ------------------------------------------------------------------
    def health(self) -> dict:
        return {
            "agent": self.NAME,
            "runs": self._run_count,
            "errors": self._errors,
            "last_run": self._last_run,
        }
