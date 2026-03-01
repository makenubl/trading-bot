#!/usr/bin/env python3
"""
VWAP Trading Dashboard
Shows current position, signal, and VWAP values
"""
import os
import sys
from datetime import datetime
from dotenv import load_dotenv
load_dotenv()

from binance.client import Client

# Configuration
SYMBOL = "ETHUSDT"
INTERVAL = "15m"
VWAP_PERIOD = 6
API_KEY = os.getenv("BINANCE_API_KEY", "")
API_SECRET = os.getenv("BINANCE_API_SECRET", "")

client = Client(API_KEY, API_SECRET)

def get_klines(limit=100):
    """Get candlestick data"""
    klines = client.futures_klines(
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

def calculate_vwap(data, period=VWAP_PERIOD):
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

def get_vwap_at_time(data, idx):
    """Calculate VWAP at a specific index using historical data up to that point"""
    if idx < VWAP_PERIOD:
        return None
    
    window = data[idx-VWAP_PERIOD:idx]
    if len(window) < VWAP_PERIOD:
        return None
    
    tp = [(d['high'] + d['low'] + d['close']) / 3 for d in window]
    vwap = sum(t * v for t, v in zip(tp, [d['volume'] for d in window])) / sum(d['volume'] for d in window)
    return vwap

def get_positions():
    """Get open positions"""
    account = client.futures_account()
    positions = []
    for pos in account['positions']:
        amt = float(pos['positionAmt'])
        if amt != 0 and pos['symbol'] == SYMBOL:
            positions.append({
                'side': 'LONG' if amt > 0 else 'SHORT',
                'size': abs(amt),
                'entry_price': float(pos['entryPrice']),
                'unrealized_pnl': float(pos['unrealizedProfit']),
            })
    return positions

def main():
    print("=" * 70)
    print("VWAP TRADING DASHBOARD")
    print("=" * 70)
    print()
    
    # Get data
    data = get_klines(100)
    current_price = data[-1]['close']
    vwap = calculate_vwap(data)
    
    # Calculate current signal
    signal = "LONG" if current_price > vwap else "SHORT"
    
    # Get positions
    positions = get_positions()
    has_position = len(positions) > 0
    
    # Get account balance
    account = client.futures_account_balance()
    usdt_balance = None
    for asset in account:
        if asset['asset'] == 'USDT':
            usdt_balance = float(asset['balance'])
            break
    
    # Display current market data
    print(f"📊 MARKET DATA ({INTERVAL} timeframe)")
    print(f"   Current Price:     ${current_price:.2f}")
    print(f"   VWAP ({VWAP_PERIOD}-bar):         ${vwap:.2f}")
    print(f"   Signal:           {signal}")
    print(f"   Price vs VWAP:    {((current_price - vwap) / vwap * 100):.3f}%")
    print()
    
    # Display position
    print(f"💰 ACCOUNT")
    print(f"   Balance:          ${usdt_balance:.2f}")
    print()
    
    if has_position:
        pos = positions[0]
        
        # Check if signal flip would close position
        would_flip = (pos['side'] == "LONG" and signal == "SHORT") or (pos['side'] == "SHORT" and signal == "LONG")
        
        print(f"📍 CURRENT POSITION")
        print(f"   Side:             {pos['side']}")
        print(f"   Entry Price:      ${pos['entry_price']:.2f}")
        print(f"   Size:             {pos['size']} ETH")
        print(f"   Notional:         ${pos['size'] * pos['entry_price']:.2f}")
        print(f"   Unrealized P&L:   ${pos['unrealized_pnl']:.2f}")
        print(f"   Current Signal:   {signal}")
        print(f"   Flip Status:      {'⚠️ YES - Would Close!' if would_flip else '✅ No - Keep Holding'}")
    else:
        print(f"📍 CURRENT POSITION")
        print(f"   Status:           NO OPEN POSITION")
        print(f"   Current Signal:  {signal}")
        
        # Check if there was a flip that would trigger entry
        if len(data) >= 2:
            prev_price = data[-2]['close']
            prev_vwap = calculate_vwap(data[:-1])
            if prev_vwap:
                prev_signal = "LONG" if prev_price > prev_vwap else "SHORT"
                would_flip = prev_signal != signal
                if would_flip:
                    print(f"   Flip Detected:    ⚠️ YES - Signal changed from {prev_signal} to {signal}")
                    print(f"   Entry Trigger:    ✅ Should enter {signal} position!")
                else:
                    print(f"   Flip Detected:    ❌ No - Same signal")
    
    # Show last 6 candles with their VWAP values
    print()
    print(f"🕯️ LAST 6 CANDLES (Signal at Close)")
    print("-" * 60)
    print(f"{'Time':<8} {'Close':<10} {'VWAP':<10} {'Signal':<8}")
    print("-" * 60)
    
    # Get indices for last 6 candles
    for i in range(len(data)-6, len(data)):
        candle_vwap = get_vwap_at_time(data, i)
        if candle_vwap:
            candle_signal = "LONG" if data[i]['close'] > candle_vwap else "SHORT"
            dt = datetime.fromtimestamp(data[i]['time'] / 1000).strftime('%H:%M')
            print(f"{dt:<8} ${data[i]['close']:<9.2f} ${candle_vwap:<9.2f} {candle_signal:<8}")
    
    print("-" * 60)
    print()
    print(f"Updated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

if __name__ == "__main__":
    main()
