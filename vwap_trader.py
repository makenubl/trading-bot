"""
VWAP Trading Bot - Live Trading
Based on: 6-bar rolling VWAP strategy on 15m timeframe

Settings:
- Timeframe: 15m
- VWAP Period: 6 bars
- Entry: Price > VWAP = LONG, Price < VWAP = SHORT
- Exit: Signal flip
- Check: ONLY at 15m candle close (matches backtest!)
- Stop Loss: 2%
- Take Profit: 3%
"""

import time
import os
import sys
from datetime import datetime, timedelta

# Load environment
from dotenv import load_dotenv
load_dotenv()

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from binance.client import Client
from binance.exceptions import BinanceAPIException

# Configuration
SYMBOL = "ETHUSDT"
INTERVAL = "15m"
VWAP_PERIOD = 6
LEVERAGE = 5
CAPITAL_PERCENT = 100
STOP_LOSS_PCT = 2.0
TAKE_PROFIT_PCT = 3.0
MIN_NOTIONAL = 20

# PAPER TRADING MODE
PAPER_TRADING = False  # LIVE TRADING!

# API Keys
API_KEY = os.getenv("BINANCE_API_KEY", "")
API_SECRET = os.getenv("BINANCE_API_SECRET", "")


class VWAPTrader:
    def __init__(self):
        self.client = Client(API_KEY, API_SECRET)
        print(f"VWAP Trader initialized for {SYMBOL}")
        
        # Track last signal from previous iteration
        self.last_signal = None
        
        # Track last candle close time (only check on new candles!)
        self.last_candle_time = None
        
        # Paper trading state
        self.paper_balance = 100.0
        self.paper_position = None
        
        if PAPER_TRADING:
            print("⚠️  PAPER TRADING MODE")
            print(f"📝 Starting paper balance: ${self.paper_balance:.2f}")
        else:
            print("⚠️  LIVE TRADING MODE - Real money at risk!")
    
    def get_klines(self, limit=100):
        """Get candlestick data"""
        klines = self.client.futures_klines(
            symbol=SYMBOL,
            interval=INTERVAL,
            limit=limit
        )
        
        data = []
        for k in klines:
            data.append({
                'time': k[0],
                'open': float(k[1]),
                'high': float(k[2]),
                'low': float(k[3]),
                'close': float(k[4]),
                'volume': float(k[5]),
            })
        return data
    
    def calculate_vwap(self, data, period=VWAP_PERIOD):
        """Calculate rolling VWAP"""
        if len(data) < period:
            return None
        
        window = data[-period:]
        tp = [(h + l + c) / 3 for h, l, c in zip(
            [d['high'] for d in window],
            [d['low'] for d in window],
            [d['close'] for d in window]
        )]
        
        vwap = sum(t * v for t, v in zip(tp, [d['volume'] for d in window])) / sum(d['volume'] for d in window)
        return vwap
    
    def get_current_price(self):
        """Get current price"""
        ticker = self.client.futures_mark_price(symbol=SYMBOL)
        return float(ticker['markPrice'])
    
    def get_balance(self):
        """Get USDT balance"""
        if PAPER_TRADING:
            return self.paper_balance
        
        account = self.client.futures_account()
        for asset in account['assets']:
            if asset['asset'] == 'USDT':
                return float(asset['availableBalance'])
        return 0
    
    def get_positions(self):
        """Get open positions"""
        if PAPER_TRADING:
            if self.paper_position:
                return [{
                    'side': self.paper_position['side'],
                    'size': self.paper_position['quantity'],
                    'entry_price': self.paper_position['entry_price'],
                }]
            return []
        
        account = self.client.futures_account()
        positions = []
        for pos in account['positions']:
            amt = float(pos['positionAmt'])
            if amt != 0 and pos['symbol'] == SYMBOL:
                positions.append({
                    'side': 'LONG' if amt > 0 else 'SHORT',
                    'size': abs(amt),
                    'entry_price': float(pos['entryPrice']),
                })
        return positions
    
    def set_leverage(self):
        """Set leverage"""
        if PAPER_TRADING:
            return
        
        try:
            self.client.futures_change_leverage(symbol=SYMBOL, leverage=LEVERAGE)
            print(f"Set leverage to {LEVERAGE}x")
        except Exception as e:
            print(f"Error setting leverage: {e}")
    
    def place_order(self, side, quantity):
        """Place market order with SL/TP"""
        if PAPER_TRADING:
            current_price = self.get_current_price()
            self.paper_position = {
                'side': 'LONG' if side == 'BUY' else 'SHORT',
                'entry_price': current_price,
                'quantity': quantity,
            }
            print(f"📝 [PAPER] {'BUY' if side == 'BUY' else 'SELL'} {quantity} {SYMBOL} @ ${current_price:.2f}")
            return {'avgPrice': current_price}
        
        try:
            order = self.client.futures_create_order(
                symbol=SYMBOL,
                side=side,
                type='MARKET',
                quantity=quantity,
            )
            print(f"✅ Order placed: {side} {quantity} {SYMBOL}")
            
            time.sleep(2)
            fill_price = self.get_current_price()
            print(f"📊 Fill price: ${fill_price:.2f}")
            
            if side == 'BUY':
                sl_price = fill_price * (1 - STOP_LOSS_PCT / 100)
                tp_price = fill_price * (1 + TAKE_PROFIT_PCT / 100)
            else:
                sl_price = fill_price * (1 + STOP_LOSS_PCT / 100)
                tp_price = fill_price * (1 - TAKE_PROFIT_PCT / 100)
            
            sl_price = round(sl_price, 2)
            tp_price = round(tp_price, 2)
            
            print(f"📊 SL: ${sl_price} | TP: ${tp_price}")
            
            # Stop loss
            try:
                self.client.futures_create_order(
                    symbol=SYMBOL,
                    side='SELL' if side == 'BUY' else 'BUY',
                    type='STOP_MARKET',
                    stopPrice=sl_price,
                    closePosition=True,
                )
                print(f"✅ SL placed: ${sl_price}")
            except Exception as e:
                print(f"⚠️ SL Error: {e}")
            
            # Take profit
            try:
                time.sleep(1)
                self.client.futures_create_order(
                    symbol=SYMBOL,
                    side='SELL' if side == 'BUY' else 'BUY',
                    type='TAKE_PROFIT_MARKET',
                    stopPrice=tp_price,
                    closePosition=True,
                )
                print(f"✅ TP placed: ${tp_price}")
            except Exception as e:
                print(f"⚠️ TP Error: {e}")
            
            return order
        except Exception as e:
            print(f"Error placing order: {e}")
            return None
    
    def close_position(self):
        """Close current position"""
        if PAPER_TRADING:
            if not self.paper_position:
                return None
            current_price = self.get_current_price()
            if self.paper_position['side'] == 'LONG':
                pnl = (current_price - self.paper_position['entry_price']) * self.paper_position['quantity']
            else:
                pnl = (self.paper_position['entry_price'] - current_price) * self.paper_position['quantity']
            self.paper_balance += pnl
            print(f"📝 [PAPER] Closed @ ${current_price:.2f}, P&L: ${pnl:.2f}")
            self.paper_position = None
            return {'avgPrice': current_price}
        
        positions = self.get_positions()
        if not positions:
            return None
        
        pos = positions[0]
        side = 'SELL' if pos['side'] == 'LONG' else 'BUY'
        
        try:
            order = self.client.futures_create_order(
                symbol=SYMBOL,
                side=side,
                type='MARKET',
                quantity=pos['size'],
                reduceOnly=True,
            )
            print(f"Position closed: {side} {pos['size']} {SYMBOL}")
            return order
        except Exception as e:
            print(f"Error closing position: {e}")
            return None
    
    def run(self):
        """Main trading loop"""
        mode = "PAPER" if PAPER_TRADING else "LIVE"
        
        print("=" * 50)
        print(f"VWAP Trading Bot ({mode})")
        print(f"Symbol: {SYMBOL}, TF: {INTERVAL}, VWAP: {VWAP_PERIOD}")
        print("⚠️ Checking ONLY at 15m candle closes (matches backtest)")
        print("=" * 50)
        
        self.set_leverage()
        
        while True:
            try:
                # Get data
                data = self.get_klines(limit=50)
                current_price = self.get_current_price()
                vwap = self.calculate_vwap(data)
                
                if vwap is None:
                    print("Not enough data for VWAP")
                    time.sleep(60)
                    continue
                
                # Get latest candle close time
                latest_candle_time = data[-1]['time']
                
                # Determine signal
                signal = "LONG" if current_price > vwap else "SHORT"
                
                # Get position
                positions = self.get_positions()
                has_position = len(positions) > 0
                
                # Get balance
                balance = self.get_balance()
                pos_info = ""
                if has_position:
                    pos = positions[0]
                    pos_info = f" | {pos['side']} @ {pos['entry_price']:.2f}"
                
                # ONLY check on new candle (matches backtest!)
                if self.last_candle_time is None or latest_candle_time > self.last_candle_time:
                    # New candle closed - check for signals
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] NEW CANDLE | Price: {current_price:.2f} | VWAP: {vwap:.2f} | Signal: {signal} | Pos: {'YES' if has_position else 'NO'}")
                    
                    # Trading logic - only at candle close
                    if not has_position:
                        # No position - check for entry on signal flip
                        if self.last_signal is not None and signal != self.last_signal:
                            quantity = (balance * CAPITAL_PERCENT / 100) / current_price
                            quantity = round(quantity, 3)
                            notional = quantity * current_price
                            
                            if notional < MIN_NOTIONAL:
                                quantity = round(MIN_NOTIONAL / current_price, 3)
                                notional = quantity * current_price
                            
                            if quantity > 0 and notional >= MIN_NOTIONAL:
                                side = 'BUY' if signal == 'LONG' else 'SELL'
                                print(f"\n>>> ENTERING {signal} | Price: {current_price:.2f} | VWAP: {vwap:.2f}")
                                self.place_order(side, quantity)
                    
                    else:
                        # Have position - exit on signal flip
                        pos = positions[0]
                        if signal != pos['side']:
                            print(f"\n>>> SIGNAL FLIP: {pos['side']} -> {signal} | Closing...")
                            self.close_position()
                    
                    # Update signal after trading
                    self.last_signal = signal
                    self.last_candle_time = latest_candle_time
                
                # Wait and check again
                # Check every 30 seconds if new candle has formed
                time.sleep(30)
                
            except KeyboardInterrupt:
                print("\n\nStopping bot...")
                if not PAPER_TRADING:
                    positions = self.get_positions()
                    if positions:
                        print("Closing positions...")
                        self.close_position()
                else:
                    print(f"📝 Final balance: ${self.paper_balance:.2f}")
                break
            except Exception as e:
                print(f"Error: {e}")
                time.sleep(30)


if __name__ == "__main__":
    if not API_KEY or not API_SECRET:
        print("ERROR: Set BINANCE_API_KEY and BINANCE_API_SECRET in .env")
        sys.exit(1)
    
    trader = VWAPTrader()
    trader.run()
