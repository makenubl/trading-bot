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
from datetime import datetime, date
from typing import Dict, Optional, List
from concurrent.futures import ThreadPoolExecutor, as_completed
import schedule

from config import settings, pairs
from config.settings import validate_config
from core import BinanceExchange, RegimeDetector
from core.order_manager import OrderManager
from risk import RiskManager
from strategies import MultiFactorStrategy, SignalType
from indicators import TechnicalIndicators
from utils import get_logger, TelegramNotifier, TradeLogger
from utils.activity_logger import (
    set_status, log_event, log_trade_skip,
    log_scan_result, log_trading_paused, log_active_filters
)
from utils.hourly_report import start_hourly_reporter, get_hourly_reporter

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
        self.order_manager: Optional[OrderManager] = None
        self.strategy: Optional[MultiFactorStrategy] = None
        self.ai_strategy: Optional[object] = None  # AIEnsembleStrategy
        self.master_engine: Optional[object] = None  # MasterTradingEngine v5.0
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
            
            # v5.0: Master Trading Engine — multi-layer AI pipeline
            if MASTER_ENGINE_AVAILABLE:
                try:
                    self.master_engine = MasterTradingEngine()
                    self.master_engine.initialize(self.exchange)
                    self.strategy = self.master_engine.strategy  # For compatibility
                    logger.info("Master Trading Engine v5.0 ACTIVE")
                    log_event("system", "Master Engine v5.0: Regime+Quality+MTF+Signal+AI+Risk pipeline", level="success")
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
            
            # Get dynamic pairs (top movers)
            active_pairs = pairs.get_active_pairs()
            logger.info(f"Scanning {len(active_pairs)} pairs: {', '.join(active_pairs[:6])}...")
            
            # Setup leverage for all pairs
            for symbol in active_pairs:
                pair_config = pairs.get_pair_config(symbol)
                leverage = pair_config.get('leverage', settings.LEVERAGE)
                self.exchange.set_leverage(symbol, leverage)
                logger.info(f"Set {symbol} leverage to {leverage}x")
            
            # Sync existing positions
            self.order_manager.sync_positions()
            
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
        try:
            # Get candle data for multiple timeframes
            df_primary = self.exchange.get_klines(
                symbol, settings.PRIMARY_TIMEFRAME, settings.CANDLE_LIMIT
            )
            df_higher = self.exchange.get_klines(
                symbol, settings.HIGHER_TIMEFRAME, settings.CANDLE_LIMIT
            )
            
            # Also get 1h for MTF confirmation
            df_1h = None
            try:
                df_1h = self.exchange.get_klines(
                    symbol, settings.SECONDARY_TIMEFRAME, settings.CANDLE_LIMIT
                )
            except Exception:
                pass
            
            # Add indicators
            df_primary = TechnicalIndicators.add_all_indicators(df_primary)
            df_higher = TechnicalIndicators.add_all_indicators(df_higher)
            if df_1h is not None and len(df_1h) >= 50:
                df_1h = TechnicalIndicators.add_all_indicators(df_1h)

            # Validate data quality - skip coins with invalid indicators
            latest = df_primary.iloc[-1]
            rsi = latest.get('rsi', 50)
            volume_ratio = latest.get('volume_ratio', 1.0)
            
            if rsi == 100.0 or rsi == 0.0 or (isinstance(volume_ratio, float) and math.isnan(volume_ratio)):
                logger.warning(f"Skipping {symbol}: insufficient data (rsi={rsi}, vol_ratio={volume_ratio})")
                log_trade_skip(symbol, f"Insufficient data (RSI={rsi}, vol_ratio={volume_ratio})")
                return None
            
            # Get funding rate
            funding = self.exchange.get_funding_rate(symbol)
            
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
                )
                
                if result is None:
                    log_trade_skip(symbol, "Master Engine: no trade (layers disagreed)", category="signal")
                    return None
                
                signal = result['signal']
                
                # Log the approved signal
                self.trade_logger.log_signal(
                    symbol,
                    signal.signal_type.name,
                    signal.strength,
                    signal.reasons
                )
                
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
                    log_trade_skip(symbol, "No signal generated", category="signal")
                    return None
                
                self.trade_logger.log_signal(symbol, signal.signal_type.name, signal.strength, signal.reasons)
                
                if not signal.is_valid:
                    log_trade_skip(symbol, f"Signal too weak ({signal.strength:.2f})", category="signal")
                    return None
                
                if not self.strategy.validate_signal(signal, df_higher):
                    log_trade_skip(symbol, "Rejected by HTF filter", category="filter")
                    return None
            
            # v3.0.0: Skip shorts when funding rate is negative (crowded shorts filter)
            if (signal and signal.signal_type.name == 'SHORT' 
                and settings.FUNDING_SKIP_SHORTS_ENABLED
                and funding['current_rate'] is not None
                and funding['current_rate'] < settings.FUNDING_SKIP_SHORTS_THRESHOLD):
                logger.info(f"SKIP {symbol}: SHORT blocked -- crowded shorts (funding {funding['current_rate']*100:.4f}%)")
                log_trade_skip(symbol, f"SHORT blocked -- crowded shorts")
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
                    log_trade_skip(symbol, "Already have open position")
                    return None
                
                # Also check exchange positions (catch untracked)
                # v3.1.0: sync_positions now adopts orphaned positions, so if we find
                # an untracked position here it means sync hasn't run yet — just skip
                try:
                    for pos in self.exchange.get_positions():
                        if pos['symbol'] == symbol:
                            logger.info(f"Position exists on exchange for {symbol} (will be adopted by sync), skipping new signal")
                            log_trade_skip(symbol, "Position already exists on exchange")
                            return None
                except:
                    pass
                
                # Execute the trade (inside lock)
                result = self.order_manager.execute_signal(signal)
            
            if result:
                get_hourly_reporter().record_trade({
                    'symbol': symbol, 'side': result['side'],
                    'entry_price': result['entry_price'],
                    'pnl': 0, 'time': datetime.now().isoformat(),
                })
                log_event("trade", f"Trade opened: {signal.signal_type.name} {symbol} @ ${result['entry_price']}", level="success", symbol=symbol, side=result['side'])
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
                
                # Verify SL/TP orders exist every 30 seconds (safety net)
                if monitor_cycle % 6 == 0:
                    self.order_manager.verify_and_fix_tpsl()
                
                # Periodic health log every 60 seconds
                if monitor_cycle % 12 == 0:
                    n_pos = len(self.risk_manager.open_positions)
                    symbols = list(self.risk_manager.open_positions.keys())
                    logger.debug(f"Position monitor alive: {n_pos} positions tracked: {symbols}")
                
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
                    # Show position PnL instead of spam when max positions reached
                    if "Max open positions" in reason and scan_count % 6 == 0:
                        try:
                            positions = self.exchange.get_positions()
                            total_pnl = sum(p['unrealized_pnl'] for p in positions)
                            pos_details = " | ".join([
                                f"{p['symbol']} {p['side'][0]} ${p['unrealized_pnl']:+.4f}"
                                for p in positions
                            ])
                            balance = self.exchange.get_total_balance()
                            logger.info(f"[POSITIONS] Balance: ${balance:.4f} | PnL: ${total_pnl:+.4f} | {pos_details}")
                        except:
                            logger.warning(f"Trading paused: {reason}")
                    elif "Max open positions" not in reason:
                        logger.warning(f"Trading paused: {reason}")
                    log_trading_paused(reason)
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
                        log_trading_paused(f"Regime: {regime_state.regime.value} (BTC=${regime_state.btc_price:.0f}) — no direction allowed")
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
                        log_trading_paused(f"Bad trading day ({day_names[current_weekday]}): historically unprofitable")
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
                        log_trading_paused(f"Bad trading hour ({utc_hour:02d}:00 UTC): historically low win rate")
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
                set_status("SCANNING", f"Scanning {len(active_pairs)} pairs", pairs_scanned=len(active_pairs))
                if scan_count % 3 == 1:
                    logger.info(f"Parallel scanning {len(active_pairs)} pairs...")
                
                # PARALLEL ANALYSIS - analyze all coins simultaneously
                start_time = time.time()
                results = []
                
                # Use ThreadPoolExecutor for parallel execution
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
                
                # Log scan results
                log_scan_result(len(active_pairs), 0, len(results))
                get_hourly_reporter().record_scan(len(active_pairs))
                
                # Build active filters list for dashboard
                filters = []
                if getattr(settings, 'TRADING_HOURS_ENABLED', False):
                    filters.append(f"Hour filter active (bad hours: {getattr(settings, 'BAD_TRADING_HOURS', [])})")
                if getattr(settings, 'TRADING_DAYS_ENABLED', False):
                    filters.append(f"Day filter active (bad days: {getattr(settings, 'BAD_TRADING_DAYS', [])})")
                if getattr(settings, 'REGIME_DETECTION_ENABLED', False):
                    filters.append(f"Regime filter ({self.regime_detector.state.regime.value if self.regime_detector else 'N/A'})")
                filters.append(f"Max positions: {settings.MAX_OPEN_POSITIONS}")
                filters.append(f"Max daily trades: {getattr(settings, 'MAX_DAILY_TRADES', 50)}")
                filters.append(f"Min signal strength: {settings.MIN_SIGNAL_STRENGTH}")
                filters.append(f"Cooldown: {getattr(settings, 'TRADE_COOLDOWN_MINUTES', 60)} min")
                log_active_filters(filters)
                
                if not results:
                    set_status("ONLINE", f"Waiting for signals (scanned {len(active_pairs)} pairs)", scan_count=scan_count)
                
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
        set_status("OFFLINE", "Bot stopped")
        log_event("system", "Bot stopped", level="warning")
        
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