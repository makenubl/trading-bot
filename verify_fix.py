#!/usr/bin/env python3
"""Verify the algo order fix works end-to-end."""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core.exchange import BinanceExchange

ex = BinanceExchange()

# 1. Cancel all existing algo orders on all symbols with positions
print("=== 1. Get positions ===")
positions = ex.get_positions()
for p in positions:
    sym = p['symbol']
    print(f"  {sym}: {p['side']} {p['size']} @ {p['entry_price']}")

# 2. Test algo order detection
print("\n=== 2. Test get_algo_orders() with fixed timestamp ===")
algo = ex.get_algo_orders()
print(f"  Total algo orders: {len(algo)}")
for o in algo:
    print(f"  {o['symbol']} {o['type']} stop={o['stopPrice']} status={o['status']}")

# 3. Cancel all orders (regular + algo) for each position
print("\n=== 3. Cancel all orders ===")
for p in positions:
    sym = p['symbol']
    ex.cancel_all_orders(sym)
    print(f"  {sym}: cancelled")

# 4. Verify clean slate
print("\n=== 4. Verify clean ===")
algo2 = ex.get_algo_orders()
print(f"  Algo orders remaining: {len(algo2)}")

# 5. Place a test SL on first symbol and verify it's detected
if positions:
    test_sym = positions[0]['symbol']
    test_pos = positions[0]
    size = test_pos['size']
    entry = test_pos['entry_price']
    side = test_pos['side']
    
    if side == 'SHORT':
        sl_price = ex.round_price(test_sym, entry * 1.02)
        close_side = 'BUY'
    else:
        sl_price = ex.round_price(test_sym, entry * 0.98)
        close_side = 'SELL'
    
    print(f"\n=== 5. Place SL for {test_sym} @ {sl_price} ===")
    try:
        result = ex.place_stop_loss(test_sym, close_side, size, sl_price)
        print(f"  Result keys: {list(result.keys()) if result else 'None'}")
        if result:
            print(f"  algoId: {result.get('algoId', 'N/A')}")
            print(f"  orderId: {result.get('orderId', 'N/A')}")
    except Exception as e:
        print(f"  Error: {e}")
    
    # 6. Detect the order we just placed
    print(f"\n=== 6. Detect orders for {test_sym} ===")
    import time
    time.sleep(1)
    
    regular = ex.client.futures_get_open_orders(symbol=test_sym)
    print(f"  Regular orders: {len(regular)}")
    
    algo3 = ex.get_algo_orders(symbol=test_sym)
    print(f"  Algo orders: {len(algo3)}")
    for o in algo3:
        print(f"    {o['type']} stop={o['stopPrice']} status={o['status']}")
    
    all_orders = ex.get_open_orders(test_sym)
    print(f"  Total (wrapper): {len(all_orders)}")
    has_sl = any(o['type'] in ['STOP_MARKET', 'STOP'] for o in all_orders)
    print(f"  has_sl: {has_sl}")
    
    # 7. Cancel the test SL
    print(f"\n=== 7. Cleanup: cancel test SL ===")
    ex.cancel_all_orders(test_sym)
    remaining = ex.get_open_orders(test_sym)
    print(f"  Remaining: {len(remaining)}")

print("\n=== DONE ===")
