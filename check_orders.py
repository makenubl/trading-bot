#!/usr/bin/env python3
"""Check open orders per symbol."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core.exchange import BinanceExchange

ex = BinanceExchange()

symbols = ['ONDOUSDT','EGLDUSDT','XTZUSDT','ETCUSDT','ALGOUSDT','LINKUSDT','GRTUSDT','FILUSDT']
for sym in symbols:
    orders = ex.client.futures_get_open_orders(symbol=sym)
    if orders:
        for o in orders:
            otype = o.get('type', '?')
            side = o.get('side', '?')
            qty = o.get('origQty', '?')
            price = o.get('price', '?')
            stop = o.get('stopPrice', '-')
            status = o.get('status', '?')
            print(f"  {sym}: {otype} {side} qty={qty} price={price} stop={stop} {status}")
    else:
        print(f"  {sym}: NO OPEN ORDERS")
