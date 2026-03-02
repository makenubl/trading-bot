#!/usr/bin/env python3
"""
Crypto Futures Trading Bot
Main Entry Point - With Dynamic Pair Discovery
"""
import sys
# Fix Windows cp1252 encoding — allow Unicode emoji/arrows in logs
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.stderr.reconfigure(encoding='utf-8', errors='replace')
import time
import signal
import threading
import math
from datetime import datetime, date, timezone
from typing import Dict, Optional, List
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as FuturesTimeoutError
import schedule

from config import settings, pairs
from config.settings import validate_config
from core import BinanceExchange, RegimeDetector
from core.order_manager import OrderManager
from core.websocket_handler import get_ws_manager, get_ws_data_store
from risk import RiskManager

# BTC-Led Strategy modules
try:
    from core.btc_regime_engine import BTCRegimeEngine, BTCRegime, BTCRegimeState
    BTC_REGIME_AVAILABLE = True
except ImportError:
    BTC_REGIME_AVAILABLE = False

try:
    from core.capital_flow import CapitalFlowTracker, CapitalFlowRegime
    CAPITAL_FLOW_AVAILABLE = True
except ImportError:
    CAPITAL_FLOW_AVAILABLE = False

try:
    from core.strategy_router import StrategyRouter, RouteAction
    STRATEGY_ROUTER_AVAILABLE = True
except ImportError:
    STRATEGY_ROUTER_AVAILABLE = False

try:
    from core.active_trade_manager import ActiveTradeManager
    ACTIVE_TRADE_MGR_AVAILABLE = True
except ImportError:
    ACTIVE_TRADE_MGR_AVAILABLE = False

# ── Multi-Agent System ────────────────────────────────────────────────
try:
    from agents.supervisor import Supervisor
    from agents.btc_regime_agent import BTCRegimeAgent
    from agents.capital_flow_agent import CapitalFlowAgent
    from agents.strategy_agent import StrategyAgent
    from agents.execution_agent import ExecutionAgent
    from agents.risk_agent import RiskAgent
    from agents.auditor_agent import AuditorAgent
    AGENT_SYSTEM_AVAILABLE = True
except ImportError as _agent_err:
    AGENT_SYSTEM_AVAILABLE = False
from strategies import MultiFactorStrategy, SignalType
from indicators import TechnicalIndicators
from utils import get_logger, TelegramNotifier, TradeLogger
from utils.activity_logger import (
    set_status, log_event, log_trade_skip,
    log_scan_result, log_trading_paused, log_active_filters
)
from utils.approved_trade_history import record_approved_signal, update_approved_outcome
from utils.approved_trade_learner import get_approved_trade_learner
from utils.hourly_report import start_hourly_reporter, get_hourly_reporter
from ai.continuous_learning_runtime import get_continuous_learning_runtime

# v2.0: Futures Risk Engine — unified liquidation/drawdown/API safety
try:
    from risk.futures_risk_engine import FuturesRiskEngine
    FUTURES_RISK_AVAILABLE = True
except ImportError:
    FUTURES_RISK_AVAILABLE = False

# v2.0: Strategy Orchestrator — runtime hot-swap without restart
try:
    from strategies.strategy_orchestrator import get_strategy_orchestrator
    ORCHESTRATOR_AVAILABLE = True
except ImportError:
    ORCHESTRATOR_AVAILABLE = False

# v5.0: Master Trading Engine — multi-layer AI-driven decision pipeline
try:
    from strategies.master_engine import MasterTradingEngine
    MASTER_ENGINE_AVAILABLE = True
except ImportError:
    MASTER_ENGINE_AVAILABLE = False

# Legacy AI Ensemble fallback
try:
    from ai.ai_strategy import AIEnsembleStrategy
    AI_AVAILABLE = True
except ImportError:
    AI_AVAILABLE = False

# Async signal storage for retrospective analysis
try:
    from data.signal_store import start_signal_store, stop_signal_store, cleanup_old_data
    SIGNAL_STORE_AVAILABLE = True
except ImportError:
    SIGNAL_STORE_AVAILABLE = False

logger = get_logger(__name__)


class TradingBot:
    """Main trading bot orchestrator"""
    
    def __init__(self):
        self.running = False
        self.exchange: Optional[BinanceExchange] = None
        self.risk_manager: Optional[RiskManager] = None
        self.futures_risk: Optional[object] = None  # FuturesRiskEngine v2.0
        self.strategy_orchestrator: Optional[object] = None  # StrategyOrchestrator
        self.order_manager: Optional[OrderManager] = None
        self.strategy: Optional[MultiFactorStrategy] = None
        self.ai_strategy: Optional[object] = None  # AIEnsembleStrategy
        self.master_engine: Optional[object] = None  # MasterTradingEngine v5.0
        self.regime_detector: Optional[RegimeDetector] = None
        self.notifier: Optional[TelegramNotifier] = None
        self.trade_logger: Optional[TradeLogger] = None
        self.approved_learner = get_approved_trade_learner()
        self.continuous_ai = get_continuous_learning_runtime()
        self._last_context_by_symbol: Dict[str, dict] = {}
        self.ws_manager = None  # WebSocket manager for real-time data
        
        # BTC-Led Strategy modules
        self.btc_regime_engine: Optional[object] = None   # BTCRegimeEngine
        self.capital_flow: Optional[object] = None         # CapitalFlowTracker
        self.strategy_router: Optional[object] = None      # StrategyRouter
        self.active_trade_mgr: Optional[object] = None     # ActiveTradeManager
        
        # ── Multi-Agent System ──
        self.supervisor: Optional[object] = None         # Supervisor
        self.execution_agent: Optional[object] = None    # ExecutionAgent
        self.auditor_agent: Optional[object] = None      # AuditorAgent
        
        # Trading state
        self.last_analysis_time: Dict[str, datetime] = {}
        self.current_date = datetime.now(timezone.utc).date()
        self.position_monitor_running = False
        self.analysis_lock = threading.Lock()  # Prevent race conditions
        self._current_route_action = None  # Latest RouteAction from strategy_router
        
        # Setup signal handlers
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
    
    def _signal_handler(self, signum, frame):
        """Handle shutdown signals"""
        logger.info("Shutdown signal received")
        self.stop()
    
    def initialize(self) -> bool:
        """Initialize all components"""
        logger.info("=" * 60)
        logger.info("INITIALIZING TRADING BOT")
        logger.info("=" * 60)
        
        # Validate configuration
        errors = validate_config()
        if errors:
            for error in errors:
                logger.error(f"Config Error: {error}")
            return False
        
        try:
            # Initialize exchange connection
            logger.info("Connecting to Binance Futures...")
            self.exchange = BinanceExchange()
            
            if not self.exchange.test_connection():
                logger.error("Failed to connect to Binance")
                return False
            
            # Get initial balance (total including margin in positions)
            balance = self.exchange.get_total_balance()
            available = self.exchange.get_usdt_balance()
            logger.info(f"Account Balance: ${balance:.2f} USDT (${available:.2f} available)")
            
            if balance < 1:
                logger.error("Insufficient balance (minimum $1 required)")
                return False
            
            # Initialize components
            capital = min(balance, settings.STARTING_CAPITAL)
            logger.info(f"Using capital: ${capital:.2f}")
            
            self.risk_manager = RiskManager(capital)
            self.order_manager = OrderManager(self.exchange, self.risk_manager)
            
            # v2.0: Initialize Futures Risk Engine (liquidation monitoring, API safety)
            if FUTURES_RISK_AVAILABLE:
                try:
                    self.futures_risk = FuturesRiskEngine(starting_capital=capital)
                    logger.info(f"FuturesRiskEngine v2.0 ACTIVE: liq monitoring, API safety, drawdown kill-switch")
                    log_event("system", "FuturesRiskEngine v2.0 initialized", level="success")
                except Exception as e:
                    logger.warning(f"FuturesRiskEngine init failed: {e}")
                    self.futures_risk = None
            
            # v2.0: Initialize Strategy Orchestrator (hot-swap without restart)
            if ORCHESTRATOR_AVAILABLE and getattr(settings, 'STRATEGY_ORCHESTRATOR_ENABLED', True):
                try:
                    self.strategy_orchestrator = get_strategy_orchestrator()
                    logger.info(f"StrategyOrchestrator ACTIVE: mode={self.strategy_orchestrator.active_mode.value}")
                    log_event("system", f"Strategy Orchestrator: {self.strategy_orchestrator.active_mode.value}", level="success")
                except Exception as e:
                    logger.warning(f"StrategyOrchestrator init failed: {e}")
                    self.strategy_orchestrator = None
            
            # v5.0: Master Trading Engine — multi-layer AI pipeline
            if MASTER_ENGINE_AVAILABLE:
                try:
                    self.master_engine = MasterTradingEngine()
                    self.master_engine.initialize(self.exchange)
                    self.strategy = self.master_engine.strategy  # For compatibility
                    engine_ver = getattr(self.master_engine, 'STRATEGY_VERSION', '?.?.?')
                    logger.info(f"Master Trading Engine v{engine_ver} ACTIVE")
                    log_event("system", f"Master Engine v{engine_ver}: Regime+Quality+MTF+Signal+AI(SmartML v8)+Risk pipeline", level="success")
                    
                    # v8.0: Wire trade outcome callback so SmartML can learn
                    def _on_trade_closed(symbol, won, pnl, pnl_pct, side, leverage=None, hour_utc=None):
                        if self.master_engine:
                            self.master_engine.record_trade_outcome(
                                symbol=symbol,
                                won=won,
                                pnl=pnl,
                                pnl_pct=pnl_pct,
                                side=side,
                                leverage=leverage,
                                hour_utc=hour_utc,
                            )
                        # Feed outcome to Auditor agent for learning
                        if self.auditor_agent:
                            try:
                                self.auditor_agent.record_outcome(
                                    token_or_symbol=symbol,
                                    won=bool(won),
                                    pnl=float(pnl),
                                    pnl_pct=float(pnl_pct or 0),
                                    side=str(side),
                                )
                            except Exception:
                                pass
                        try:
                            context = self._last_context_by_symbol.get(symbol, {})
                            close_hour = int(hour_utc if hour_utc is not None else datetime.now(timezone.utc).hour)
                            self.continuous_ai.record_trade_outcome(
                                symbol=symbol,
                                hour_utc=close_hour,
                                success=bool(won),
                                pnl=float(pnl),
                                context=context,
                                live_taken=True,
                                shadow_taken=True,
                            )
                        except Exception as e:
                            logger.debug(f"Continuous AI trade outcome update skipped: {e}")
                    self.order_manager.on_trade_closed = _on_trade_closed
                    
                except Exception as e:
                    logger.warning(f"Master Engine init failed, falling back to legacy: {e}")
                    import traceback
                    traceback.print_exc()
                    self.master_engine = None
                    from strategies.smart_momentum import SmartMomentumStrategy
                    self.strategy = SmartMomentumStrategy(self.exchange)
            else:
                from strategies.smart_momentum import SmartMomentumStrategy
                self.strategy = SmartMomentumStrategy(self.exchange)
            
            # Legacy AI Ensemble fallback (only if Master Engine not active)
            if self.master_engine is None and AI_AVAILABLE:
                try:
                    self.ai_strategy = AIEnsembleStrategy()
                    self.ai_strategy.strategy = self.strategy
                    self.ai_strategy.initialize(self.exchange)
                    logger.info("AI Ensemble Strategy ENABLED (legacy mode)")
                except Exception as e:
                    logger.warning(f"AI strategy init failed: {e}")
                    self.ai_strategy = None
            
            # Initialize regime detector (BTC-based macro market classification)
            self.regime_detector = RegimeDetector(self.exchange)
            self.order_manager.set_regime_detector(self.regime_detector)
            
            if getattr(settings, 'REGIME_DETECTION_ENABLED', False):
                regime_state = self.regime_detector.get_regime(force_refresh=True)
                logger.info(f"Market Regime: {regime_state}")
            else:
                logger.info("Regime detection DISABLED — using legacy SHORTS_ONLY mode")
            
            # ── BTC-Led Strategy modules ──────────────────────────────────
            if BTC_REGIME_AVAILABLE and getattr(settings, 'BTC_LED_STRATEGY_ENABLED', True):
                try:
                    self.btc_regime_engine = BTCRegimeEngine(self.exchange)
                    btc_state = self.btc_regime_engine.classify()
                    logger.info(f"BTCRegimeEngine ACTIVE: {btc_state.regime.value} conf={btc_state.confidence:.2f}")
                except Exception as e:
                    logger.warning(f"BTCRegimeEngine init failed: {e}")
                    self.btc_regime_engine = None
            
            if CAPITAL_FLOW_AVAILABLE and getattr(settings, 'BTC_LED_STRATEGY_ENABLED', True):
                try:
                    self.capital_flow = CapitalFlowTracker()
                    cap_state = self.capital_flow.update(force=True)
                    logger.info(f"CapitalFlow ACTIVE: {cap_state.regime.value} BTC.D={cap_state.btc_dominance:.1f}%")
                except Exception as e:
                    logger.warning(f"CapitalFlow init failed: {e}")
                    self.capital_flow = None
            
            if STRATEGY_ROUTER_AVAILABLE and getattr(settings, 'BTC_LED_STRATEGY_ENABLED', True):
                try:
                    self.strategy_router = StrategyRouter()
                    if self.btc_regime_engine and self.capital_flow:
                        initial_route = self.strategy_router.route(
                            self.btc_regime_engine.state, self.capital_flow.state
                        )
                        logger.info(
                            f"StrategyRouter ACTIVE: {initial_route.strategy_name} | "
                            f"sides={initial_route.allowed_sides} lev={initial_route.max_leverage}x "
                            f"alt={initial_route.alt_allowed}"
                        )
                except Exception as e:
                    logger.warning(f"StrategyRouter init failed: {e}")
                    self.strategy_router = None
            
            if ACTIVE_TRADE_MGR_AVAILABLE and getattr(settings, 'BTC_LED_STRATEGY_ENABLED', True):
                try:
                    self.active_trade_mgr = ActiveTradeManager()
                    logger.info("ActiveTradeManager ACTIVE")
                except Exception as e:
                    logger.warning(f"ActiveTradeManager init failed: {e}")
                    self.active_trade_mgr = None
            # ── End BTC-Led Strategy ──────────────────────────────────────
            
            # ── Multi-Agent System ────────────────────────────────────────
            if AGENT_SYSTEM_AVAILABLE and self.btc_regime_engine:
                try:
                    self.auditor_agent = AuditorAgent()
                    btc_agent = BTCRegimeAgent(self.btc_regime_engine)
                    cap_agent = CapitalFlowAgent(
                        capital_flow_tracker=self.capital_flow,
                    )
                    strat_agent = StrategyAgent(auditor=self.auditor_agent)
                    risk_agent = RiskAgent(
                        risk_manager=self.risk_manager,
                        futures_risk=self.futures_risk,
                        active_trade_mgr=self.active_trade_mgr,
                        exchange=self.exchange,
                    )
                    self.execution_agent = ExecutionAgent(
                        order_manager=self.order_manager,
                        exchange=self.exchange,
                        risk_manager=self.risk_manager,
                        notifier=self.notifier,
                        trade_logger=self.trade_logger,
                        active_trade_mgr=self.active_trade_mgr,
                        futures_risk=self.futures_risk,
                    )
                    self.supervisor = Supervisor(
                        btc_agent=btc_agent,
                        capital_agent=cap_agent,
                        strategy_agent=strat_agent,
                        risk_agent=risk_agent,
                        execution_agent=self.execution_agent,
                        auditor_agent=self.auditor_agent,
                    )
                    logger.info("=" * 50)
                    logger.info("MULTI-AGENT SYSTEM ACTIVE")
                    logger.info("  Supervisor -> BTC Regime -> CapFlow -> Risk -> Strategy")
                    logger.info("  Execution requires Supervisor approval token")
                    logger.info("  Auditor learning from every decision")
                    logger.info("=" * 50)
                    log_event("system", "Multi-Agent System initialized", level="success")
                except Exception as e:
                    logger.warning(f"Multi-Agent System init failed (using legacy): {e}")
                    import traceback; traceback.print_exc()
                    self.supervisor = None
            elif not AGENT_SYSTEM_AVAILABLE:
                logger.info("Agent system not available — using legacy trading loop")
            # ── End Multi-Agent System ────────────────────────────────────
            
            self.notifier = TelegramNotifier()
            self.trade_logger = TradeLogger()
            
            # Log active strategy clearly
            logger.info("=" * 50)
            if self.master_engine:
                logger.info(f"ACTIVE STRATEGY: Master Engine v{self.master_engine.STRATEGY_VERSION}")
                logger.info(f"Pipeline: Regime -> Quality -> MTF -> Signal -> AI -> Risk")
            else:
                logger.info(f"ACTIVE STRATEGY: {self.strategy.get_name()} v{self.strategy.STRATEGY_VERSION}")
            logger.info(f"Settings: Leverage={settings.LEVERAGE}x, SL={settings.DEFAULT_STOP_LOSS_PCT}%, TP={settings.DEFAULT_TAKE_PROFIT_PCT}%")
            logger.info(f"Min Signal Strength: {settings.MIN_SIGNAL_STRENGTH} (volatile: {settings.MIN_SIGNAL_STRENGTH_VOLATILE})")
            logger.info(f"Regime Detection: {'ENABLED' if getattr(settings, 'REGIME_DETECTION_ENABLED', False) else 'DISABLED'}")
            logger.info("=" * 50)
            
            # Start async signal store for datapoint logging
            if SIGNAL_STORE_AVAILABLE:
                start_signal_store()
                # Cleanup data older than 7 days on startup
                cleanup_result = cleanup_old_data(days=7)
                logger.info(f"Signal store: cleaned {cleanup_result['deleted_signals']} old signals")
            
            # Enable dynamic pair discovery - MUST be before get_active_pairs()
            pairs.set_exchange(self.exchange)
            logger.info("Dynamic pair discovery enabled!")

            # Refresh adaptive learner state from approved-trade history
            try:
                self.approved_learner.refresh_if_due(force=True)
            except Exception as e:
                logger.debug(f"Approved learner init skipped: {e}")
            
            # Get dynamic pairs (top movers)
            active_pairs = pairs.get_active_pairs()
            try:
                active_pairs = self.approved_learner.rank_symbols(active_pairs)
            except Exception as e:
                logger.debug(f"Approved learner pair rank skipped: {e}")
            logger.info(f"Scanning {len(active_pairs)} pairs: {', '.join(active_pairs[:6])}...")
            
            # Setup leverage and margin type for all pairs (rate-limited)
            import time as _time
            for i, symbol in enumerate(active_pairs):
                pair_config = pairs.get_pair_config(symbol)
                leverage = pair_config.get('leverage', settings.LEVERAGE)
                # v2.0: Use setup_symbol_for_trading which sets ISOLATED margin + validates brackets
                try:
                    result = self.exchange.setup_symbol_for_trading(symbol, leverage)
                    logger.info(f"Set {symbol}: {result['leverage']}x {result['margin_type']}")
                except Exception as e:
                    logger.warning(f"Setup {symbol} failed (skipping): {e}")
                # Rate limit: small sleep every 10 symbols to avoid IP ban
                if (i + 1) % 10 == 0 and i < len(active_pairs) - 1:
                    _time.sleep(1)
            
            logger.info("Pair setup complete. Syncing positions...")
            
            # Sync existing positions (non-blocking — don't fail init on API errors)
            # Use threading timeout to avoid hanging on IP ban
            import threading as _threading
            sync_result = [None]
            sync_error = [None]
            def _do_sync():
                try:
                    self.order_manager.sync_positions()
                    sync_result[0] = True
                except Exception as e:
                    sync_error[0] = e
            sync_thread = _threading.Thread(target=_do_sync, daemon=True)
            sync_thread.start()
            sync_thread.join(timeout=30)  # 30s max wait
            if sync_thread.is_alive():
                logger.warning("Position sync timed out (30s) — continuing without sync")
            elif sync_error[0]:
                logger.warning(f"Position sync failed (will retry later): {sync_error[0]}")
            else:
                logger.info("Position sync complete")
            
            # ─── Start WebSocket for real-time monitoring ─────────────────
            logger.info("Starting WebSocket streams...")
            ws_error = [None]
            def _do_ws_start():
                try:
                    self.ws_manager = get_ws_manager(self.exchange)
                    self.ws_manager.start(symbols=active_pairs)
                except Exception as e:
                    ws_error[0] = e
            ws_thread = _threading.Thread(target=_do_ws_start, daemon=True)
            ws_thread.start()
            ws_thread.join(timeout=45)  # 45s max for WS init
            if ws_thread.is_alive():
                logger.warning("WebSocket start timed out (45s) — bot will continue with REST polling")
                self.ws_manager = None
            elif ws_error[0]:
                logger.warning(f"WebSocket start failed (bot will continue with REST polling): {ws_error[0]}")
                self.ws_manager = None
            else:
                try:
                    ws_health = get_ws_data_store().get_health()
                    logger.info(f"WebSocket started: {ws_health['stream_count']} streams active")
                    log_event("system", f"WebSocket connected: {ws_health['stream_count']} streams", level="success")
                except Exception:
                    pass
            
            # Send startup notification
            self.notifier.send_bot_started(capital, active_pairs)
            
            # Start hourly report background thread
            start_hourly_reporter(
                exchange=self.exchange,
                risk_manager=self.risk_manager,
                regime_detector=self.regime_detector,
            )
            logger.info("Hourly reporter started")

            # Log CoinGecko market intel
            try:
                from fundamentals.coingecko import get_coingecko
                cg = get_coingecko()
                report = cg.quick_report()
                for line in report.split('\n'):
                    logger.info(f"[CoinGecko] {line}")
            except Exception as e:
                logger.warning(f"CoinGecko intel skipped: {e}")

            logger.info("Initialization complete!")
            set_status("ONLINE", "Bot initialized and ready", pairs_count=len(active_pairs))
            log_event("system", f"Bot started with ${capital:.2f} capital, scanning {len(active_pairs)} pairs", level="success")
            return True
            
        except Exception as e:
            logger.error(f"Initialization failed: {e}")
            return False
    
    def analyze_pair(self, symbol: str) -> Optional[dict]:
        """Analyze a trading pair and execute if signal is valid"""
        approval_id = None
        try:
            # Get candle data for multiple timeframes
            df_primary = self.exchange.get_klines(
                symbol, settings.PRIMARY_TIMEFRAME, settings.CANDLE_LIMIT
            )
            df_higher = self.exchange.get_klines(
                symbol, settings.HIGHER_TIMEFRAME, settings.CANDLE_LIMIT
            )

            # Safe candle-length guard for short-history symbols
            min_tf_candles = 50
            primary_len = len(df_primary) if df_primary is not None else 0
            higher_len = len(df_higher) if df_higher is not None else 0
            if primary_len < min_tf_candles or higher_len < min_tf_candles:
                reason = (
                    f"Insufficient candles ({settings.PRIMARY_TIMEFRAME}={primary_len}, "
                    f"{settings.HIGHER_TIMEFRAME}={higher_len}, min={min_tf_candles})"
                )
                logger.warning(f"Skipping {symbol}: {reason}")
                log_trade_skip(symbol, reason, category="data")
                return None
            
            # Also get 1h for MTF confirmation
            df_1h = None
            try:
                df_1h = self.exchange.get_klines(
                    symbol, settings.SECONDARY_TIMEFRAME, settings.CANDLE_LIMIT
                )
            except Exception:
                pass

            if df_1h is not None and len(df_1h) < min_tf_candles:
                logger.info(
                    f"{symbol}: {settings.SECONDARY_TIMEFRAME} candles={len(df_1h)} < {min_tf_candles}; "
                    "running without secondary timeframe"
                )
                df_1h = None
            
            # Add indicators
            df_primary = TechnicalIndicators.add_all_indicators(df_primary)
            df_higher = TechnicalIndicators.add_all_indicators(df_higher)
            if df_1h is not None and len(df_1h) >= min_tf_candles:
                df_1h = TechnicalIndicators.add_all_indicators(df_1h)

            # Validate data quality - skip coins with invalid indicators
            latest = df_primary.iloc[-1]
            rsi = latest.get('rsi', 50)
            volume_ratio = latest.get('volume_ratio', 1.0)

            current_hour = datetime.now(timezone.utc).hour
            current_regime = (
                self.regime_detector.state.regime.value.lower()
                if self.regime_detector and getattr(self.regime_detector, 'state', None)
                else 'unknown'
            )
            adx_val = float(latest.get('adx', 20) or 20)
            trend_strength = max(0.0, min(1.0, adx_val / 50.0))
            close_px = float(latest.get('close', 0.0) or 0.0)
            atr_val = float(latest.get('atr', 0.0) or 0.0)
            vol_score = max(0.0, min(1.0, (atr_val / close_px) * 25.0)) if close_px > 0 else 0.5
            context = self.continuous_ai.build_context(
                hour_utc=current_hour,
                market_regime=current_regime,
                trend_strength=trend_strength,
                volatility_score=vol_score,
            )
            self._last_context_by_symbol[symbol] = context
            
            if rsi == 100.0 or rsi == 0.0 or (isinstance(volume_ratio, float) and math.isnan(volume_ratio)):
                logger.warning(f"Skipping {symbol}: insufficient data (rsi={rsi}, vol_ratio={volume_ratio})")
                log_trade_skip(symbol, f"Insufficient data (RSI={rsi}, vol_ratio={volume_ratio})")
                return None
            
            # Get funding rate (prefer WebSocket, fallback to REST)
            funding = self.exchange.get_funding_rate_ws(symbol)
            
            # ===== v5.0: MASTER ENGINE PIPELINE =====
            if self.master_engine:
                # Get current balance for position sizing
                balance = self.risk_manager.current_capital
                
                # Run through all 7 layers
                result = self.master_engine.analyze(
                    symbol=symbol,
                    df_15m=df_primary,
                    df_1h=df_1h,
                    df_4h=df_higher,
                    funding_rate=funding.get('current_rate'),
                    predicted_funding=funding.get('predicted_rate'),
                    current_balance=balance,
                    open_positions=self.risk_manager.open_positions,
                    approved_bias=self._merge_engine_biases(symbol, context),
                )
                
                if result is None:
                    self.continuous_ai.record_decision({
                        "symbol": symbol,
                        "action": "SKIP",
                        "reason": "Master Engine rejected / no consensus",
                        "context": context,
                    })
                    log_trade_skip(symbol, "Master Engine: no trade (layers disagreed)", category="signal")
                    return None
                
                signal = result['signal']

                scan_meta = {}
                try:
                    status = self.master_engine.get_engine_status()
                    scan_meta = (status.get('coin_scans') or {}).get(symbol, {}) or {}
                except Exception:
                    scan_meta = {}

                approval_id = record_approved_signal(
                    symbol=symbol,
                    signal=signal,
                    source="master_engine",
                    meta={
                        "regime": scan_meta.get("regime"),
                        "ml_direction": scan_meta.get("ml_direction"),
                        "ml_confidence": scan_meta.get("ml_confidence"),
                        "agreement_score": scan_meta.get("agreement_score"),
                        "setup_grade": scan_meta.get("setup_grade"),
                        "rr_ratio": scan_meta.get("rr_ratio"),
                    },
                )
                
                # Log the approved signal
                self.trade_logger.log_signal(
                    symbol,
                    signal.signal_type.name,
                    signal.strength,
                    signal.reasons
                )

                self._inject_continuous_leverage(signal, symbol, context, volume_ratio)
                
            else:
                # ===== LEGACY PATH (fallback) =====
                # Generate signal
                if self.ai_strategy:
                    signal = self.ai_strategy.analyze(
                        df_primary, symbol,
                        funding_rate=funding['current_rate'],
                        predicted_funding=funding['predicted_rate']
                    )
                else:
                    signal = self.strategy.analyze(
                        df_primary, symbol,
                        funding_rate=funding['current_rate'],
                        predicted_funding=funding['predicted_rate']
                    )
                
                if not signal:
                    self.continuous_ai.record_decision({
                        "symbol": symbol,
                        "action": "SKIP",
                        "reason": "Legacy path generated no signal",
                        "context": context,
                    })
                    log_trade_skip(symbol, "No signal generated", category="signal")
                    return None
                
                self.trade_logger.log_signal(symbol, signal.signal_type.name, signal.strength, signal.reasons)
                self._inject_continuous_leverage(signal, symbol, context, volume_ratio)
                
                if not signal.is_valid:
                    self.continuous_ai.record_decision({
                        "symbol": symbol,
                        "action": "SKIP",
                        "reason": f"Signal invalid strength={signal.strength:.3f}",
                        "context": context,
                    })
                    log_trade_skip(symbol, f"Signal too weak ({signal.strength:.2f})", category="signal")
                    return None
                
                if not self.strategy.validate_signal(signal, df_higher):
                    self.continuous_ai.record_decision({
                        "symbol": symbol,
                        "action": "SKIP",
                        "reason": "Rejected by higher timeframe filter",
                        "context": context,
                    })
                    log_trade_skip(symbol, "Rejected by HTF filter", category="filter")
                    return None
            
            # v3.0.0: Skip shorts when funding rate is negative (crowded shorts filter)
            if (signal and signal.signal_type.name == 'SHORT' 
                and settings.FUNDING_SKIP_SHORTS_ENABLED
                and funding['current_rate'] is not None
                and funding['current_rate'] < settings.FUNDING_SKIP_SHORTS_THRESHOLD):
                logger.info(f"SKIP {symbol}: SHORT blocked -- crowded shorts (funding {funding['current_rate']*100:.4f}%)")
                reason = "SHORT blocked -- crowded shorts"
                self.continuous_ai.record_decision({
                    "symbol": symbol,
                    "action": "SKIP",
                    "reason": reason,
                    "context": context,
                })
                log_trade_skip(symbol, reason)
                if approval_id:
                    update_approved_outcome(approval_id, "not_taken", reason)
                return None
            
            # ── BTC-Led direction gate + size/leverage override ───────
            route_action = getattr(self, '_current_route_action', None)
            if signal and route_action:
                sig_side = signal.signal_type.name  # "LONG" or "SHORT"
                # Block if side not allowed by router
                if sig_side not in route_action.allowed_sides:
                    reason = f"BTC-Led: {sig_side} blocked (allowed={route_action.allowed_sides})"
                    logger.info(f"SKIP {symbol}: {reason}")
                    self.continuous_ai.record_decision({
                        "symbol": symbol, "action": "SKIP",
                        "reason": reason, "context": context,
                    })
                    log_trade_skip(symbol, reason, category="btc_led")
                    if approval_id:
                        update_approved_outcome(approval_id, "not_taken", reason)
                    return None

                # Apply size multiplier into signal indicators
                signal.indicators = signal.indicators or {}
                signal.indicators['btc_led_size_mult'] = route_action.size_mult
                signal.indicators['btc_led_max_leverage'] = route_action.max_leverage
                signal.indicators['btc_led_strategy'] = route_action.strategy_name

                # Cap leverage to router max
                current_lev = int(signal.indicators.get('optimized_leverage', settings.LEVERAGE))
                if current_lev > route_action.max_leverage:
                    signal.indicators['optimized_leverage'] = route_action.max_leverage
                    signal.reasons = signal.reasons or []
                    signal.reasons.append(
                        f"BTC-Led capped lev {current_lev}→{route_action.max_leverage}x"
                    )
            # ── End BTC-Led gate ──────────────────────────────────────
            
            # THREAD-SAFE: Use lock to prevent duplicate trades in parallel
            with self.analysis_lock:
                # Check if we already have a position
                existing_position = self.risk_manager.get_position(symbol)
                if existing_position:
                    # Check for signal reversal - close if strong opposite signal
                    if self.order_manager.check_signal_reversal(symbol, signal):
                        logger.info(f"Closed {symbol} due to signal reversal")
                        self.continuous_ai.record_decision({
                            "symbol": symbol,
                            "action": "SKIP",
                            "reason": "Signal reversal handling consumed opportunity",
                            "context": context,
                        })
                        if approval_id:
                            update_approved_outcome(approval_id, "not_taken", "Signal reversal handling closed/open-position management")
                        return None
                    logger.debug(f"Already have position in {symbol}, skipping")
                    reason = "Already have open position"
                    self.continuous_ai.record_decision({
                        "symbol": symbol,
                        "action": "SKIP",
                        "reason": reason,
                        "context": context,
                    })
                    log_trade_skip(symbol, reason)
                    if approval_id:
                        update_approved_outcome(approval_id, "not_taken", reason)
                    return None
                
                # Also check exchange positions (catch untracked) — use WS to avoid REST call
                try:
                    for pos in self.exchange.get_positions_ws():
                        if pos['symbol'] == symbol:
                            logger.info(f"Position exists on exchange for {symbol} (will be adopted by sync), skipping new signal")
                            reason = "Position already exists on exchange"
                            self.continuous_ai.record_decision({
                                "symbol": symbol,
                                "action": "SKIP",
                                "reason": reason,
                                "context": context,
                            })
                            log_trade_skip(symbol, reason)
                            if approval_id:
                                update_approved_outcome(approval_id, "not_taken", reason)
                            return None
                except:
                    pass
                
                # Execute the trade (inside lock)
                result = self.order_manager.execute_signal(signal)
            
            if result:
                self.continuous_ai.record_decision({
                    "symbol": symbol,
                    "action": "TAKE",
                    "reason": f"Executed {signal.signal_type.name} with leverage {result.get('leverage')}",
                    "context": context,
                    "signal_strength": float(signal.strength),
                    "side": signal.signal_type.name,
                })
                get_hourly_reporter().record_trade({
                    'symbol': symbol, 'side': result['side'],
                    'entry_price': result['entry_price'],
                    'pnl': 0, 'time': datetime.now().isoformat(),
                })
                log_event("trade", f"Trade opened: {signal.signal_type.name} {symbol} @ ${result['entry_price']}", level="success", symbol=symbol, side=result['side'])
                
                # Record entry regime for active trade management
                if self.active_trade_mgr and self.btc_regime_engine:
                    try:
                        self.active_trade_mgr.record_entry(
                            symbol, self.btc_regime_engine.state.regime.value
                        )
                    except Exception:
                        pass
                
                # Send notification
                self.notifier.send_trade_opened(
                    symbol=symbol,
                    side=result['side'],
                    quantity=result['quantity'],
                    entry_price=result['entry_price'],
                    stop_loss=result['stop_loss'],
                    take_profit=result['take_profit'],
                    leverage=result['leverage']
                )
                
                self.trade_logger.log_trade(
                    symbol=symbol,
                    action="OPEN",
                    side=result['side'],
                    quantity=result['quantity'],
                    price=result['entry_price'],
                    reason=", ".join(signal.reasons[:3])
                )
                if approval_id:
                    update_approved_outcome(
                        approval_id,
                        "taken",
                        "Order executed",
                        trade={
                            "side": result.get("side"),
                            "quantity": result.get("quantity"),
                            "entry_price": result.get("entry_price"),
                            "stop_loss": result.get("stop_loss"),
                            "take_profit": result.get("take_profit"),
                            "leverage": result.get("leverage"),
                        },
                    )
            elif approval_id:
                self.continuous_ai.record_decision({
                    "symbol": symbol,
                    "action": "SKIP",
                    "reason": "Order manager returned no execution result",
                    "context": context,
                    "signal_strength": float(signal.strength),
                    "side": signal.signal_type.name,
                })
                update_approved_outcome(
                    approval_id,
                    "not_taken",
                    "Order manager returned no execution result",
                )
            
            return result
            
        except Exception as e:
            logger.error(f"Error analyzing {symbol}: {e}")
            if approval_id:
                update_approved_outcome(approval_id, "error", str(e))
            return None
    
    def position_monitor(self):
        """Dedicated thread for monitoring positions - runs every 5 seconds.
        v2.0: Added liquidation proximity checks and API health tracking."""
        logger.info("Position monitor started")
        monitor_cycle = 0
        while self.running and self.position_monitor_running:
            try:
                monitor_cycle += 1
                
                # Sync positions (check if SL/TP hit)
                self.order_manager.sync_positions()
                
                # Update trailing stops
                self.order_manager.check_and_update_trailing_stops()
                
                # Check breakeven stops
                self.order_manager.check_breakeven_stops()
                
                # v2.0: Liquidation proximity monitoring
                if self.futures_risk and monitor_cycle % 2 == 0:
                    try:
                        store = get_ws_data_store()
                        prices = store.get_all_prices()
                        if prices:
                            alerts = self.futures_risk.update_position_prices(prices)
                            for alert in alerts:
                                level = alert.get('level', 'WARNING')
                                sym = alert.get('symbol', '?')
                                dist = alert.get('distance_pct', 0)
                                if level == 'EMERGENCY':
                                    logger.error(f"[LIQUIDATION EMERGENCY] {sym}: {dist:.1f}% from liquidation! Closing NOW!")
                                    log_event("risk", f"LIQUIDATION EMERGENCY: {sym} {dist:.1f}% from liq", level="error")
                                    try:
                                        self.order_manager.close_position(sym, reason="liquidation_emergency")
                                    except Exception as close_err:
                                        logger.error(f"Emergency close failed for {sym}: {close_err}")
                                else:
                                    logger.warning(f"[LIQUIDATION WARNING] {sym}: {dist:.1f}% from liquidation")
                    except Exception as e:
                        logger.debug(f"Liquidation check error: {e}")
                
                # v2.0: Update balance in futures risk engine
                if self.futures_risk and monitor_cycle % 6 == 0:
                    try:
                        balance = self.exchange.get_total_balance()
                        self.futures_risk.update_balance(balance)
                        self.exchange.record_api_success() if hasattr(self.exchange, 'record_api_success') else None
                    except Exception as e:
                        if self.futures_risk:
                            self.futures_risk.record_api_failure(str(e))
                        logger.error(f"Balance update failed: {e}")
                
                # Verify SL/TP orders exist every 30 seconds (safety net)
                if monitor_cycle % 6 == 0:
                    self.order_manager.verify_and_fix_tpsl()
                
                # ── BTC-Led Active Trade Management (every 15 s) ──────
                if (self.active_trade_mgr and self.btc_regime_engine
                        and self.strategy_router and monitor_cycle % 3 == 0):
                    try:
                        route_action = getattr(self, '_current_route_action', None)
                        if route_action and self.risk_manager.open_positions:
                            btc_state = self.btc_regime_engine.state
                            store = get_ws_data_store()
                            ws_prices = store.get_all_prices() if store else {}
                            mgmt_actions = self.active_trade_mgr.evaluate(
                                self.risk_manager.open_positions,
                                btc_state, route_action, ws_prices,
                            )
                            for ma in mgmt_actions:
                                self._execute_trade_management(ma)
                    except Exception as e:
                        logger.debug(f"Active trade mgmt error: {e}")
                # ── End BTC-Led ATM ───────────────────────────────────
                
                # Periodic health log every 60 seconds
                if monitor_cycle % 12 == 0:
                    n_pos = len(self.risk_manager.open_positions)
                    symbols = list(self.risk_manager.open_positions.keys())
                    risk_level = self.futures_risk.get_risk_level().value if self.futures_risk else "n/a"
                    logger.debug(f"Position monitor alive: {n_pos} positions risk={risk_level}: {symbols}")
                
                time.sleep(5)  # Check every 5 seconds
            except Exception as e:
                logger.error(f"Position monitor error: {e}")
                import traceback
                logger.error(traceback.format_exc())
                time.sleep(5)
    
    def analyze_pair_safe(self, symbol: str) -> Optional[dict]:
        """Thread-safe wrapper for analyze_pair"""
        try:
            # Skip if recently analyzed
            last_time = self.last_analysis_time.get(symbol)
            if last_time:
                elapsed = (datetime.now() - last_time).total_seconds()
                if elapsed < 25:  # Slightly less than loop interval
                    return None
            
            self.last_analysis_time[symbol] = datetime.now()
            return self.analyze_pair(symbol)
        except Exception as e:
            logger.error(f"Error in parallel analysis of {symbol}: {e}")
            return None
    
    def trading_loop(self):
        """Main trading loop — Agent-driven or legacy fallback."""
        if self.supervisor:
            logger.info("Starting AGENT-DRIVEN trading loop...")
        else:
            logger.info("Starting LEGACY trading loop...")
        
        # Start position monitor in separate thread
        self.position_monitor_running = True
        monitor_thread = threading.Thread(target=self.position_monitor, daemon=True)
        monitor_thread.start()
        logger.info("Position monitor thread started")
        
        scan_count = 0
        
        while self.running:
            try:
                # Check for new day
                if datetime.now(timezone.utc).date() != self.current_date:
                    self.current_date = datetime.now(timezone.utc).date()
                    self.risk_manager.reset_daily_stats()
                    logger.info("New UTC trading day started")
                
                # ── BTC-Led: keep state files fresh for dashboard ──────
                if self.btc_regime_engine and self.strategy_router:
                    try:
                        _btc = self.btc_regime_engine.classify()
                        _cap = self.capital_flow.update() if self.capital_flow else None
                        if _cap is None:
                            from core.capital_flow import CapitalFlowState
                            _cap = CapitalFlowState()
                        _ra = self.strategy_router.route(
                            _btc, _cap,
                            open_positions=self.risk_manager.open_positions,
                        )
                        self._current_route_action = _ra
                    except Exception as e:
                        logger.debug(f"BTC-Led pre-check: {e}")
                
                # ──────────────────────────────────────────────────────
                # AGENT-DRIVEN TRADING (preferred path)
                # ──────────────────────────────────────────────────────
                if self.supervisor:
                    scan_count += 1
                    self._agent_trading_cycle(scan_count)
                    time.sleep(15)
                    continue
                
                # ──────────────────────────────────────────────────────
                # LEGACY FALLBACK (if agent system not available)
                # ──────────────────────────────────────────────────────
                self._legacy_trading_cycle(scan_count)
                scan_count += 1
                time.sleep(15)
                
            except Exception as e:
                logger.error(f"Error in trading loop: {e}")
                self.notifier.send_error(f"Trading loop error: {str(e)}")
                time.sleep(10)

    # =====================================================================
    # ENGINE STATUS HEARTBEAT (keeps dashboard fresh during non-scan cycles)
    # =====================================================================

    def _write_engine_heartbeat(self, decision):
        """Write a lightweight engine_status.json heartbeat so dashboard
        doesn't show stale scan data during NO_TRADE/EXIT periods."""
        try:
            import json as _json
            import os as _os
            path = _os.path.join(_os.path.dirname(__file__), "data", "engine_status.json")
            # Read existing status if available, otherwise start fresh
            existing = {}
            if _os.path.exists(path):
                try:
                    with open(path, 'r') as f:
                        existing = _json.load(f)
                except Exception:
                    pass
            # Update heartbeat fields while preserving last scan data
            existing["heartbeat"] = datetime.now(timezone.utc).isoformat()
            existing["agent_action"] = decision.action
            existing["agent_reasons"] = decision.reasons[:3] if decision.reasons else []
            existing["vetoed_by"] = getattr(decision, "vetoed_by", None)
            _os.makedirs(_os.path.dirname(path), exist_ok=True)
            with open(path, 'w') as f:
                _json.dump(existing, f, default=str)
        except Exception:
            pass

    # =====================================================================
    # AGENT-DRIVEN TRADING CYCLE
    # =====================================================================

    def _agent_trading_cycle(self, scan_count: int):
        """
        One cycle of the agent-driven trading loop.
        
        Flow:
          1. Supervisor.tick() → SCAN / NO_TRADE / EXIT
          2. If SCAN: scan symbols with master_engine
          3. If signal found: supervisor.approve_trade() → token
          4. If approved: execution_agent.execute()
          5. Auditor records everything
        """
        # Build context for agents
        try:
            store = get_ws_data_store()
            ws_balance = store.margin_balance if store else 0
            balance = ws_balance if ws_balance > 0 else self.exchange.get_total_balance()
            self.risk_manager.update_capital(balance)
        except Exception:
            balance = self.risk_manager.current_capital

        context = {
            "exchange": self.exchange,
            "risk_manager": self.risk_manager,
            "open_positions": dict(self.risk_manager.open_positions),
            "balance": balance,
            "active_pairs": pairs.get_active_pairs(),
            "route_action": self._current_route_action,
            "scan_count": scan_count,
        }

        # Phase 1: Supervisor pre-scan checks
        decision = self.supervisor.tick(context)

        # ── EXIT: risk agent says close positions ──
        if decision.action == "EXIT":
            logger.warning(f"[Agent] EXIT signal: {decision.reasons}")
            try:
                risk_agent = self.supervisor.risk_agent
                exit_signals = decision.verdicts.get("_exit_signals", [])
                if exit_signals:
                    closed = risk_agent.execute_exits(exit_signals, self.order_manager)
                    logger.info(f"[Agent] Closed {closed} positions")
            except Exception as e:
                logger.error(f"[Agent] Exit execution error: {e}")
            self._write_engine_heartbeat(decision)
            set_status("ONLINE", f"Positions closed: {decision.reasons[0] if decision.reasons else 'risk'}")
            return

        # ── NO_TRADE: regime/capital/risk blocks ──
        if decision.action == "NO_TRADE":
            if scan_count % 6 == 1:
                reasons_str = " | ".join(decision.reasons[:2])
                logger.info(f"[Agent] NO_TRADE: {reasons_str}")
            
            # Still monitor positions even when not trading
            if self.active_trade_mgr and self.btc_regime_engine and self._current_route_action:
                if self.risk_manager.open_positions:
                    self._run_active_trade_management(
                        self.btc_regime_engine.state, self._current_route_action)

            self._write_engine_heartbeat(decision)
            set_status("ONLINE", f"Agent: {decision.vetoed_by or 'waiting'} — {decision.reasons[0] if decision.reasons else ''}")
            log_trading_paused(f"Agent: {decision.reasons[0] if decision.reasons else 'NO_TRADE'}")
            return

        # ── SCAN: all pre-checks passed, scan for signals ──
        if decision.action != "SCAN":
            logger.warning(f"[Agent] Unexpected action: {decision.action}")
            return

        active_pairs = context["active_pairs"]
        # Ensure BTCUSDT in scan list
        if self.btc_regime_engine and "BTCUSDT" not in active_pairs:
            active_pairs.insert(0, "BTCUSDT")

        # Apply BTC-only filter from strategy agent (respects router whitelist)
        strat_data = decision.verdicts.get("strategy", {}).get("data", {})
        btc_only = strat_data.get("btc_only", False)
        cap_data = decision.verdicts.get("capital_flow", {}).get("data", {})
        shorts_only = cap_data.get("shorts_only", False)

        if btc_only:
            active_pairs = [s for s in active_pairs if "BTC" in s]
        elif shorts_only:
            # Shorts-only mode: scan ALL movers from CoinGecko/Binance/CryptoRank
            # Bypass the long-based blacklist so all 100 movers reach the signal engine.
            # The 7-layer signal engine (quality, MTF, signal, AI, risk) filters bad setups.
            try:
                all_shorts_pairs = pairs.get_active_pairs(shorts_mode=True)
                if all_shorts_pairs:
                    active_pairs = all_shorts_pairs
            except Exception as e:
                logger.warning(f"[Agent] Failed to fetch shorts pairs: {e}")
            # Ensure BTCUSDT is in the list
            if "BTCUSDT" not in active_pairs:
                active_pairs.insert(0, "BTCUSDT")
            if scan_count % 6 == 1:
                logger.info(
                    f"[Agent] Shorts-only expanded scan: {len(active_pairs)} pairs "
                    f"(all CoinGecko/Binance movers)"
                )

        # Inject router-whitelisted alts that may be missing from dynamic scanner
        # (the normal blacklist blocks many liquid alts like ETH, SOL, BNB)
        if self.strategy_router and self.strategy_router.last_action:
            route = self.strategy_router.last_action
            if route.alt_allowed and route.whitelisted_alts:
                scan_set = set(s.upper() for s in active_pairs)
                for alt in route.whitelisted_alts:
                    if alt.upper() not in scan_set:
                        active_pairs.append(alt)

        # Filter by strategy router permissions
        if self.strategy_router:
            filtered = []
            for sym in active_pairs:
                ok, _ = self.strategy_router.is_symbol_allowed(sym)
                if ok:
                    filtered.append(sym)
            active_pairs = filtered

        if scan_count % 3 == 1:
            logger.info(
                f"[Agent] SCAN: {decision.strategy} | "
                f"side={decision.side} "
                f"lev={decision.leverage}x size={decision.size_mult:.0%} | "
                f"{len(active_pairs)} pairs"
            )

        set_status("SCANNING", f"Agent scanning {len(active_pairs)} pairs",
                   pairs_scanned=len(active_pairs))

        # Update WebSocket subscriptions
        if self.ws_manager and self.ws_manager.is_running:
            try:
                self.ws_manager.update_symbols(active_pairs)
            except Exception:
                pass

        # Phase 2: Scan symbols using master_engine
        start_time = time.time()
        executed = False
        scan_timeout = getattr(settings, 'SCAN_TIMEOUT_SECONDS', 25)

        with ThreadPoolExecutor(max_workers=10) as executor:
            future_to_symbol = {
                executor.submit(self.analyze_pair_safe, symbol): symbol
                for symbol in active_pairs
            }
            try:
                for future in as_completed(future_to_symbol, timeout=scan_timeout):
                    symbol = future_to_symbol[future]
                    try:
                        result = future.result()
                        if result:
                            executed = True
                            logger.info(f"[Agent] Trade executed for {symbol}")
                    except Exception as e:
                        logger.error(f"Analysis failed for {symbol}: {e}")
            except FuturesTimeoutError:
                for f in future_to_symbol:
                    if not f.done():
                        f.cancel()

        elapsed = time.time() - start_time
        log_scan_result(len(active_pairs), 0, 1 if executed else 0)
        get_hourly_reporter().record_scan(len(active_pairs))

        if self.master_engine and hasattr(self.master_engine, '_save_scan_status'):
            try:
                self.master_engine._save_scan_status()
            except Exception:
                pass

        # Build agent-aware filters for dashboard
        filters = [
            f"Agent: {decision.strategy}",
            f"Side: {decision.side}",
            f"Leverage: {decision.leverage}x | Size: {decision.size_mult:.0%}",
            f"BTC-only: {btc_only}",
            f"Max positions: {getattr(settings, 'MAX_OPEN_POSITIONS', 1)}",
        ]
        log_active_filters(filters)

        if not executed:
            set_status("ONLINE",
                       f"Agent waiting (scanned {len(active_pairs)} in {elapsed:.1f}s)",
                       scan_count=scan_count)

    # =====================================================================
    # LEGACY TRADING CYCLE  (fallback when agent system is unavailable)
    # =====================================================================

    def _legacy_trading_cycle(self, scan_count: int):
        """Legacy trading cycle — direct risk+engine flow without agents."""
        try:
            # Check if we can trade
            can_trade, reason = self.risk_manager.can_trade()
            if can_trade and self.futures_risk:
                can_trade_v2, reason_v2 = self.futures_risk.can_trade()
                if not can_trade_v2:
                    can_trade = False
                    reason = f"[FuturesRisk] {reason_v2}"
            if can_trade and self.strategy_orchestrator:
                if not self.strategy_orchestrator.is_trading_enabled():
                    can_trade = False
                    reason = "Trading disabled by strategy orchestrator"

            if not can_trade:
                if scan_count % 6 == 0:
                    logger.warning(f"Trading paused: {reason}")
                log_trading_paused(reason)
                time.sleep(10)
                return

            # Update balance
            try:
                store = get_ws_data_store()
                ws_balance = store.margin_balance
                balance = ws_balance if ws_balance > 0 else self.exchange.get_total_balance()
                self.risk_manager.update_capital(balance)
            except Exception:
                pass

            # Get and scan pairs
            active_pairs = pairs.get_active_pairs()
            if self.btc_regime_engine and "BTCUSDT" not in active_pairs:
                active_pairs.insert(0, "BTCUSDT")

            # BTC-Led routing
            route_action = self._current_route_action
            if route_action and self.btc_regime_engine:
                try:
                    btc_state = self.btc_regime_engine.state
                    if not route_action.allowed_sides and route_action.size_mult <= 0:
                        if scan_count % 20 == 1:
                            logger.info(f"[BTC-LED] No trading: {route_action.reason}")
                        log_trading_paused(f"BTC-Led: {route_action.reason}")
                        if self.active_trade_mgr and self.risk_manager.open_positions:
                            self._run_active_trade_management(btc_state, route_action)
                        return
                    if self.strategy_router:
                        active_pairs = [s for s in active_pairs
                                       if self.strategy_router.is_symbol_allowed(s)[0]]
                except Exception:
                    pass

            set_status("SCANNING", f"Scanning {len(active_pairs)} pairs",
                      pairs_scanned=len(active_pairs))
            if self.ws_manager and self.ws_manager.is_running:
                try:
                    self.ws_manager.update_symbols(active_pairs)
                except Exception:
                    pass

            # Parallel scan
            start_time = time.time()
            results = []
            scan_timeout = getattr(settings, 'SCAN_TIMEOUT_SECONDS', 25)
            with ThreadPoolExecutor(max_workers=10) as executor:
                future_to_symbol = {
                    executor.submit(self.analyze_pair_safe, symbol): symbol
                    for symbol in active_pairs
                }
                try:
                    for future in as_completed(future_to_symbol, timeout=scan_timeout):
                        symbol = future_to_symbol[future]
                        try:
                            result = future.result()
                            if result:
                                results.append((symbol, result))
                        except Exception as e:
                            logger.error(f"Analysis failed for {symbol}: {e}")
                except FuturesTimeoutError:
                    for f in future_to_symbol:
                        if not f.done():
                            f.cancel()

            elapsed = time.time() - start_time
            if results:
                for symbol, result in results:
                    logger.info(f"Trade executed for {symbol}")
            log_scan_result(len(active_pairs), 0, len(results))
            get_hourly_reporter().record_scan(len(active_pairs))

            if not results:
                set_status("ONLINE", f"Waiting (scanned {len(active_pairs)} in {elapsed:.1f}s)",
                          scan_count=scan_count)
        except Exception as e:
            logger.error(f"Legacy cycle error: {e}")

    # =========================================================================
    # BTC-LED: Active trade management helpers
    # =========================================================================

    def _run_active_trade_management(self, btc_state, route_action):
        """Run active trade management loop (called when scanning is paused)."""
        try:
            if not self.active_trade_mgr or not self.risk_manager.open_positions:
                return
            store = get_ws_data_store()
            ws_prices = store.get_all_prices() if store else {}
            actions = self.active_trade_mgr.evaluate(
                self.risk_manager.open_positions,
                btc_state, route_action, ws_prices,
            )
            for ma in actions:
                self._execute_trade_management(ma)
        except Exception as e:
            logger.debug(f"Active trade mgmt (paused) error: {e}")

    def _execute_trade_management(self, ma):
        """Execute a single TradeManagementAction from ActiveTradeManager."""
        try:
            symbol = ma.symbol
            if ma.action == "exit":
                logger.warning(f"[ATM-EXIT] {symbol}: {ma.reason}")
                self.order_manager.close_position(symbol, reason=f"ATM: {ma.reason}")
                if self.active_trade_mgr:
                    self.active_trade_mgr.record_exit(symbol)
                log_event("trade", f"ATM closed {symbol}: {ma.reason}", level="warning", symbol=symbol)

            elif ma.action == "partial_close":
                logger.warning(f"[ATM-PARTIAL] {symbol}: close {ma.close_pct:.0%} | {ma.reason}")
                pos = self.risk_manager.get_position(symbol)
                if pos:
                    close_qty = float(pos.get('quantity', 0)) * ma.close_pct
                    if close_qty > 0:
                        side = "SELL" if (pos.get('side', '').upper() == 'LONG') else "BUY"
                        self.exchange.place_market_order(
                            symbol, side, close_qty, reduce_only=True
                        )
                        log_event("trade", f"ATM partial close {symbol} {ma.close_pct:.0%}", level="warning")

            elif ma.action == "tighten_sl" and ma.new_sl:
                logger.info(f"[ATM-TIGHTEN] {symbol}: new SL={ma.new_sl:.4f} | {ma.reason}")
                try:
                    self.order_manager.update_stop_loss(symbol, ma.new_sl)
                except Exception as e:
                    logger.debug(f"ATM tighten SL failed for {symbol}: {e}")

            elif ma.action == "hold":
                pass  # No action
        except Exception as e:
            logger.error(f"ATM execute error for {ma.symbol}: {e}")

    def _merge_engine_biases(self, symbol: str, context: dict) -> dict:
        """Blend approved-history bias with continuous runtime bias for engine input."""
        base_bias = self.approved_learner.get_engine_bias(symbol) or {}
        runtime_bias = self.continuous_ai.get_trade_bias(symbol, context) or {}

        out = {
            "agreement_boost": float(base_bias.get("agreement_boost", 0.0) or 0.0) + float(runtime_bias.get("agreement_boost", 0.0) or 0.0),
            "signal_strength_multiplier": float(base_bias.get("signal_strength_multiplier", 1.0) or 1.0) * float(runtime_bias.get("signal_strength_multiplier", 1.0) or 1.0),
            "min_threshold_delta": float(base_bias.get("min_threshold_delta", 0.0) or 0.0) + float(runtime_bias.get("min_threshold_delta", 0.0) or 0.0),
            "notes": (base_bias.get("notes") or [])[:2] + (runtime_bias.get("reasons") or [])[:3],
        }
        out["agreement_boost"] = max(-0.10, min(0.10, out["agreement_boost"]))
        out["signal_strength_multiplier"] = max(0.88, min(1.12, out["signal_strength_multiplier"]))
        out["min_threshold_delta"] = max(-0.06, min(0.06, out["min_threshold_delta"]))
        return out

    def _inject_continuous_leverage(self, signal, symbol: str, context: dict, volume_ratio: float) -> None:
        """Inject bounded leverage recommendation from continuous runtime into signal indicators."""
        try:
            pair_cfg = pairs.get_pair_config(symbol)
            base_leverage = int(pair_cfg.get('leverage', settings.LEVERAGE))
            confidence = max(0.0, min(1.0, float(getattr(signal, 'strength', 0.5) or 0.5)))
            liquidity_score = max(0.0, min(1.0, float(volume_ratio) / 2.0 if volume_ratio is not None else 0.5))
            drawdown_pct = float(getattr(self.risk_manager.daily_stats, 'max_drawdown', 0.0) or 0.0) / 100.0

            lev = self.continuous_ai.suggest_leverage(
                symbol=symbol,
                base_leverage=base_leverage,
                signal_confidence=confidence,
                context=context,
                liquidity_score=liquidity_score,
                drawdown_pct=drawdown_pct,
            )
            signal.indicators = signal.indicators or {}
            signal.indicators['optimized_leverage'] = int(lev.get('leverage', base_leverage))
            signal.reasons = signal.reasons or []
            signal.reasons.append(
                f"ContinuousAI L3 leverage {signal.indicators['optimized_leverage']}x (base {base_leverage}x)"
            )
        except Exception as e:
            logger.debug(f"Continuous AI leverage injection skipped for {symbol}: {e}")
    
    def run_scheduler(self):
        """Run scheduled tasks"""
        # Daily report at 23:55
        schedule.every().day.at("23:55").do(self._send_daily_report)
        
        while self.running:
            schedule.run_pending()
            time.sleep(30)  # Check every 30 seconds for fast scalping
    
    def _send_daily_report(self):
        """Send daily performance report"""
        try:
            report = self.risk_manager.get_daily_report()
            self.notifier.send_daily_report(report)
            logger.info(f"Daily report sent: PnL ${report['pnl']:.2f} ({report['pnl_pct']:.2f}%)")
        except Exception as e:
            logger.error(f"Error sending daily report: {e}")
    
    def start(self):
        """Start the trading bot"""
        if not self.initialize():
            logger.error("Failed to initialize bot")
            sys.exit(1)
        
        self.running = True
        
        # Start scheduler in background thread
        scheduler_thread = threading.Thread(target=self.run_scheduler, daemon=True)
        scheduler_thread.start()
        
        # Start main trading loop
        logger.info("=" * 60)
        logger.info("BOT IS NOW RUNNING")
        logger.info("=" * 60)
        
        self.trading_loop()
    
    def stop(self):
        """Stop the trading bot"""
        logger.info("Stopping trading bot...")
        self.running = False
        self.position_monitor_running = False
        set_status("OFFLINE", "Bot stopped")
        log_event("system", "Bot stopped", level="warning")
        
        # Save auditor state
        if self.auditor_agent:
            try:
                self.auditor_agent.force_save()
                logger.info("Auditor state saved")
            except Exception:
                pass
        
        # Stop WebSocket streams
        if self.ws_manager:
            try:
                self.ws_manager.stop()
                logger.info("WebSocket streams stopped")
            except Exception as e:
                logger.warning(f"Error stopping WebSocket: {e}")
        
        # Stop async signal store
        if SIGNAL_STORE_AVAILABLE:
            stop_signal_store()
        
        if self.notifier:
            self.notifier.send_bot_stopped("Manual stop")
        
        # Log final stats
        if self.risk_manager:
            report = self.risk_manager.get_daily_report()
            logger.info(f"Final Balance: ${report['current_balance']:.2f}")
            logger.info(f"Daily PnL: ${report['pnl']:.2f} ({report['pnl_pct']:.2f}%)")
        
        logger.info("Bot stopped")


def main():
    """Main entry point"""
    print("""
    ===================================================
    |        CRYPTO FUTURES TRADING BOT                |
    |        Binance Perpetual Futures                 |
    |        Dynamic Pair Discovery Enabled            |
    ===================================================
    """)
    
    bot = TradingBot()
    
    try:
        bot.start()
    except KeyboardInterrupt:
        bot.stop()
    except Exception as e:
        logger.error(f"Fatal error: {e}")
        bot.stop()
        sys.exit(1)


if __name__ == "__main__":
    main()