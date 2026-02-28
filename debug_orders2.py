#!/usr/bin/env python3
"""Debug: check exact API response for SL placement."""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core.exchange import BinanceExchange

ex = BinanceExchange()

# First cancel everything to start clean
print("=== Cancelling all orders on all symbols ===")
for sym in ['ONDOUSDT','EGLDUSDT','XTZUSDT','ETCUSDT','ALGOUSDT','LINKUSDT','GRTUSDT','FILUSDT']:
    try:
        ex.client.futures_cancel_all_open_orders(symbol=sym)
        print(f"  {sym}: cancelled")
    except Exception as e:
        print(f"  {sym}: {e}")

import time
time.sleep(2)

# Now try placing SL for EGLDUSDT and inspect raw response
print("\n=== Place SL for EGLDUSDT ===")
try:
    result = ex.client.futures_create_order(
        symbol='EGLDUSDT',
        side='BUY',
        type='STOP_MARKET',
        quantity=4.8,
        stopPrice=4.24,
        reduceOnly=True,
        workingType='MARK_PRICE'
    )
    print(f"  Response type: {type(result)}")
    print(f"  Response: {json.dumps(result, indent=2)}")
except Exception as e:
    print(f"  Error: {e}")

time.sleep(1)

# Check if it shows up
print("\n=== Check open orders for EGLDUSDT ===")
orders = ex.client.futures_get_open_orders(symbol='EGLDUSDT')
print(f"  Regular orders: {len(orders)}")
for o in orders:
    print(f"    {o['type']} {o['side']} stop={o.get('stopPrice','-')} status={o['status']} id={o.get('orderId')}")

# Also check via wrapper
print("\n=== Wrapper get_open_orders() ===")
wrapped = ex.get_open_orders('EGLDUSDT')
print(f"  Total (with algo): {len(wrapped)}")
for o in wrapped:
    print(f"    type={o.get('type')} stop={o.get('stopPrice','-')} status={o.get('status','-')}")
