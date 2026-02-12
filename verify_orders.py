"""Quick script to check all open orders and positions on Binance"""
from binance.client import Client
from config.settings import BINANCE_API_KEY, BINANCE_API_SECRET

c = Client(BINANCE_API_KEY, BINANCE_API_SECRET)
c.FUTURES_URL = 'https://fapi.binance.com/fapi'
c.timestamp_offset = -92328

# Get all open orders
orders = c.futures_get_open_orders()
print(f"=== ALL OPEN FUTURES ORDERS ({len(orders)} total) ===")
for o in orders:
    sym = o['symbol']
    typ = o['type']
    side = o['side']
    stop = o.get('stopPrice', 'N/A')
    qty = o.get('origQty', 'N/A')
    ro = o.get('reduceOnly', 'N/A')
    cp = o.get('closePosition', 'N/A')
    print(f"  {sym} | {typ} | {side} | stop={stop} | qty={qty} | reduceOnly={ro} | closePos={cp}")

# Get positions
positions = c.futures_position_information()
print()
print("=== OPEN POSITIONS ===")
for p in positions:
    amt = float(p['positionAmt'])
    if amt != 0:
        sym = p['symbol']
        entry = p['entryPrice']
        pnl = p['unRealizedProfit']
        print(f"  {sym} | amt={amt} | entry={entry} | PnL={pnl}")
