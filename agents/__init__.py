"""
Multi-Agent Trading System
===========================
BTC-Led Professional Decision Architecture

Supervisor (Orchestrator)
│
├── BTC Regime Agent (Leader)
├── Capital Flow & Dominance Agent
├── Strategy Selection Agent
├── Trade Execution Agent
├── Risk & Trade Manager Agent
└── Post-Trade Auditor (Observer / Learner)

Only the Supervisor can approve trades.
"""
from agents.base import BaseAgent, AgentVerdict
from agents.supervisor import Supervisor
from agents.btc_regime_agent import BTCRegimeAgent
from agents.capital_flow_agent import CapitalFlowAgent
from agents.strategy_agent import StrategyAgent
from agents.execution_agent import ExecutionAgent
from agents.risk_agent import RiskAgent
from agents.auditor_agent import AuditorAgent

__all__ = [
    "BaseAgent", "AgentVerdict", "Supervisor",
    "BTCRegimeAgent", "CapitalFlowAgent", "StrategyAgent",
    "ExecutionAgent", "RiskAgent", "AuditorAgent",
]
