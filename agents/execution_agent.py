"""
Trade Execution Agent
======================
Pure execution layer — NEVER decides whether to trade.
Requires a valid Supervisor approval_token before placing any order.

Responsibilities:
  • Validate approval_token is present
  • Build TradingSignal from supervisor decision + strategy verdict
  • Delegate to order_manager.execute_signal()
  • Record result for auditor
  • Handle notification dispatch
"""
from __future__ import annotations

import time
from typing import Any, Dict, Optional

from agents.base import BaseAgent, AgentVerdict, Signal
from strategies import TradingSignal, SignalType
from config import settings, pairs
from utils.logger import get_logger

logger = get_logger("agent.execution")


class ExecutionAgent(BaseAgent):
    NAME = "execution"

    def __init__(self, order_manager, exchange, risk_manager, notifier=None,
                 trade_logger=None, active_trade_mgr=None, futures_risk=None):
        super().__init__()
        self.order_manager = order_manager
        self.exchange = exchange
        self.risk_manager = risk_manager
        self.notifier = notifier
        self.trade_logger = trade_logger
        self.active_trade_mgr = active_trade_mgr
        self.futures_risk = futures_risk
        self._last_execution_time: Dict[str, float] = {}

    # ------------------------------------------------------------------
    # analyze() — not used for execution; here for interface compliance
    # ------------------------------------------------------------------
    def analyze(self, context: Dict[str, Any]) -> AgentVerdict:
        """Execution agent doesn't produce verdicts; it executes them."""
        return AgentVerdict(
            agent_name=self.NAME,
            signal=Signal.NO_TRADE,
            confidence=0.0,
            reasons=["Execution agent does not produce verdicts"],
        )

    # ------------------------------------------------------------------
    # execute() — the real entry point, called by Supervisor
    # ------------------------------------------------------------------
    def execute(self, decision) -> Optional[dict]:
        """
        Execute a supervisor-approved trade.

        Args:
            decision: SupervisorDecision with approval_token, symbol, side,
                      strategy, leverage, size_mult, confidence.

        Returns:
            Execution result dict or None if failed.
        """
        # ── Gate: must have valid approval token ──
        token = getattr(decision, 'approval_token', None)
        if not token or not str(token).startswith("SUP-"):
            logger.error(f"[Execution] REJECTED — invalid approval token: {token}")
            return None

        symbol = decision.symbol
        side = (decision.side or "").upper()
        if not symbol or side not in ("LONG", "SHORT"):
            logger.error(f"[Execution] REJECTED — bad symbol/side: {symbol}/{side}")
            return None

        # ── Cooldown per symbol (30s) ──
        now = time.time()
        last = self._last_execution_time.get(symbol, 0)
        if now - last < 30:
            logger.warning(f"[Execution] Cooldown: {symbol} traded {now - last:.0f}s ago")
            return None

        # ── Build TradingSignal for order_manager ──
        strategy_data = decision.verdicts.get("strategy", {})
        leverage = decision.leverage or getattr(settings, 'LEVERAGE', 3)
        size_mult = decision.size_mult or 1.0

        signal = self._build_signal(symbol, side, decision.confidence,
                                     strategy_data, leverage)
        if signal is None:
            return None

        # ── Execute via existing order_manager ──
        logger.info(f"[Execution] {token} > {side} {symbol} lev={leverage}x "
                     f"size_mult={size_mult:.0%} conf={decision.confidence:.2f}")

        result = self.order_manager.execute_signal(signal)

        if result:
            self._last_execution_time[symbol] = now
            self._post_execution(symbol, side, result, decision)
            return result
        else:
            logger.warning(f"[Execution] order_manager returned None for {symbol}")
            return None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _build_signal(self, symbol: str, side: str, confidence: float,
                      strategy_data: dict, leverage: int) -> Optional[TradingSignal]:
        """Build a TradingSignal compatible with order_manager."""
        try:
            # Get current price from WS or REST
            try:
                from core.websocket_handler import get_ws_data_store
                store = get_ws_data_store()
                price = store.get_all_prices().get(symbol, 0)
            except Exception:
                price = 0

            if price <= 0:
                try:
                    klines = self.exchange.get_klines(symbol, '1m', 2)
                    if klines is not None and len(klines) > 0:
                        price = float(klines['close'].iloc[-1])
                except Exception:
                    logger.error(f"[Execution] Cannot get price for {symbol}")
                    return None

            signal_type = SignalType.LONG if side == "LONG" else SignalType.SHORT

            # ATR for SL/TP — try to get from recent data
            atr = price * 0.015  # default 1.5%
            try:
                klines = self.exchange.get_klines(symbol, settings.PRIMARY_TIMEFRAME, 20)
                if klines is not None and len(klines) >= 14:
                    from indicators.technical import TechnicalIndicators
                    klines = TechnicalIndicators.add_all_indicators(klines)
                    if 'atr' in klines.columns:
                        atr = float(klines['atr'].iloc[-1])
            except Exception:
                pass

            # Compute SL/TP
            sl_mult = getattr(settings, 'STOP_LOSS_ATR_MULT', 2.0)
            tp_mult = getattr(settings, 'TAKE_PROFIT_ATR_MULT', 3.0)

            if signal_type == SignalType.LONG:
                stop_loss = price - (atr * sl_mult)
                take_profit = price + (atr * tp_mult)
            else:
                stop_loss = price + (atr * sl_mult)
                take_profit = price - (atr * tp_mult)

            return TradingSignal(
                symbol=symbol,
                signal_type=signal_type,
                strength=confidence,
                entry_price=price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                reasons=strategy_data.get("reasons", ["Agent system signal"]),
                indicators={"optimized_leverage": leverage},
            )
        except Exception as e:
            logger.error(f"[Execution] Signal build error: {e}")
            return None

    def _post_execution(self, symbol: str, side: str, result: dict,
                        decision) -> None:
        """Handle post-execution tasks: logging, notifications, ATM record."""
        try:
            # Record entry regime for ActiveTradeManager
            if self.active_trade_mgr:
                btc_data = decision.verdicts.get("btc_regime", {})
                regime = btc_data.get("regime", "UNKNOWN")
                try:
                    self.active_trade_mgr.record_entry(symbol, regime)
                except Exception:
                    pass

            # Register position in risk manager
            try:
                self.risk_manager.register_position(symbol, result)
            except Exception:
                pass

            # Register in futures risk engine
            if self.futures_risk:
                try:
                    self.futures_risk.register_trade(symbol, {
                        'side': result.get('side', side),
                        'entry_price': result.get('entry_price', 0),
                        'quantity': result.get('quantity', 0),
                        'leverage': result.get('leverage', 3),
                    })
                except Exception:
                    pass

            # Trade logger
            if self.trade_logger:
                try:
                    self.trade_logger.log_trade(
                        symbol=symbol,
                        action="OPEN",
                        side=result.get('side', side),
                        quantity=result.get('quantity', 0),
                        price=result.get('entry_price', 0),
                        reason=f"Agent: {decision.strategy or 'auto'}"
                    )
                except Exception:
                    pass

            # Notification
            if self.notifier:
                try:
                    self.notifier.send_trade_opened(
                        symbol=symbol,
                        side=result.get('side', side),
                        quantity=result.get('quantity', 0),
                        entry_price=result.get('entry_price', 0),
                        stop_loss=result.get('stop_loss', 0),
                        take_profit=result.get('take_profit', 0),
                        leverage=result.get('leverage', 3),
                    )
                except Exception:
                    pass

            logger.info(f"[Execution] OK {side} {symbol} @ ${result.get('entry_price', 0):.4f} "
                        f"qty={result.get('quantity', 0)} lev={result.get('leverage', 0)}x")

        except Exception as e:
            logger.error(f"[Execution] Post-execution error: {e}")
