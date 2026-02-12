"""Test order placement and persistence on Binance (bot NOT running)"""
from binance.client import Client
from config.settings import BINANCE_API_KEY, BINANCE_API_SECRET
import time

c = Client(BINANCE_API_KEY, BINANCE_API_SECRET)
c.FUTURES_URL = 'https://fapi.binance.com/fapi'

# Sync time
server_time = c.get_server_time()
local_time = int(time.time() * 1000)
c.timestamp_offset = server_time['serverTime'] - local_time
print(f"Timestamp offset: {c.timestamp_offset}ms")

# Check current positions first
positions = c.futures_position_information()
print("\n=== OPEN POSITIONS ===")
for p in positions:
    amt = float(p['positionAmt'])
    if amt != 0:
        sym = p['symbol']
        entry = p['entryPrice']
        pnl = p['unRealizedProfit']
        print(f"  {sym} | amt={amt} | entry={entry} | PnL={pnl}")

# Check existing orders
orders = c.futures_get_open_orders()
print(f"\n=== EXISTING ORDERS ({len(orders)}) ===")
for o in orders:
    print(f"  {o['symbol']} | {o['type']} | {o['side']} | stop={o.get('stopPrice','N/A')} | qty={o.get('origQty','N/A')}")

# Place a test SL for TRUMPUSDT (which we know has a position)
print("\n--- Placing test SL for TRUMPUSDT ---")
try:
    result = c.futures_create_order(
        symbol='TRUMPUSDT',
        side='SELL',
        type='STOP_MARKET',
        quantity=1.51,
        stopPrice='3.20',
        reduceOnly=True,
        workingType='MARK_PRICE'
    )
    print(f"  Order placed! orderId={result.get('orderId')}, status={result.get('status')}")
    print(f"  Full response: {result}")
except Exception as e:
    print(f"  FAILED: {e}")

# Wait 3 seconds and check again
print("\n--- Waiting 3 seconds ---")
time.sleep(3)
orders = c.futures_get_open_orders()
print(f"\n=== ORDERS AFTER 3s ({len(orders)}) ===")
for o in orders:
    print(f"  {o['symbol']} | {o['type']} | {o['side']} | stop={o.get('stopPrice','N/A')} | qty={o.get('origQty','N/A')} | status={o.get('status')}")

# Wait 10 more seconds
print("\n--- Waiting 10 more seconds ---")
time.sleep(10)
orders = c.futures_get_open_orders()
print(f"\n=== ORDERS AFTER 13s ({len(orders)}) ===")
for o in orders:
    print(f"  {o['symbol']} | {o['type']} | {o['side']} | stop={o.get('stopPrice','N/A')} | qty={o.get('origQty','N/A')} | status={o.get('status')}")
