"""End-to-end test: place SL+TP, detect them, cancel them."""
import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core.exchange import BinanceExchange

ex = BinanceExchange()

# Pick first position
positions = ex.get_positions()
if not positions:
    print("No positions!"); exit()

p = positions[0]
sym = p['symbol']
entry = p['entry_price']
size = p['size']
side = p['side']
print(f"Testing with {sym}: {side} {size} @ {entry}")

if side == 'SHORT':
    sl_price = ex.round_price(sym, entry * 1.008)
    tp_price = ex.round_price(sym, entry * 0.985)
    close_side = 'BUY'
else:
    sl_price = ex.round_price(sym, entry * 0.992)
    tp_price = ex.round_price(sym, entry * 1.015)
    close_side = 'SELL'

# 1. Place SL
print(f"\n1. Placing SL @ {sl_price}...")
try:
    sl_result = ex.place_stop_loss(sym, close_side, size, sl_price)
    sl_id = sl_result.get('algoId') or sl_result.get('orderId')
    print(f"   SL placed: id={sl_id}")
except Exception as e:
    print(f"   SL error: {e}")
    sl_id = None

# 2. Place TP
print(f"2. Placing TP @ {tp_price}...")
try:
    tp_result = ex.place_take_profit(sym, close_side, size, tp_price)
    tp_id = tp_result.get('algoId') or tp_result.get('orderId')
    print(f"   TP placed: id={tp_id}")
except Exception as e:
    print(f"   TP error: {e}")
    tp_id = None

# 3. Wait a beat then check detection
time.sleep(1)
print(f"\n3. Detecting orders for {sym}...")
orders = ex.get_open_orders(sym)
print(f"   Total orders found: {len(orders)}")
has_sl = any(o['type'] in ['STOP_MARKET', 'STOP'] for o in orders)
has_tp = any(o['type'] in ['TAKE_PROFIT_MARKET', 'TAKE_PROFIT'] for o in orders)
print(f"   has_sl={has_sl}, has_tp={has_tp}")
for o in orders:
    print(f"   {o['type']} stop={o.get('stopPrice')} algo={o.get('isAlgoOrder', False)}")

# 4. This is what verify_and_fix_tpsl would see
if has_sl and has_tp:
    print("\n>>> SUCCESS: verify_and_fix_tpsl would detect both SL and TP!")
    print(">>> No more infinite loop of duplicate orders!")
else:
    print("\n>>> FAIL: Orders still not detected")

# 5. Cleanup
print(f"\n4. Cleanup: cancel all orders on {sym}...")
ex.cancel_all_orders(sym)
remaining = ex.get_open_orders(sym)
print(f"   Remaining: {len(remaining)}")
print("\nDONE")
