#!/usr/bin/env python3
"""
Crypto Futures Trading Bot
Main Entry Point - With Dynamic Pair Discovery
"""
import sys
import time
import signal
import threading
import math
from datetime import datetime, date
from typing import Dict, Optional, List
from concurrent.futures import ThreadPoolExecutor, as_completed
import schedule

from config import settings, pairs
from config.settings import validate_config
from core import BinanceExchange, RegimeDetector
from core.order_manager import OrderManager
from risk import RiskManager
from strategies import BaseStrategy, MultiFactorStrategy, MomentumShortV5Strategy, V4PlusMomentumStrategy, VolatilityATRStrategy, GPTStrategy, SignalType
from strategies.orderflow_strategy import OrderFlowStrategy
from strategies.hybrid_orderflow_gpt import HybridOrderFlowGPT
from strategies.gpt_technical_hybrid import GPTTechnicalHybrid
from strategies.optimized_short_strategy import OptimizedShortStrategy
from indicators import TechnicalIndicators
from utils import get_logger, TelegramNotifier, TradeLogger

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
        self.order_manager: Optional[OrderManager] = None
        self.strategy: Optional[BaseStrategy] = None
        self.regime_detector: Optional[RegimeDetector] = None
        self.notifier: Optional[TelegramNotifier] = None
        self.trade_logger: Optional[TradeLogger] = None
        
        # Trading state
        self.last_analysis_time: Dict[str, datetime] = {}
        self.current_date = date.today()
        self.position_monitor_running = False
        self.analysis_lock = threading.Lock()  # Prevent race conditions
        
        # Setup signal handlers
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

    def _create_strategy(self) -> BaseStrategy:
        """Create strategy instance from configuration."""
        strategy_name = getattr(settings, 'ACTIVE_STRATEGY', 'v4_plus').strip().lower()

        if strategy_name in {"v4_plus", "v4+", "v4", "momentum_short_v4"}:
            return V4PlusMomentumStrategy(self.exchange)
        if strategy_name in {"multifactor_v3", "multifactor", "v3"}:
            return MultiFactorStrategy(self.exchange)
        if strategy_name in {"momentum_short_v5", "momentum_v5", "v5"}:
            return MomentumShortV5Strategy(self.exchange)
        if strategy_name in {"volatility_atr", "vol_atr", "atr"}:
            return VolatilityATRStrategy(self.exchange)
        if strategy_name in {"gpt", "ai_gpt", "gpt_strategy", "ai"}:
            return GPTStrategy(self.exchange)
        if strategy_name in {"orderflow", "order_flow", "of", "microstructure"}:
            return OrderFlowStrategy(self.exchange)
        if strategy_name in {"hybrid_of", "orderflow_gpt"}:
            return HybridOrderFlowGPT(self.exchange)
        if strategy_name in {"hybrid", "tech_gpt", "gpt_tech", "gpt_hybrid"}:
            return GPTTechnicalHybrid(self.exchange)
        if strategy_name in {"optimized_short", "short_bias", "optimized"}:
            return OptimizedShortStrategy(self.exchange)

        logger.warning(
            f"Unknown ACTIVE_STRATEGY='{strategy_name}', "
            "falling back to V4+ Momentum Short"
        )
        return V4PlusMomentumStrategy(self.exchange)
    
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
            # Use actual balance from Binance (not capped by STARTING_CAPITAL)
            capital = balance
            logger.info(f"Using capital: ${capital:.2f} (actual Binance balance, not capped)")
            
            self.risk_manager = RiskManager(capital)
            self.order_manager = OrderManager(self.exchange, self.risk_manager)
            self.strategy = self._create_strategy()
            
            # Initialize regime detector (BTC-based macro market classification)
            self.regime_detector = RegimeDetector(self.exchange)
            self.order_manager.set_regime_detector(self.regime_detector)
            
            if getattr(settings, 'REGIME_DETECTION_ENABLED', False):
                regime_state = self.regime_detector.get_regime(force_refresh=True)
                logger.info(f"Market Regime: {regime_state}")
            else:
                logger.info("Regime detection DISABLED — using legacy SHORTS_ONLY mode")
            
            self.notifier = TelegramNotifier()
            self.trade_logger = TradeLogger()
            
            # Log active strategy clearly
            logger.info("=" * 50)
            logger.info(
                f"ACTIVE STRATEGY: {self.strategy.get_name()} "
                f"v{getattr(self.strategy, 'STRATEGY_VERSION', 'n/a')}"
            )
            logger.info(f"Settings: Leverage={settings.LEVERAGE}x, SL={settings.DEFAULT_STOP_LOSS_PCT}%, TP={settings.DEFAULT_TAKE_PROFIT_PCT}%")
            logger.info(f"Min Signal Strength: {settings.MIN_SIGNAL_STRENGTH} (volatile: {settings.MIN_SIGNAL_STRENGTH_VOLATILE})")
            logger.info(f"Strategy Selector: ACTIVE_STRATEGY={getattr(settings, 'ACTIVE_STRATEGY', 'multifactor_v3')}")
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
            
            # Get dynamic pairs (top movers)
            active_pairs = pairs.get_active_pairs()
            logger.info(f"Scanning {len(active_pairs)} pairs: {', '.join(active_pairs[:6])}...")
            
            # Setup leverage for all pairs
            for symbol in active_pairs:
                pair_config = pairs.get_pair_config(symbol)
                leverage = pair_config.get('leverage', settings.LEVERAGE)
                success = self.exchange.set_leverage(symbol, leverage)
                if success:
                    logger.info(f"Set {symbol} leverage to {leverage}x")
                else:
                    logger.warning(f"Failed to set {symbol} leverage to {leverage}x (may not support this leverage)")

            # Start WebSocket streams for Order Flow strategies
            if hasattr(self.strategy, 'start_websocket_streams'):
                import asyncio
                import threading

                def start_websocket_loop():
                    """Start WebSocket streams in background thread with asyncio event loop"""
                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    try:
                        # Create the WebSocket streams task
                        loop.create_task(self.strategy.start_websocket_streams(active_pairs))
                        # Run the event loop forever to keep WebSockets alive
                        loop.run_forever()
                    except Exception as e:
                        logger.error(f"WebSocket stream error: {e}")
                    finally:
                        loop.close()

                ws_thread = threading.Thread(target=start_websocket_loop, daemon=True, name="WebSocket-OrderFlow")
                ws_thread.start()
                logger.info(f"✅ Started WebSocket streams for {len(active_pairs)} pairs (Order Book, Trades, Liquidations)")

            # Sync existing positions
            self.order_manager.sync_positions()
            
            # Send startup notification
            self.notifier.send_bot_started(capital, active_pairs)
            
            logger.info("Initialization complete!")
            return True
            
        except Exception as e:
            logger.error(f"Initialization failed: {e}")
            return False
    
    def analyze_pair_for_signal(self, symbol: str):
        """
        Analyze a trading pair and return signal WITHOUT executing.
        Used for batch-level aggregation (v2.3.0).
        Returns: (symbol, signal) tuple or None
        """
        try:
            # Get candle data for multiple timeframes
            df_primary = self.exchange.get_klines(
                symbol, settings.PRIMARY_TIMEFRAME, settings.CANDLE_LIMIT
            )
            df_higher = self.exchange.get_klines(
                symbol, settings.HIGHER_TIMEFRAME, settings.CANDLE_LIMIT
            )

            # Add indicators
            df_primary = TechnicalIndicators.add_all_indicators(df_primary)
            df_higher = TechnicalIndicators.add_all_indicators(df_higher)

            # Validate data quality - skip coins with invalid indicators
            latest = df_primary.iloc[-1]
            rsi = latest.get('rsi', 50)
            volume_ratio = latest.get('volume_ratio', 1.0)

            # Check for bad data: RSI exactly 100 or 0 means no price movement data
            # NaN volume_ratio means no volume history
            if rsi == 100.0 or rsi == 0.0 or (isinstance(volume_ratio, float) and math.isnan(volume_ratio)):
                logger.warning(f"Skipping {symbol}: insufficient data (rsi={rsi}, vol_ratio={volume_ratio})")
                return None

            # Get funding rate
            funding = self.exchange.get_funding_rate(symbol)

            # Generate signal
            signal = self.strategy.analyze(
                df_primary,
                symbol,
                funding_rate=funding['current_rate'],
                predicted_funding=funding['predicted_rate']
            )

            # v3.0.0: Skip shorts when funding rate is negative (crowded shorts filter)
            if (signal and signal.signal_type.name == 'SHORT'
                and settings.FUNDING_SKIP_SHORTS_ENABLED
                and funding['current_rate'] is not None
                and funding['current_rate'] < settings.FUNDING_SKIP_SHORTS_THRESHOLD):
                logger.info(f"v3.0.0 SKIP {symbol}: SHORT blocked — funding rate {funding['current_rate']*100:.4f}% < {settings.FUNDING_SKIP_SHORTS_THRESHOLD*100:.2f}% (crowded shorts)")
                return None

            if not signal:
                return None

            # Log signal
            self.trade_logger.log_signal(
                symbol,
                signal.signal_type.name,
                signal.strength,
                signal.reasons
            )

            # Check if signal is valid
            if not signal.is_valid:
                return None

            # Validate against higher timeframe
            if not self.strategy.validate_signal(signal, df_higher):
                return None

            # Check if we already have a position
            existing_position = self.risk_manager.get_position(symbol)
            if existing_position:
                logger.debug(f"Already have position in {symbol}, skipping")
                return None

            # Also check exchange positions (catch untracked)
            try:
                for pos in self.exchange.get_positions():
                    if pos['symbol'] == symbol:
                        logger.info(f"Position exists on exchange for {symbol}, skipping")
                        return None
            except Exception as ex:
                logger.debug(f"Could not check exchange positions for {symbol}: {ex}")

            # Return signal without executing
            return (symbol, signal)

        except Exception as e:
            logger.error(f"Error analyzing {symbol}: {e}")
            return None

    def analyze_pair(self, symbol: str) -> Optional[dict]:
        """Analyze a trading pair and execute if signal is valid (legacy mode)"""
        try:
            # Get candle data for multiple timeframes
            df_primary = self.exchange.get_klines(
                symbol, settings.PRIMARY_TIMEFRAME, settings.CANDLE_LIMIT
            )
            df_higher = self.exchange.get_klines(
                symbol, settings.HIGHER_TIMEFRAME, settings.CANDLE_LIMIT
            )

            # Add indicators
            df_primary = TechnicalIndicators.add_all_indicators(df_primary)
            df_higher = TechnicalIndicators.add_all_indicators(df_higher)

                        # Validate data quality - skip coins with invalid indicators
            latest = df_primary.iloc[-1]
            rsi = latest.get('rsi', 50)
            volume_ratio = latest.get('volume_ratio', 1.0)

            # Check for bad data: RSI exactly 100 or 0 means no price movement data
            # NaN volume_ratio means no volume history
            if rsi == 100.0 or rsi == 0.0 or (isinstance(volume_ratio, float) and math.isnan(volume_ratio)):
                logger.warning(f"Skipping {symbol}: insufficient data (rsi={rsi}, vol_ratio={volume_ratio})")
                return None

            # Get funding rate
            funding = self.exchange.get_funding_rate(symbol)

            # Generate signal
            signal = self.strategy.analyze(
                df_primary,
                symbol,
                funding_rate=funding['current_rate'],
                predicted_funding=funding['predicted_rate']
            )

            # v3.0.0: Skip shorts when funding rate is negative (crowded shorts filter)
            if (signal and signal.signal_type.name == 'SHORT'
                and settings.FUNDING_SKIP_SHORTS_ENABLED
                and funding['current_rate'] is not None
                and funding['current_rate'] < settings.FUNDING_SKIP_SHORTS_THRESHOLD):
                logger.info(f"v3.0.0 SKIP {symbol}: SHORT blocked — funding rate {funding['current_rate']*100:.4f}% < {settings.FUNDING_SKIP_SHORTS_THRESHOLD*100:.2f}% (crowded shorts)")
                return None

            if not signal:
                return None

            # Log signal
            self.trade_logger.log_signal(
                symbol,
                signal.signal_type.name,
                signal.strength,
                signal.reasons
            )

            # Check if signal is valid
            if not signal.is_valid:
                return None

            # Validate against higher timeframe
            if not self.strategy.validate_signal(signal, df_higher):
                return None

            # THREAD-SAFE: Use lock to prevent duplicate trades in parallel
            with self.analysis_lock:
                # Check if we already have a position
                existing_position = self.risk_manager.get_position(symbol)
                if existing_position:
                    # Check for signal reversal - close if strong opposite signal
                    if self.order_manager.check_signal_reversal(symbol, signal):
                        logger.info(f"Closed {symbol} due to signal reversal")
                        return None
                    logger.debug(f"Already have position in {symbol}, skipping")
                    return None

                # Also check exchange positions (catch untracked)
                # v3.1.0: sync_positions now adopts orphaned positions, so if we find
                # an untracked position here it means sync hasn't run yet — just skip
                try:
                    for pos in self.exchange.get_positions():
                        if pos['symbol'] == symbol:
                            logger.info(f"Position exists on exchange for {symbol} (will be adopted by sync), skipping new signal")
                            return None
                except Exception as ex:
                    logger.debug(f"Could not check exchange positions for {symbol}: {ex}")

                # Execute the trade (inside lock)
                result = self.order_manager.execute_signal(signal)

            if result:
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

            return result

        except Exception as e:
            logger.error(f"Error analyzing {symbol}: {e}")
            return None
    
    def position_monitor(self):
        """Dedicated thread for monitoring positions - runs every 5 seconds"""
        logger.info("Position monitor started")
        tpsl_check_counter = 0
        while self.running and self.position_monitor_running:
            try:
                # Sync positions (check if SL/TP hit)
                self.order_manager.sync_positions()
                
                # Update trailing stops
                self.order_manager.check_and_update_trailing_stops()
                
                # v4.0.0: Check partial take profit (TP1 = close 50%)
                self.order_manager.check_partial_take_profit()
                
                # Check breakeven stops
                self.order_manager.check_breakeven_stops()

                # Enforce max-hold timeout
                self.order_manager.check_max_hold_time()

                # Every 6th iteration (~30s): verify all positions have TP/SL orders
                tpsl_check_counter += 1
                if tpsl_check_counter >= 6:
                    tpsl_check_counter = 0
                    self.order_manager.verify_and_fix_tpsl()
                
                time.sleep(5)  # Check every 5 seconds
            except Exception as e:
                logger.error(f"Position monitor error: {e}")
                time.sleep(5)
    
    def _analyze_for_batch(self, symbol: str):
        """
        Thread-safe wrapper for batch signal collection.
        Returns (symbol, signal) tuple or None.
        """
        try:
            # Skip if recently analyzed
            last_time = self.last_analysis_time.get(symbol)
            if last_time:
                elapsed = (datetime.now() - last_time).total_seconds()
                if elapsed < 25:  # Slightly less than loop interval
                    return None

            self.last_analysis_time[symbol] = datetime.now()
            return self.analyze_pair_for_signal(symbol)
        except Exception as e:
            logger.error(f"Error in batch analysis of {symbol}: {e}")
            return None

    def analyze_pair_safe(self, symbol: str) -> Optional[dict]:
        """Thread-safe wrapper for analyze_pair (legacy immediate execution)"""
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
        """Main trading loop with PARALLEL coin scanning"""
        logger.info("Starting trading loop (PARALLEL MODE)...")
        
        # Start position monitor in separate thread
        self.position_monitor_running = True
        monitor_thread = threading.Thread(target=self.position_monitor, daemon=True)
        monitor_thread.start()
        logger.info("Position monitor thread started")
        
        scan_count = 0
        
        while self.running:
            try:
                # Check for new day
                if date.today() != self.current_date:
                    self.current_date = date.today()
                    self.risk_manager.reset_daily_stats()
                    logger.info("New trading day started")
                
                # Check if we can trade
                can_trade, reason = self.risk_manager.can_trade()
                if not can_trade:
                    logger.warning(f"Trading paused: {reason}")
                    time.sleep(10)
                    continue
                
                # Regime check — refresh every 4h, pause if regime says no trading
                if self.regime_detector and getattr(settings, 'REGIME_DETECTION_ENABLED', False):
                    old_regime = self.regime_detector.state.regime.value
                    regime_state = self.regime_detector.get_regime()
                    new_regime = regime_state.regime.value
                    
                    # Send Telegram alert on regime change
                    if old_regime != new_regime and old_regime != 'UNKNOWN':
                        self.notifier.send_regime_change(
                            old_regime, new_regime, regime_state.btc_price,
                            regime_state.allow_longs, regime_state.allow_shorts,
                            regime_state.position_size_multiplier
                        )
                    
                    if not regime_state.allow_shorts and not regime_state.allow_longs:
                        if scan_count % 60 == 1:  # Log once every ~15 min
                            logger.warning(
                                f"Trading PAUSED by regime: {regime_state.regime.value} "
                                f"(BTC=${regime_state.btc_price:.0f}) — "
                                f"no direction allowed"
                            )
                        time.sleep(15)
                        scan_count += 1
                        continue
                
                # Day-of-week filter (90-day backtest: Mon -2432%, Wed -1975%)
                if getattr(settings, 'TRADING_DAYS_ENABLED', False):
                    from datetime import timezone
                    utc_now = datetime.now(timezone.utc)
                    current_weekday = utc_now.weekday()  # 0=Mon, 6=Sun
                    bad_days = getattr(settings, 'BAD_TRADING_DAYS', [])
                    if current_weekday in bad_days:
                        day_names = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
                        if scan_count % 60 == 1:  # Log once every ~15 min
                            logger.info(f"Skipping {day_names[current_weekday]} (bad day filter)")
                        time.sleep(15)
                        scan_count += 1
                        continue
                
                # Trading hours filter (90-day backtest: 06:00, 20:00, 21:00 UTC negative PnL)
                if getattr(settings, 'TRADING_HOURS_ENABLED', False):
                    from datetime import timezone
                    utc_hour = datetime.now(timezone.utc).hour
                    bad_hours = getattr(settings, 'BAD_TRADING_HOURS', [])
                    if utc_hour in bad_hours:
                        if scan_count % 60 == 1:
                            logger.info(f"Skipping hour {utc_hour}:00 UTC (bad hour filter)")
                        time.sleep(15)
                        scan_count += 1
                        continue
                
                # Update balance
                try:
                    balance = self.exchange.get_total_balance()
                    self.risk_manager.update_capital(balance)
                except Exception as e:
                    logger.error(f"Error updating balance: {e}")
                
                # Get active pairs
                active_pairs = pairs.get_active_pairs()
                
                # Log which pairs we're scanning
                scan_count += 1
                if scan_count % 3 == 1:
                    logger.info(f"Parallel scanning {len(active_pairs)} pairs...")

                # PARALLEL ANALYSIS - analyze all coins simultaneously
                start_time = time.time()
                results = []

                # v2.3.0: BATCH-LEVEL SIGNAL AGGREGATION
                if getattr(settings, 'BATCH_AGGREGATION_ENABLED', True):
                    # PHASE 1: Collect all signals WITHOUT executing
                    signals = []

                    with ThreadPoolExecutor(max_workers=10) as executor:
                        # Submit all analysis tasks
                        future_to_symbol = {
                            executor.submit(self._analyze_for_batch, symbol): symbol
                            for symbol in active_pairs
                        }

                        # Collect signals as they complete
                        for future in as_completed(future_to_symbol):
                            symbol = future_to_symbol[future]
                            try:
                                result = future.result()
                                if result:
                                    signals.append(result)  # (symbol, signal) tuple
                            except Exception as e:
                                logger.error(f"Analysis failed for {symbol}: {e}")

                    # PHASE 2: Aggregate by direction
                    if signals:
                        longs = [(sym, sig) for sym, sig in signals if sig.signal_type == SignalType.LONG]
                        shorts = [(sym, sig) for sym, sig in signals if sig.signal_type == SignalType.SHORT]

                        # PHASE 3: Calculate average strength per direction
                        long_avg = sum(sig.strength for _, sig in longs) / len(longs) if longs else 0
                        short_avg = sum(sig.strength for _, sig in shorts) / len(shorts) if shorts else 0

                        min_diff = getattr(settings, 'MIN_DIRECTION_STRENGTH_DIFF', 0.03)
                        min_strength = getattr(settings, 'MIN_BATCH_AVG_STRENGTH', 0.60)

                        logger.info(f"📊 Batch Aggregation: {len(longs)} LONGs (avg {long_avg:.1%}) vs {len(shorts)} SHORTs (avg {short_avg:.1%})")

                        # PHASE 4: Execute ONLY winning direction
                        if long_avg > short_avg + min_diff and long_avg >= min_strength and longs:
                            logger.info(f"✅ Taking {len(longs)} LONGs (winning direction: {long_avg:.1%} vs {short_avg:.1%})")
                            for symbol, signal in longs:
                                with self.analysis_lock:
                                    result = self.order_manager.execute_signal(signal)
                                    if result:
                                        results.append((symbol, result))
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

                        elif short_avg > long_avg + min_diff and short_avg >= min_strength and shorts:
                            logger.info(f"✅ Taking {len(shorts)} SHORTs (winning direction: {short_avg:.1%} vs {long_avg:.1%})")
                            for symbol, signal in shorts:
                                with self.analysis_lock:
                                    result = self.order_manager.execute_signal(signal)
                                    if result:
                                        results.append((symbol, result))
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

                        else:
                            diff = abs(long_avg - short_avg)
                            if diff < min_diff:
                                logger.info(f"⏸️  Skipping cycle: no clear edge (diff {diff:.1%} < {min_diff:.1%})")
                            elif max(long_avg, short_avg) < min_strength:
                                logger.info(f"⏸️  Skipping cycle: weak signals (max {max(long_avg, short_avg):.1%} < {min_strength:.1%})")
                            else:
                                logger.info(f"⏸️  Skipping cycle: no valid signals")

                else:
                    # LEGACY MODE: Immediate execution (no batch aggregation)
                    with ThreadPoolExecutor(max_workers=10) as executor:
                        # Submit all analysis tasks
                        future_to_symbol = {
                            executor.submit(self.analyze_pair_safe, symbol): symbol
                            for symbol in active_pairs
                        }

                        # Collect results as they complete
                        for future in as_completed(future_to_symbol):
                            symbol = future_to_symbol[future]
                            try:
                                result = future.result()
                                if result:
                                    results.append((symbol, result))
                            except Exception as e:
                                logger.error(f"Analysis failed for {symbol}: {e}")

                elapsed = time.time() - start_time

                # Log results
                if results:
                    for symbol, result in results:
                        logger.info(f"Trade executed for {symbol}")

                if scan_count % 3 == 1:
                    logger.info(f"Scanned {len(active_pairs)} pairs in {elapsed:.1f}s")
                
                # Wait before next scan (shorter since parallel is fast)
                time.sleep(15)  # Scan every 15 seconds instead of 30
                
            except Exception as e:
                logger.error(f"Error in trading loop: {e}")
                self.notifier.send_error(f"Trading loop error: {str(e)}")
                time.sleep(10)
    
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
    ╔═══════════════════════════════════════════════════════════╗
    ║          CRYPTO FUTURES TRADING BOT                       ║
    ║          Binance Perpetual Futures                        ║
    ║          Dynamic Pair Discovery Enabled                   ║
    ╚═══════════════════════════════════════════════════════════╝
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
