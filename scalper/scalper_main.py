"""
Scalper Main — Fast 1m/5m scalping bot
========================================
Runs as a SEPARATE PROCESS from the main v3.0.0 swing trader.
Both can run simultaneously on the same Binance account.

Usage:
    python scalper/scalper_main.py              # Run live
    python scalper/scalper_main.py --paper      # Paper trading mode
    python scalper/scalper_main.py --backtest   # Backtest mode (uses cached data)
"""
import sys
import os
import time
import signal
import threading
import math
import argparse
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, List
from dataclasses import dataclass, field

# Add parent dir to path so we can import shared modules
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from binance.client import Client
from binance.exceptions import BinanceAPIException

from scalper import scalper_config as cfg
from scalper.scalper_strategy import (
    add_scalper_indicators, add_5m_indicators,
    generate_scalp_signal, ScalpSignal
)

import pandas as pd
import numpy as np
import logging
import json


# =============================================================================
# LOGGING
# =============================================================================
def setup_logger():
    logger = logging.getLogger('scalper')
    logger.setLevel(getattr(logging, cfg.LOG_LEVEL, logging.INFO))
    
    # Console handler
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    fmt = logging.Formatter('%(asctime)s [SCALPER] %(levelname)s %(message)s',
                           datefmt='%H:%M:%S')
    ch.setFormatter(fmt)
    logger.addHandler(ch)
    
    # File handler
    fh = logging.FileHandler(os.path.join(os.path.dirname(os.path.dirname(__file__)), cfg.LOG_FILE))
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logger.addHandler(fh)
    
    return logger

logger = setup_logger()


# =============================================================================
# POSITION TRACKING
# =============================================================================
@dataclass
class ScalpPosition:
    symbol: str
    side: str
    entry_price: float
    entry_time: datetime
    quantity: float
    position_value: float
    stop_loss: float
    take_profit: float
    trailing_stop: Optional[float] = None
    highest_price: float = 0.0   # For trailing stop (longs)
    lowest_price: float = 999999.0  # For trailing stop (shorts)
    signal_strength: float = 0.0
    reasons: List[str] = field(default_factory=list)


@dataclass
class DailyStats:
    trades: int = 0
    wins: int = 0
    losses: int = 0
    total_pnl: float = 0.0
    consecutive_losses: int = 0
    peak_balance: float = 0.0
    

# =============================================================================
# SCALPER BOT
# =============================================================================
class ScalperBot:
    """Fast 1m/5m scalping bot"""
    
    def __init__(self, paper_mode: bool = False):
        self.paper_mode = paper_mode
        self.running = False
        self.client: Optional[Client] = None
        
        # Position tracking
        self.open_positions: Dict[str, ScalpPosition] = {}
        self.cooldowns: Dict[str, datetime] = {}
        self.daily_stats = DailyStats()
        
        # Data cache
        self.data_1m: Dict[str, pd.DataFrame] = {}
        self.data_5m: Dict[str, pd.DataFrame] = {}
        self.last_data_fetch: Dict[str, datetime] = {}
        
        # Symbol precision cache (avoids repeated exchange_info calls)
        self._precision_cache: Dict[str, dict] = {}
        
        # Paper trading state
        self.paper_balance = 40.0
        self.paper_trades: List[dict] = []
        
        # Ignore SIGHUP (nohup compatibility)
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    
    def _signal_handler(self, signum, frame):
        logger.info("Shutdown signal received")
        self.running = False
    
    def initialize(self) -> bool:
        """Initialize exchange connection"""
        logger.info("=" * 60)
        logger.info(f"SCALPER BOT v{cfg.SCALPER_VERSION}")
        logger.info(f"Mode: {'PAPER' if self.paper_mode else 'LIVE'}")
        logger.info("=" * 60)
        
        try:
            self.client = Client(cfg.BINANCE_API_KEY, cfg.BINANCE_API_SECRET)
            
            # Test connection
            self.client.futures_ping()
            logger.info("Binance connection OK")
            
            # Get balance
            if not self.paper_mode:
                balance = self._get_balance()
                logger.info(f"Account balance: ${balance:.2f}")
                self.daily_stats.peak_balance = balance
            else:
                logger.info(f"Paper balance: ${self.paper_balance:.2f}")
                self.daily_stats.peak_balance = self.paper_balance
            
            # Set leverage for all scalper coins
            for symbol in cfg.SCALPER_COINS:
                try:
                    self.client.futures_change_leverage(symbol=symbol, leverage=cfg.LEVERAGE)
                    logger.info(f"  {symbol}: leverage {cfg.LEVERAGE}x")
                except Exception as e:
                    if "No need" not in str(e):
                        logger.warning(f"  {symbol}: leverage error: {e}")
                time.sleep(0.2)  # Rate limit safety
            
            # Sync any existing positions 
            try:
                self._sync_positions()
            except Exception as e:
                logger.warning(f"Position sync skipped: {e}")
            
            logger.info(f"Scanning {len(cfg.SCALPER_COINS)} coins: {', '.join(cfg.SCALPER_COINS)}")
            return True
            
        except Exception as e:
            logger.error(f"Initialization failed: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return False
    
    def _get_balance(self) -> float:
        """Get USDT balance"""
        if self.paper_mode:
            return self.paper_balance
        try:
            account = self.client.futures_account()
            for asset in account.get('assets', []):
                if asset['asset'] == 'USDT':
                    return float(asset['availableBalance'])
            return 0.0
        except Exception as e:
            logger.error(f"Balance error: {e}")
            return 0.0
    
    def _get_total_balance(self) -> float:
        """Get total margin balance"""
        if self.paper_mode:
            return self.paper_balance
        try:
            account = self.client.futures_account()
            for asset in account.get('assets', []):
                if asset['asset'] == 'USDT':
                    return float(asset['marginBalance'])
            return 0.0
        except Exception as e:
            return 0.0
    
    def _sync_positions(self):
        """Sync with exchange positions (in case bot restarted)"""
        if self.paper_mode:
            return
        try:
            account = self.client.futures_account()
            for pos in account.get('positions', []):
                amt = float(pos['positionAmt'])
                sym = pos['symbol']
                if amt != 0 and sym in cfg.SCALPER_COINS:
                    # Don't track positions opened by main bot
                    # We'll rely on fresh positions only
                    logger.info(f"  Existing position: {sym} {'LONG' if amt > 0 else 'SHORT'} {abs(amt)}")
        except Exception as e:
            logger.error(f"Sync error: {e}")
    
    def _get_symbol_precision(self, symbol: str) -> dict:
        """Get quantity and price precision for symbol (cached)"""
        if symbol in self._precision_cache:
            return self._precision_cache[symbol]
        try:
            info = self.client.futures_exchange_info()
            # Cache ALL symbols at once to avoid repeat calls
            for s in info['symbols']:
                qty_prec = s['quantityPrecision']
                price_prec = s['pricePrecision']
                min_qty = None
                for f in s['filters']:
                    if f['filterType'] == 'LOT_SIZE':
                        min_qty = float(f['minQty'])
                self._precision_cache[s['symbol']] = {
                    'qty_precision': qty_prec,
                    'price_precision': price_prec,
                    'min_qty': min_qty or 10**(-qty_prec)
                }
            if symbol in self._precision_cache:
                return self._precision_cache[symbol]
        except:
            pass
        return {'qty_precision': 0, 'price_precision': 2, 'min_qty': 1}
    
    # =========================================================================
    # DATA FETCHING
    # =========================================================================
    def fetch_data(self, symbol: str) -> bool:
        """Fetch fresh 1m and 5m candle data"""
        try:
            # Fetch 1m candles
            klines_1m = self.client.futures_klines(
                symbol=symbol, interval='1m', limit=cfg.CANDLE_LIMIT
            )
            df_1m = self._klines_to_df(klines_1m)
            df_1m = add_scalper_indicators(df_1m)
            self.data_1m[symbol] = df_1m
            
            # Fetch 5m candles
            klines_5m = self.client.futures_klines(
                symbol=symbol, interval='5m', limit=cfg.CANDLE_LIMIT
            )
            df_5m = self._klines_to_df(klines_5m)
            df_5m = add_5m_indicators(df_5m)
            self.data_5m[symbol] = df_5m
            
            self.last_data_fetch[symbol] = datetime.now()
            return True
            
        except Exception as e:
            logger.error(f"Data fetch error for {symbol}: {e}")
            return False
    
    def _klines_to_df(self, klines) -> pd.DataFrame:
        """Convert Binance klines to DataFrame"""
        df = pd.DataFrame(klines, columns=[
            'open_time', 'open', 'high', 'low', 'close', 'volume',
            'close_time', 'quote_volume', 'trades', 'taker_buy_base',
            'taker_buy_quote', 'ignore'
        ])
        df['open_time'] = pd.to_datetime(df['open_time'], unit='ms')
        for col in ['open', 'high', 'low', 'close', 'volume', 'quote_volume']:
            df[col] = df[col].astype(float)
        df.set_index('open_time', inplace=True)
        return df
    
    # =========================================================================
    # POSITION MANAGEMENT
    # =========================================================================
    def check_exits(self):
        """Check all open positions for exit conditions"""
        positions_to_close = []
        
        for symbol, pos in self.open_positions.items():
            try:
                # Get current price
                if self.paper_mode:
                    if symbol in self.data_1m and len(self.data_1m[symbol]) > 0:
                        current_price = self.data_1m[symbol].iloc[-1]['close']
                    else:
                        continue
                else:
                    ticker = self.client.futures_mark_price(symbol=symbol)
                    current_price = float(ticker['markPrice'])
                
                exit_reason = None
                exit_price = current_price
                
                # 1. Stop loss check
                if pos.side == 'LONG' and current_price <= pos.stop_loss:
                    exit_reason = 'SL'
                    exit_price = pos.stop_loss
                elif pos.side == 'SHORT' and current_price >= pos.stop_loss:
                    exit_reason = 'SL'
                    exit_price = pos.stop_loss
                
                # 2. Take profit check
                if pos.side == 'LONG' and current_price >= pos.take_profit:
                    exit_reason = 'TP'
                    exit_price = pos.take_profit
                elif pos.side == 'SHORT' and current_price <= pos.take_profit:
                    exit_reason = 'TP'
                    exit_price = pos.take_profit
                
                # 3. Trailing stop update (ATR-based)
                if cfg.TRAILING_STOP_ENABLED and exit_reason is None:
                    # Get ATR for this symbol
                    sym_atr = 0
                    if pos.symbol in self.data_1m and len(self.data_1m[pos.symbol]) > 0:
                        sym_atr = self.data_1m[pos.symbol].iloc[-1].get('atr', 0)
                    if pd.isna(sym_atr) or sym_atr <= 0:
                        sym_atr = pos.entry_price * 0.002  # Fallback
                    
                    trail_activation = sym_atr * cfg.TRAILING_ACTIVATION_ATR
                    trail_distance = sym_atr * cfg.TRAILING_DISTANCE_ATR
                    
                    if pos.side == 'LONG':
                        if current_price > pos.highest_price:
                            pos.highest_price = current_price
                        
                        profit = current_price - pos.entry_price
                        if profit >= trail_activation:
                            new_trail = current_price - trail_distance
                            if pos.trailing_stop is None or new_trail > pos.trailing_stop:
                                pos.trailing_stop = new_trail
                            
                            if current_price <= pos.trailing_stop:
                                exit_reason = 'TRAIL'
                                exit_price = pos.trailing_stop
                    
                    else:  # SHORT
                        if current_price < pos.lowest_price:
                            pos.lowest_price = current_price
                        
                        profit = pos.entry_price - current_price
                        if profit >= trail_activation:
                            new_trail = current_price + trail_distance
                            if pos.trailing_stop is None or new_trail < pos.trailing_stop:
                                pos.trailing_stop = new_trail
                            
                            if current_price >= pos.trailing_stop:
                                exit_reason = 'TRAIL'
                                exit_price = pos.trailing_stop
                
                # 4. Time-based exit
                if exit_reason is None:
                    hold_minutes = (datetime.now() - pos.entry_time).total_seconds() / 60
                    if hold_minutes >= cfg.MAX_HOLD_MINUTES:
                        exit_reason = 'TIME'
                        exit_price = current_price
                
                # Execute exit
                if exit_reason:
                    self._close_position(pos, exit_price, exit_reason)
                    positions_to_close.append(symbol)
                    
            except Exception as e:
                logger.error(f"Exit check error for {symbol}: {e}")
        
        for symbol in positions_to_close:
            del self.open_positions[symbol]
    
    def _close_position(self, pos: ScalpPosition, exit_price: float, reason: str):
        """Close a position"""
        if pos.side == 'LONG':
            pnl_pct = ((exit_price - pos.entry_price) / pos.entry_price) * 100
        else:
            pnl_pct = ((pos.entry_price - exit_price) / pos.entry_price) * 100
        
        # Calculate PnL including fees
        fee_cost = pos.position_value * (cfg.TRADING_FEE_PCT / 100) * 2
        raw_pnl = pos.position_value * (pnl_pct / 100)
        net_pnl = raw_pnl - fee_cost
        
        hold_time = (datetime.now() - pos.entry_time).total_seconds()
        is_win = net_pnl > 0
        
        # Update stats
        self.daily_stats.trades += 1
        self.daily_stats.total_pnl += net_pnl
        if is_win:
            self.daily_stats.wins += 1
            self.daily_stats.consecutive_losses = 0
        else:
            self.daily_stats.losses += 1
            self.daily_stats.consecutive_losses += 1
        
        # Cooldown
        self.cooldowns[pos.symbol] = datetime.now()
        
        # Paper mode balance update
        if self.paper_mode:
            self.paper_balance += net_pnl
        
        # Execute on exchange
        if not self.paper_mode:
            try:
                close_side = 'SELL' if pos.side == 'LONG' else 'BUY'
                self.client.futures_create_order(
                    symbol=pos.symbol,
                    side=close_side,
                    type='MARKET',
                    quantity=pos.quantity,
                    reduceOnly=True
                )
                # Cancel any pending SL/TP orders
                try:
                    self.client.futures_cancel_all_open_orders(symbol=pos.symbol)
                except:
                    pass
            except Exception as e:
                logger.error(f"Close order error for {pos.symbol}: {e}")
        
        emoji = "✅" if is_win else "❌"
        logger.info(
            f"{emoji} CLOSED {pos.symbol} {pos.side} | "
            f"{reason} | PnL ${net_pnl:+.3f} ({pnl_pct:+.2f}%) | "
            f"Hold {hold_time:.0f}s | "
            f"Day: {self.daily_stats.trades}T {self.daily_stats.wins}W ${self.daily_stats.total_pnl:+.3f}"
        )
    
    def _open_position(self, signal: ScalpSignal):
        """Open a new scalp position"""
        balance = self._get_balance()
        
        # Position sizing
        risk_amount = balance * (cfg.RISK_PER_TRADE / 100)
        sl_distance = abs(signal.entry_price - signal.stop_loss) / signal.entry_price
        if sl_distance <= 0:
            return
        
        position_value = risk_amount / sl_distance
        max_pv = balance * (cfg.MAX_POSITION_SIZE_PCT / 100) * cfg.LEVERAGE
        position_value = min(position_value, max_pv)
        
        quantity = position_value / signal.entry_price
        
        # Get precision
        prec = self._get_symbol_precision(signal.symbol)
        qty_prec = prec['qty_precision']
        quantity = round(quantity, qty_prec)
        
        # Min notional check ($5)
        notional = quantity * signal.entry_price
        if notional < 5:
            min_qty = 5.0 / signal.entry_price
            if qty_prec == 0:
                quantity = math.ceil(min_qty)
            else:
                quantity = math.ceil(min_qty * 10**qty_prec) / 10**qty_prec
            notional = quantity * signal.entry_price
        
        # Margin check
        margin_needed = notional / cfg.LEVERAGE
        if margin_needed > balance * 0.95:
            logger.warning(f"Insufficient margin for {signal.symbol}: need ${margin_needed:.2f}, have ${balance:.2f}")
            return
        
        # Execute on exchange
        if not self.paper_mode:
            try:
                order_side = 'BUY' if signal.side == 'LONG' else 'SELL'
                order = self.client.futures_create_order(
                    symbol=signal.symbol,
                    side=order_side,
                    type='MARKET',
                    quantity=quantity
                )
                
                # Place SL
                sl_side = 'SELL' if signal.side == 'LONG' else 'BUY'
                self.client.futures_create_order(
                    symbol=signal.symbol,
                    side=sl_side,
                    type='STOP_MARKET',
                    stopPrice=round(signal.stop_loss, prec['price_precision']),
                    closePosition=True,
                    workingType='MARK_PRICE'
                )
                
                # Place TP
                self.client.futures_create_order(
                    symbol=signal.symbol,
                    side=sl_side,
                    type='TAKE_PROFIT_MARKET',
                    stopPrice=round(signal.take_profit, prec['price_precision']),
                    closePosition=True,
                    workingType='MARK_PRICE'
                )
                
                actual_price = float(order.get('avgPrice', signal.entry_price))
                
            except Exception as e:
                logger.error(f"Order execution error for {signal.symbol}: {e}")
                return
        else:
            actual_price = signal.entry_price
        
        # Track position
        pos = ScalpPosition(
            symbol=signal.symbol,
            side=signal.side,
            entry_price=actual_price,
            entry_time=datetime.now(),
            quantity=quantity,
            position_value=notional,
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit,
            highest_price=actual_price,
            lowest_price=actual_price,
            signal_strength=signal.strength,
            reasons=signal.reasons
        )
        self.open_positions[signal.symbol] = pos
        
        mode_tag = "[PAPER]" if self.paper_mode else "[LIVE]"
        sig_mode = getattr(signal, 'mode', '?')
        sl_dist_pct = abs(signal.stop_loss - actual_price) / actual_price * 100
        tp_dist_pct = abs(signal.take_profit - actual_price) / actual_price * 100
        logger.info(
            f"🎯 {mode_tag} OPENED [{sig_mode}] {signal.symbol} {signal.side} | "
            f"Entry ${actual_price:.4f} | SL ${signal.stop_loss:.4f} ({sl_dist_pct:.2f}%) | "
            f"TP ${signal.take_profit:.4f} ({tp_dist_pct:.2f}%) | "
            f"Qty {quantity} (${notional:.2f}) | "
            f"Str {signal.strength:.2f} | {', '.join(signal.reasons)}"
        )
    
    # =========================================================================
    # DAILY LIMIT CHECKS
    # =========================================================================
    def _can_trade(self) -> tuple:
        """Check daily limits"""
        if self.daily_stats.trades >= cfg.MAX_DAILY_TRADES:
            return False, f"Daily trade limit ({cfg.MAX_DAILY_TRADES})"
        
        if self.daily_stats.consecutive_losses >= cfg.MAX_CONSECUTIVE_LOSSES:
            # Check if cooldown period has passed
            cooldown_mins = getattr(cfg, 'LOSS_STREAK_COOLDOWN_MINS', 15)
            if hasattr(self, '_loss_streak_time'):
                elapsed = (datetime.now() - self._loss_streak_time).total_seconds() / 60
                if elapsed >= cooldown_mins:
                    self.daily_stats.consecutive_losses = 0  # Reset after cooldown
                    logger.info(f"Loss streak cooldown expired — resuming trading")
                else:
                    return False, f"Loss streak cooldown ({cooldown_mins - elapsed:.0f}min left)"
            else:
                self._loss_streak_time = datetime.now()
                return False, f"Consecutive losses ({self.daily_stats.consecutive_losses}) — cooling down {cooldown_mins}min"
        
        balance = self._get_total_balance()
        if self.daily_stats.peak_balance > 0:
            daily_loss_pct = ((self.daily_stats.peak_balance - balance) / self.daily_stats.peak_balance) * 100
            if daily_loss_pct >= cfg.MAX_DAILY_LOSS_PCT:
                return False, f"Daily loss limit ({daily_loss_pct:.1f}%)"
        
        return True, "OK"
    
    # =========================================================================
    # MAIN LOOP
    # =========================================================================
    def run(self):
        """Main scalper loop"""
        if not self.initialize():
            return
        
        self.running = True
        scan_count = 0
        
        # Register shutdown handlers now that self.running is True
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
        
        logger.info("=" * 60)
        logger.info("SCALPER v3.0 — MEAN-REVERSION ONLY ENGINE")
        logger.info(f"Coins: {', '.join(cfg.SCALPER_COINS)}")
        logger.info(f"SL: {cfg.ATR_SL_MULTIPLIER}x ATR (WIDE) | TP: {cfg.ATR_TP_MULTIPLIER}x ATR (TIGHT) | Max hold: {cfg.MAX_HOLD_MINUTES}min")
        logger.info(f"Max positions: {cfg.MAX_OPEN_POSITIONS} | Scan: every {cfg.SCAN_INTERVAL}s")
        logger.info(f"Regime: ADX<{cfg.ADX_MAX_FOR_MR}=TRADE, ADX>{cfg.ADX_STRONG_TREND}=SKIP")
        bad_hrs = ','.join(str(h) for h in sorted(cfg.BAD_HOURS)) if cfg.TIME_FILTER_ENABLED else 'OFF'
        logger.info(f"Time filter: BAD hours(UTC)=[{bad_hrs}]")
        logger.info("=" * 60)
        
        while self.running:
            try:
                scan_count += 1
                
                # Reset daily stats at midnight UTC
                utc_now = datetime.now(timezone.utc)
                if utc_now.hour == 0 and utc_now.minute == 0 and scan_count % 20 == 1:
                    logger.info(f"Daily reset | Yesterday: {self.daily_stats.trades}T, ${self.daily_stats.total_pnl:+.3f}")
                    self.daily_stats = DailyStats(peak_balance=self._get_total_balance())
                
                # Check exits first (every cycle)
                if self.open_positions:
                    self.check_exits()
                
                # Check if we can trade
                can_trade, reason = self._can_trade()
                if not can_trade:
                    if scan_count % 100 == 1:
                        logger.warning(f"Trading paused: {reason}")
                    time.sleep(cfg.SCAN_INTERVAL)
                    continue
                
                # Scan for entries (only if we have capacity)
                if len(self.open_positions) < cfg.MAX_OPEN_POSITIONS:
                    for symbol in cfg.SCALPER_COINS:
                        if symbol in self.open_positions:
                            continue
                        
                        # Cooldown check
                        if symbol in self.cooldowns:
                            elapsed = (datetime.now() - self.cooldowns[symbol]).total_seconds()
                            if elapsed < cfg.TRADE_COOLDOWN_SECONDS:
                                continue
                        
                        # Fetch fresh data
                        if not self.fetch_data(symbol):
                            continue
                        
                        # Generate signal
                        df_1m = self.data_1m.get(symbol)
                        df_5m = self.data_5m.get(symbol)
                        if df_1m is None or df_5m is None:
                            continue
                        
                        sig = generate_scalp_signal(df_1m, df_5m, symbol)
                        if sig and sig.is_valid:
                            mode_tag = getattr(sig, 'mode', '?')
                            logger.info(f"\U0001f4e1 Signal [{mode_tag}]: {symbol} {sig.side} str={sig.strength:.2f} | {', '.join(sig.reasons)}")
                            self._open_position(sig)
                            
                            if len(self.open_positions) >= cfg.MAX_OPEN_POSITIONS:
                                break
                
                # Periodic status log
                if scan_count % 200 == 0:
                    balance = self._get_total_balance()
                    open_str = ', '.join(f"{s} {p.side}" for s, p in self.open_positions.items()) or "none"
                    logger.info(
                        f"[Status] Bal ${balance:.2f} | "
                        f"Open: {open_str} | "
                        f"Day: {self.daily_stats.trades}T {self.daily_stats.wins}W "
                        f"${self.daily_stats.total_pnl:+.3f}"
                    )
                
                time.sleep(cfg.SCAN_INTERVAL)
                
            except KeyboardInterrupt:
                break
            except Exception as e:
                logger.error(f"Loop error: {e}")
                time.sleep(5)
        
        # Shutdown
        logger.info("Scalper stopping...")
        if self.open_positions:
            logger.warning(f"Leaving {len(self.open_positions)} open positions!")
            for s, p in self.open_positions.items():
                logger.warning(f"  {s} {p.side} entry ${p.entry_price}")
        
        final_pnl = self.daily_stats.total_pnl
        logger.info(f"Session: {self.daily_stats.trades} trades, ${final_pnl:+.3f}")
        logger.info("Scalper stopped.")


# =============================================================================
# BACKTEST MODE
# =============================================================================
def run_backtest():
    """Backtest the scalper strategy on cached 1m data.
    Downloads 1m data if not available."""
    logger.info("=" * 60)
    logger.info("SCALPER BACKTEST MODE")
    logger.info("=" * 60)
    
    # Try to load cached data
    sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
    
    try:
        from download_data import load_cached
    except ImportError:
        logger.error("Cannot import download_data module")
        return
    
    # We need 1m data — check if cached
    from binance.client import Client as BClient
    
    coin_data = {}
    client = BClient(cfg.BINANCE_API_KEY, cfg.BINANCE_API_SECRET)
    
    for symbol in cfg.SCALPER_COINS:
        logger.info(f"Loading {symbol}...")
        
        # Try cache first (1m data = a LOT of candles)
        df_1m = load_cached(symbol, '1m')
        if df_1m is None or len(df_1m) < 1000:
            logger.info(f"  Downloading 1m data for {symbol} (30 days)...")
            try:
                klines = client.futures_klines(
                    symbol=symbol, interval='1m', limit=1500
                )
                df_1m = pd.DataFrame(klines, columns=[
                    'open_time', 'open', 'high', 'low', 'close', 'volume',
                    'close_time', 'quote_volume', 'trades', 'taker_buy_base',
                    'taker_buy_quote', 'ignore'
                ])
                df_1m['open_time'] = pd.to_datetime(df_1m['open_time'], unit='ms')
                for col in ['open', 'high', 'low', 'close', 'volume']:
                    df_1m[col] = df_1m[col].astype(float)
                df_1m.set_index('open_time', inplace=True)
                logger.info(f"  Downloaded {len(df_1m)} candles")
            except Exception as e:
                logger.error(f"  Download failed: {e}")
                continue
        
        df_5m = load_cached(symbol, '5m')
        if df_5m is None or len(df_5m) < 200:
            logger.info(f"  Downloading 5m data for {symbol}...")
            try:
                klines = client.futures_klines(
                    symbol=symbol, interval='5m', limit=1500
                )
                df_5m = pd.DataFrame(klines, columns=[
                    'open_time', 'open', 'high', 'low', 'close', 'volume',
                    'close_time', 'quote_volume', 'trades', 'taker_buy_base',
                    'taker_buy_quote', 'ignore'
                ])
                df_5m['open_time'] = pd.to_datetime(df_5m['open_time'], unit='ms')
                for col in ['open', 'high', 'low', 'close', 'volume']:
                    df_5m[col] = df_5m[col].astype(float)
                df_5m.set_index('open_time', inplace=True)
            except Exception as e:
                logger.error(f"  Download failed: {e}")
                continue
        
        df_1m = add_scalper_indicators(df_1m)
        df_5m = add_5m_indicators(df_5m)
        coin_data[symbol] = {'1m': df_1m, '5m': df_5m}
        logger.info(f"  {symbol}: {len(df_1m)} 1m candles, {len(df_5m)} 5m candles")
    
    if not coin_data:
        logger.error("No data loaded!")
        return
    
    # Run simulation
    logger.info(f"\nRunning backtest on {len(coin_data)} coins...")
    
    capital = 40.0
    all_trades = []
    open_positions = {}
    cooldowns = {}
    peak_capital = capital
    max_drawdown = 0.0
    
    # Build unified timeline from 1m data
    all_times = set()
    for sym, data in coin_data.items():
        all_times.update(data['1m'].index)
    all_times = sorted(all_times)
    
    logger.info(f"Period: {all_times[0]} to {all_times[-1]} ({len(all_times)} steps)")
    
    for step, current_time in enumerate(all_times):
        if step % 5000 == 0 and step > 0:
            pnl = sum(t['pnl'] for t in all_trades)
            logger.info(f"  Step {step}/{len(all_times)}: {len(all_trades)} trades, ${pnl:+.2f}")
        
        # Check exits
        to_close = []
        for sym, pos in open_positions.items():
            if sym not in coin_data or current_time not in coin_data[sym]['1m'].index:
                continue
            
            candle = coin_data[sym]['1m'].loc[current_time]
            exit_price = exit_reason = None
            
            if pos['side'] == 'LONG':
                if candle['low'] <= pos['stop_loss']:
                    exit_price, exit_reason = pos['stop_loss'], 'SL'
                elif candle['high'] >= pos['take_profit']:
                    exit_price, exit_reason = pos['take_profit'], 'TP'
            else:
                if candle['high'] >= pos['stop_loss']:
                    exit_price, exit_reason = pos['stop_loss'], 'SL'
                elif candle['low'] <= pos['take_profit']:
                    exit_price, exit_reason = pos['take_profit'], 'TP'
            
            # Time-based exit
            if exit_reason is None:
                hold = (current_time - pos['entry_time']).total_seconds() / 60
                if hold >= cfg.MAX_HOLD_MINUTES:
                    exit_price = candle['close']
                    exit_reason = 'TIME'
            
            if exit_price:
                if pos['side'] == 'LONG':
                    pnl_pct = ((exit_price - pos['entry_price']) / pos['entry_price']) * 100
                else:
                    pnl_pct = ((pos['entry_price'] - exit_price) / pos['entry_price']) * 100
                
                fee = pos['value'] * (cfg.TRADING_FEE_PCT / 100) * 2
                pnl = pos['value'] * (pnl_pct / 100) - fee
                capital += pnl
                
                all_trades.append({
                    'symbol': sym, 'side': pos['side'],
                    'entry_price': pos['entry_price'], 'exit_price': exit_price,
                    'entry_time': pos['entry_time'], 'exit_time': current_time,
                    'reason': exit_reason, 'pnl': pnl, 'pnl_pct': pnl_pct,
                })
                cooldowns[sym] = current_time
                to_close.append(sym)
        
        for sym in to_close:
            del open_positions[sym]
        
        # Track drawdown
        if step % 100 == 0:
            if capital > peak_capital:
                peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_drawdown:
                max_drawdown = dd
        
        # New entries
        if len(open_positions) >= cfg.MAX_OPEN_POSITIONS or capital <= 0:
            continue
        
        for symbol in coin_data:
            if len(open_positions) >= cfg.MAX_OPEN_POSITIONS:
                break
            if symbol in open_positions:
                continue
            
            # Cooldown
            if symbol in cooldowns:
                elapsed = (current_time - cooldowns[symbol]).total_seconds()
                if elapsed < cfg.TRADE_COOLDOWN_SECONDS:
                    continue
            
            df_1m = coin_data[symbol]['1m']
            if current_time not in df_1m.index:
                continue
            
            loc = df_1m.index.get_loc(current_time)
            if loc < 30:
                continue
            
            window_1m = df_1m.iloc[max(0, loc - 60):loc + 1]
            
            # Find matching 5m candle
            df_5m = coin_data[symbol]['5m']
            fivemin_before = df_5m[df_5m.index <= current_time].tail(30)
            if len(fivemin_before) < 20:
                continue
            
            signal = generate_scalp_signal(window_1m, fivemin_before, symbol)
            if signal is None or not signal.is_valid:
                continue
            
            # Position sizing
            is_volatile = any(v in symbol for v in cfg.VOLATILE_COINS)
            sl_pct = cfg.STOP_LOSS_PCT * (cfg.VOLATILE_SL_MULTIPLIER if is_volatile else 1.0)
            
            risk = capital * (cfg.RISK_PER_TRADE / 100)
            sl_dist = sl_pct / 100
            pv = risk / sl_dist if sl_dist > 0 else risk * 10
            max_pv = capital * (cfg.MAX_POSITION_SIZE_PCT / 100) * cfg.LEVERAGE
            pv = min(pv, max_pv)
            
            open_positions[symbol] = {
                'side': signal.side,
                'entry_price': signal.entry_price,
                'entry_time': current_time,
                'stop_loss': signal.stop_loss,
                'take_profit': signal.take_profit,
                'value': pv,
            }
    
    # Results
    if not all_trades:
        logger.info("No trades generated!")
        return
    
    total = len(all_trades)
    winners = [t for t in all_trades if t['pnl'] > 0]
    losers = [t for t in all_trades if t['pnl'] <= 0]
    total_pnl = sum(t['pnl'] for t in all_trades)
    gross_win = sum(t['pnl'] for t in winners)
    gross_loss = abs(sum(t['pnl'] for t in losers)) or 0.01
    pf = gross_win / gross_loss
    wr = len(winners) / total * 100
    tp_hits = len([t for t in all_trades if t['reason'] == 'TP'])
    sl_hits = len([t for t in all_trades if t['reason'] == 'SL'])
    time_exits = len([t for t in all_trades if t['reason'] == 'TIME'])
    
    avg_hold = 0
    for t in all_trades:
        hold = (t['exit_time'] - t['entry_time']).total_seconds() / 60
        avg_hold += hold
    avg_hold /= total
    
    logger.info(f"\n{'='*60}")
    logger.info(f"  SCALPER BACKTEST RESULTS")
    logger.info(f"{'='*60}")
    logger.info(f"  Trades:     {total}")
    logger.info(f"  Win Rate:   {wr:.1f}%")
    logger.info(f"  PnL:        ${total_pnl:+.2f}")
    logger.info(f"  PF:         {pf:.2f}")
    logger.info(f"  Max DD:     {max_drawdown:.1f}%")
    logger.info(f"  TP: {tp_hits} | SL: {sl_hits} | TIME: {time_exits}")
    logger.info(f"  Avg Hold:   {avg_hold:.1f} minutes")
    logger.info(f"  Final Cap:  ${capital:.2f}")
    logger.info(f"{'='*60}")
    
    # Per-coin breakdown
    logger.info(f"\n  Per-coin:")
    for symbol in cfg.SCALPER_COINS:
        coin_trades = [t for t in all_trades if t['symbol'] == symbol]
        if coin_trades:
            coin_pnl = sum(t['pnl'] for t in coin_trades)
            coin_wins = len([t for t in coin_trades if t['pnl'] > 0])
            coin_wr = coin_wins / len(coin_trades) * 100
            logger.info(f"    {symbol}: {len(coin_trades)}T, WR {coin_wr:.0f}%, ${coin_pnl:+.2f}")


# =============================================================================
# ENTRY POINT
# =============================================================================
def main():
    parser = argparse.ArgumentParser(description='Scalper Bot v3.0')
    parser.add_argument('--paper', action='store_true', help='Paper trading mode')
    parser.add_argument('--backtest', action='store_true', help='Backtest mode')
    args = parser.parse_args()
    
    if args.backtest:
        run_backtest()
    else:
        bot = ScalperBot(paper_mode=args.paper)
        bot.run()


if __name__ == '__main__':
    main()
