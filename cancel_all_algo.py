#!/usr/bin/env python3
"""Cancel all remaining algo orders."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core.exchange import BinanceExchange

ex = BinanceExchange()

# Get all positions
positions = ex.get_positions()
symbols = set(p['symbol'] for p in positions)
print(f"Symbols with positions: {symbols}")

# Cancel all orders (both regular + algo) for each symbol
for sym in symbols:
    print(f"Cancelling {sym}...", end=" ")
    ex.cancel_all_orders(sym)
    print("done")

# Verify
algo = ex.get_algo_orders()
print(f"\nRemaining algo orders: {len(algo)}")
if algo:
    # Cancel orphan algo orders not tied to active positions
    orphan_syms = set(o['symbol'] for o in algo) - symbols
    for sym in orphan_syms:
        print(f"Cancelling orphan {sym}...")
        ex.cancel_all_orders(sym)
    
    # Re-check
    algo2 = ex.get_algo_orders()
    print(f"After orphan cleanup: {len(algo2)} remaining")
