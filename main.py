#!/usr/bin/env python3
"""
Crypto Futures Trading Bot
Main Entry Point
"""
import sys
import time
import signal
import threading
from datetime import datetime, date
from typing import Dict, Optional
import schedule

from config import settings, pairs
from config.settings import validate_config
from core import BinanceExchange
from core.order_manager import OrderManager
from risk import RiskManager
from strategies import MultiFactorStrategy, SignalType
from indicators import TechnicalIndicators
from utils import get_logger, TelegramNotifier, TradeLogger

logger = get_logger(__name__)


class TradingBot:
    """Main trading bot orchestrator"""
    
    def __init__(self):
        self.running = False
        self.exchange: Optional[BinanceExchange] = None
        self.risk_manager: Optional[RiskManager] = None
        self.order_manager: Optional[OrderManager] = None
        self.strategy: Optional[MultiFactorStrategy] = None
        self.notifier: Optional[TelegramNotifier] = None
        self.trade_logger: Optional[TradeLogger] = None
        
        # Trading state
        self.last_analysis_time: Dict[str, datetime] = {}
        self.current_date = date.today()
        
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
            
            # Get initial balance
            balance = self.exchange.get_usdt_balance()
            logger.info(f"Account Balance: ${balance:.2f} USDT")
            
            if balance < 5:
                logger.error("Insufficient balance (minimum $5 required)")
                return False
            
            # Initialize components
            capital = min(balance, settings.STARTING_CAPITAL)
            logger.info(f"Using capital: ${capital:.2f}")
            
            self.risk_manager = RiskManager(capital)
            self.order_manager = OrderManager(self.exchange, self.risk_manager)
            self.strategy = MultiFactorStrategy(self.exchange)
            self.notifier = TelegramNotifier()
            self.trade_logger = TradeLogger()
            
            # Setup leverage for all pairs
            for symbol in pairs.get_active_pairs():
                pair_config = pairs.get_pair_config(symbol)
                leverage = pair_config.get('leverage', settings.LEVERAGE)
                self.exchange.set_leverage(symbol, leverage)
                logger.info(f"Set {symbol} leverage to {leverage}x")
            
            # Sync existing positions
            self.order_manager.sync_positions()
            
            # Send startup notification
            self.notifier.send_bot_started(capital, pairs.get_active_pairs())
            
            logger.info("Initialization complete!")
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
            
            # Add indicators
            df_primary = TechnicalIndicators.add_all_indicators(df_primary)
            df_higher = TechnicalIndicators.add_all_indicators(df_higher)
            
            # Get funding rate
            funding = self.exchange.get_funding_rate(symbol)
            
            # Generate signal
            signal = self.strategy.analyze(
                df_primary,
                symbol,
                funding_rate=funding['current_rate'],
                predicted_funding=funding['predicted_rate']
            )
            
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
            if self.risk_manager.get_position(symbol):
                logger.debug(f"Already have position in {symbol}, skipping")
                return None
            
            # Execute the trade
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
    
    def trading_loop(self):
        """Main trading loop"""
        logger.info("Starting trading loop...")
        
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
                    time.sleep(60)
                    continue
                
                # Update balance
                try:
                    balance = self.exchange.get_usdt_balance()
                    self.risk_manager.update_capital(balance)
                except Exception as e:
                    logger.error(f"Error updating balance: {e}")
                
                # Sync positions (check if SL/TP hit)
                self.order_manager.sync_positions()
                
                # Update trailing stops
                self.order_manager.check_and_update_trailing_stops()
                
                # Analyze each pair
                for symbol in pairs.get_active_pairs():
                    # Skip if recently analyzed
                    last_time = self.last_analysis_time.get(symbol)
                    if last_time:
                        elapsed = (datetime.now() - last_time).total_seconds()
                        if elapsed < 60:  # Analyze at most once per minute
                            continue
                    
                    self.last_analysis_time[symbol] = datetime.now()
                    
                    # Analyze and potentially trade
                    result = self.analyze_pair(symbol)
                    if result:
                        logger.info(f"Trade executed for {symbol}")
                    
                    # Small delay between pairs
                    time.sleep(1)
                
                # Wait before next iteration (based on timeframe)
                # For 15m timeframe, check every 1 minute
                time.sleep(60)
                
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
            time.sleep(60)
    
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
