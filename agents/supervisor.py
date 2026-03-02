"""
Supervisor Agent  (Brain / Orchestrator)
=========================================
Chief Portfolio Manager & Decision Authority.

Two-phase decision flow:
  Phase 1 — tick()           : BTC, CapFlow, Risk pre-checks → SCAN / NO_TRADE / EXIT
  Phase 2 — approve_trade()  : Validate a specific symbol signal → TRADE token / reject

Decision priority:
    BTC Regime  >  Capital Flow  >  Risk  >  Strategy  >  Execution

If BTC is unclear → NO TRADE.
"""
from __future__ import annotations

import json
import os
import time
import threading
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from utils.logger import get_logger
from agents.base import BaseAgent, AgentVerdict, Signal

logger = get_logger("supervisor")

STATE_FILE = os.path.join("data", "supervisor_state.json")


@dataclass
class SupervisorDecision:
    """Final decision the Supervisor emits each tick."""
    timestamp: str = ""
    action: str = "NO_TRADE"          # TRADE / NO_TRADE / EXIT / SCAN
    symbol: str = ""
    side: str = ""                    # LONG / SHORT
    strategy: str = ""
    leverage: int = 1
    size_mult: float = 0.0
    confidence: float = 0.0
    approval_token: str = ""          # Unique token required by ExecutionAgent
    verdicts: Dict[str, dict] = field(default_factory=dict)
    reasons: List[str] = field(default_factory=list)
    vetoed_by: str = ""

    def __post_init__(self):
        if not self.timestamp:
            self.timestamp = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict:
        return asdict(self)


class Supervisor:
    """
    Coordinates all sub-agents.

    Usage in trading_loop:
        decision = supervisor.tick(context)
        if decision.action == "SCAN":
            # scan symbols with master_engine
            for symbol in active_pairs:
                signal = master_engine.analyze(symbol, ...)
                if signal:
                    trade_decision = supervisor.approve_trade(
                        symbol, signal, decision)
                    if trade_decision.approval_token:
                        execution_agent.execute(trade_decision)
                        break   # max 1 position
        elif decision.action == "EXIT":
            risk_agent.execute_exits(...)
    """

    def __init__(
        self,
        btc_agent: BaseAgent,
        capital_agent: BaseAgent,
        strategy_agent: BaseAgent,
        risk_agent: BaseAgent,
        execution_agent=None,       # Set later or passed
        auditor_agent=None,         # Set later or passed
    ):
        self.btc_agent = btc_agent
        self.capital_agent = capital_agent
        self.strategy_agent = strategy_agent
        self.risk_agent = risk_agent
        self.execution_agent = execution_agent
        self.auditor_agent = auditor_agent

        self._lock = threading.Lock()
        self._tick_count = 0
        self._trade_count = 0
        self._last_decision: Optional[SupervisorDecision] = None
        self._approval_counter = 0
        logger.info("[Supervisor] Initialised – agents registered")

    # ------------------------------------------------------------------
    # Phase 1: Pre-scan checks  (called once per trading loop cycle)
    # ------------------------------------------------------------------

    def tick(self, context: Dict[str, Any]) -> SupervisorDecision:
        """
        Phase 1 — evaluate macro conditions.

        Returns action in {SCAN, NO_TRADE, EXIT}.
          SCAN     → safe to scan symbols for signals
          NO_TRADE → regime/capital/risk blocks trading
          EXIT     → open positions need closing

        *context* should contain: exchange, risk_manager, open_positions,
                                  balance, active_pairs, route_action
        """
        with self._lock:
            self._tick_count += 1

            # ── 1. BTC Regime Agent (LEADER) ──────────────────────────
            btc_verdict = self.btc_agent.safe_analyze(context)
            context["btc_verdict"] = btc_verdict

            if btc_verdict.veto:
                decision = self._veto_decision(btc_verdict, "btc_regime")
                self._notify_auditor(decision)
                return decision

            # ── 2. Capital Flow Agent ─────────────────────────────────
            cap_verdict = self.capital_agent.safe_analyze(context)
            context["capital_verdict"] = cap_verdict

            if cap_verdict.veto:
                decision = self._veto_decision(cap_verdict, "capital_flow")
                self._notify_auditor(decision)
                return decision

            # Capital flow can restrict to shorts-only without full veto
            cap_shorts_only = cap_verdict.data.get("shorts_only", False)
            if cap_shorts_only:
                context["capital_shorts_only"] = True
                logger.info(f"[Supervisor] Capital flow: {cap_verdict.data.get('regime', '?')} – shorts only")

            # ── 3. Risk Agent ─────────────────────────────────────────
            risk_verdict = self.risk_agent.safe_analyze(context)
            context["risk_verdict"] = risk_verdict

            if risk_verdict.signal == Signal.EXIT:
                decision = SupervisorDecision(
                    action="EXIT",
                    reasons=risk_verdict.reasons,
                    confidence=risk_verdict.confidence,
                    verdicts=self._collect_verdicts(
                        btc_verdict, cap_verdict, risk_verdict),
                )
                decision.verdicts["_exit_signals"] = risk_verdict.data.get(
                    "exit_signals", [])
                self._last_decision = decision
                self._save_state(decision)
                self._notify_auditor(decision)
                return decision

            if risk_verdict.veto:
                decision = self._veto_decision(risk_verdict, "risk")
                self._notify_auditor(decision)
                return decision

            # ── 4. Strategy Agent (macro strategy selection) ──────────
            strat_verdict = self.strategy_agent.safe_analyze(context)
            context["strategy_verdict"] = strat_verdict

            if strat_verdict.signal == Signal.NO_TRADE:
                decision = SupervisorDecision(
                    action="NO_TRADE",
                    reasons=strat_verdict.reasons + ["Strategy: NO_TRADE"],
                    verdicts=self._collect_verdicts(
                        btc_verdict, cap_verdict, risk_verdict, strat_verdict),
                )
                self._last_decision = decision
                self._save_state(decision)
                self._notify_auditor(decision)
                return decision

            # ── All pre-checks passed → SCAN ──────────────────────────
            strat_data = strat_verdict.data
            decision = SupervisorDecision(
                action="SCAN",
                strategy=strat_data.get("strategy_name", ""),
                leverage=strat_data.get("leverage", 1),
                size_mult=strat_data.get("size_mult", 1.0),
                side=strat_verdict.signal.value,
                reasons=[
                    f"BTC={btc_verdict.data.get('regime','?')} "
                    f"conf={btc_verdict.confidence:.2f}",
                    f"CapFlow={cap_verdict.data.get('regime','?')} "
                    f"alts={cap_verdict.data.get('alt_allowed', False)}",
                    f"Strategy={strat_data.get('strategy_name','?')} "
                    f"sides={strat_data.get('allowed_sides', [])}",
                    f"Risk={risk_verdict.data.get('risk_level', '?')}",
                ],
                verdicts=self._collect_verdicts(
                    btc_verdict, cap_verdict, risk_verdict, strat_verdict),
            )
            self._last_decision = decision
            self._save_state(decision)
            self._notify_auditor(decision)
            return decision

    # ------------------------------------------------------------------
    # Phase 2: Approve a specific symbol trade  (per-symbol)
    # ------------------------------------------------------------------

    def approve_trade(self, symbol: str, signal, scan_decision: SupervisorDecision
                      ) -> SupervisorDecision:
        """
        Phase 2 — validate a concrete symbol+signal from the master engine.

        Args:
            symbol: e.g. "BTCUSDT"
            signal: TradingSignal from master engine (strength, side, reasons)
            scan_decision: The SCAN decision from tick()

        Returns:
            SupervisorDecision with approval_token (if approved) or NO_TRADE.
        """
        with self._lock:
            strat_data = scan_decision.verdicts.get("strategy", {}).get("data", {})
            allowed_sides = strat_data.get("allowed_sides", ["LONG", "SHORT"])
            btc_only = strat_data.get("btc_only", False)

            # Capital flow may restrict to shorts-only (RISK_OFF / CAPITULATION)
            cap_data = scan_decision.verdicts.get("capital_flow", {}).get("data", {})
            if cap_data.get("shorts_only", False):
                allowed_sides = [s for s in allowed_sides if s == "SHORT"]
                if not allowed_sides:
                    return SupervisorDecision(
                        action="NO_TRADE",
                        symbol=symbol,
                        reasons=["Capital flow shorts-only but SHORT not in strategy sides"],
                    )

            # Side check
            side = getattr(signal, 'signal_type', None)
            side_str = side.name if side else ""
            if side_str not in allowed_sides:
                return SupervisorDecision(
                    action="NO_TRADE",
                    symbol=symbol,
                    side=side_str,
                    reasons=[f"Side {side_str} not in allowed {allowed_sides}"],
                )

            # BTC-only check
            if btc_only and "BTC" not in symbol:
                return SupervisorDecision(
                    action="NO_TRADE",
                    symbol=symbol,
                    reasons=[f"BTC-only mode, {symbol} blocked"],
                )

            # Signal strength
            strength = float(getattr(signal, 'strength', 0) or 0)
            min_conf = 0.45
            # Blend engine confidence with scan confidence
            blended = strength * 0.6 + scan_decision.confidence * 0.4 \
                if scan_decision.confidence > 0 else strength

            if blended < min_conf:
                return SupervisorDecision(
                    action="NO_TRADE",
                    symbol=symbol,
                    side=side_str,
                    confidence=blended,
                    reasons=[f"Blended confidence {blended:.2f} < {min_conf}"],
                )

            # ── APPROVED ──────────────────────────────────────────
            self._approval_counter += 1
            token = f"SUP-{self._approval_counter}-{int(time.time())}"
            self._trade_count += 1

            decision = SupervisorDecision(
                action="TRADE",
                symbol=symbol,
                side=side_str,
                strategy=scan_decision.strategy,
                leverage=scan_decision.leverage,
                size_mult=scan_decision.size_mult,
                confidence=blended,
                approval_token=token,
                verdicts=scan_decision.verdicts,
                reasons=[
                    f"APPROVED: {side_str} {symbol}",
                    f"Engine strength={strength:.2f}, blended={blended:.2f}",
                    f"Strategy={scan_decision.strategy} lev={scan_decision.leverage}x",
                    f"Token={token}",
                ],
            )
            self._last_decision = decision
            self._save_state(decision)
            self._notify_auditor(decision)

            logger.info(f"[Supervisor] APPROVED {token}: {side_str} {symbol} "
                        f"conf={blended:.2f}")
            return decision

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _veto_decision(self, verdict: AgentVerdict, source: str) -> SupervisorDecision:
        d = SupervisorDecision(
            action="NO_TRADE",
            vetoed_by=source,
            reasons=[f"VETO by {source}: {verdict.veto_reason}"] + verdict.reasons,
            verdicts={verdict.agent_name: verdict.to_dict()},
        )
        self._last_decision = d
        self._save_state(d)
        return d

    @staticmethod
    def _collect_verdicts(*verdicts: AgentVerdict) -> Dict[str, dict]:
        return {v.agent_name: v.to_dict() for v in verdicts if v}

    def _notify_auditor(self, decision: SupervisorDecision):
        """Record every decision in auditor for learning."""
        try:
            if self.auditor_agent and hasattr(self.auditor_agent, 'record_decision'):
                self.auditor_agent.record_decision(decision)
        except Exception as e:
            logger.debug(f"Auditor notify error: {e}")

    def _save_state(self, decision: SupervisorDecision):
        try:
            os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(decision.to_dict(), f, indent=2, default=str,
                          ensure_ascii=False)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Dashboard / status
    # ------------------------------------------------------------------

    def get_status(self) -> dict:
        d = self._last_decision
        return {
            "ticks": self._tick_count,
            "trades_approved": self._trade_count,
            "last_action": d.action if d else "NONE",
            "last_symbol": d.symbol if d else "",
            "last_confidence": d.confidence if d else 0,
            "agents": {
                "btc_regime": self.btc_agent.health(),
                "capital_flow": self.capital_agent.health(),
                "strategy": self.strategy_agent.health(),
                "risk": self.risk_agent.health(),
                "execution": self.execution_agent.health()
                    if self.execution_agent else {"ok": False},
                "auditor": self.auditor_agent.health()
                    if self.auditor_agent else {"ok": False},
            },
        }
