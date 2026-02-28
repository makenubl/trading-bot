#!/usr/bin/env python3
"""Debug: check raw open orders from Binance API."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core.exchange import BinanceExchange

ex = BinanceExchange()

# Check using raw API
print("=== RAW futures_get_open_orders() ===")
all_orders = ex.client.futures_get_open_orders()
print(f"Total open orders: {len(all_orders)}")
for o in all_orders:
    print(f"  {o['symbol']} {o['type']} {o['side']} qty={o['origQty']} stop={o.get('stopPrice','-')} status={o['status']}")

# Also check our wrapper
print("\n=== get_open_orders() wrapper ===")
for sym in ['ONDOUSDT','EGLDUSDT','XTZUSDT','ETCUSDT','ALGOUSDT','LINKUSDT','GRTUSDT','FILUSDT']:
    orders = ex.get_open_orders(sym)
    print(f"  {sym}: {len(orders)} orders")
    for o in orders:
        print(f"    type={o.get('type')} side={o.get('side')} stop={o.get('stopPrice','-')} status={o.get('status','-')}")

# Also try placing a test SL manually to see if it sticks
print("\n=== Manual test: place SL for EGLDUSDT ===")
try:
    positions = ex.client.futures_position_information(symbol='EGLDUSDT')
    for p in positions:
        amt = float(p.get('positionAmt', 0))
        entry = float(p.get('entryPrice', 0))
        if amt != 0:
            print(f"  Position: {amt} @ {entry}")
            # Calculate SL
            sl = round(entry * 1.008, 2)  # 0.8% above entry for SHORT
            print(f"  Placing SL @ {sl}")
            order = ex.client.futures_create_order(
                symbol='EGLDUSDT',
                side='BUY',
                type='STOP_MARKET',
                quantity=abs(amt),
                stopPrice=sl,
                reduceOnly=True,
                workingType='MARK_PRICE'
            )
            print(f"  Order placed: {order['orderId']} status={order['status']}")
            
            # Now check if it exists
            import time
            time.sleep(1)
            check = ex.client.futures_get_open_orders(symbol='EGLDUSDT')
            print(f"  After 1s: {len(check)} open orders for EGLDUSDT")
            for co in check:
                print(f"    {co['type']} {co['side']} stop={co.get('stopPrice','-')} status={co['status']}")
except Exception as e:
    print(f"  Error: {e}")
