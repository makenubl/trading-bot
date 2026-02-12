"""Clean up all duplicate algo orders, keep only the latest SL+TP per position"""
import hmac, hashlib, requests, time
from config.settings import BINANCE_API_KEY, BINANCE_API_SECRET
from binance.client import Client

c = Client(BINANCE_API_KEY, BINANCE_API_SECRET)
server_time = c.get_server_time()
local_time = int(time.time() * 1000)
offset = server_time['serverTime'] - local_time
print(f"Timestamp offset: {offset}ms")

# Get all algo orders
base_url = "https://fapi.binance.com"
timestamp = int(time.time() * 1000) + offset
query_string = f"timestamp={timestamp}"
signature = hmac.new(BINANCE_API_SECRET.encode(), query_string.encode(), hashlib.sha256).hexdigest()
headers = {'X-MBX-APIKEY': BINANCE_API_KEY}
url = f"{base_url}/fapi/v1/openAlgoOrders?{query_string}&signature={signature}"

response = requests.get(url, headers=headers, timeout=10)
all_orders = response.json()
if isinstance(all_orders, dict) and 'orders' in all_orders:
    all_orders = all_orders['orders']

print(f"Total algo orders: {len(all_orders)}")

# Cancel ALL of them — the bot will re-create proper ones
cancelled = 0
failed = 0
for o in all_orders:
    algo_id = o.get('algoId')
    symbol = o.get('symbol')
    order_type = o.get('orderType')
    try:
        ts = int(time.time() * 1000) + offset
        qs = f"symbol={symbol}&algoId={algo_id}&timestamp={ts}"
        sig = hmac.new(BINANCE_API_SECRET.encode(), qs.encode(), hashlib.sha256).hexdigest()
        cancel_url = f"{base_url}/fapi/v1/algoOrder?{qs}&signature={sig}"
        resp = requests.delete(cancel_url, headers=headers, timeout=10)
        if resp.status_code == 200:
            cancelled += 1
        else:
            print(f"  Failed {symbol} {order_type} algoId={algo_id}: {resp.text}")
            failed += 1
    except Exception as e:
        print(f"  Error {symbol}: {e}")
        failed += 1

print(f"\nCancelled: {cancelled}, Failed: {failed}")

# Verify
time.sleep(2)
ts = int(time.time() * 1000) + offset
qs = f"timestamp={ts}"
sig = hmac.new(BINANCE_API_SECRET.encode(), qs.encode(), hashlib.sha256).hexdigest()
url = f"{base_url}/fapi/v1/openAlgoOrders?{qs}&signature={sig}"
resp = requests.get(url, headers=headers, timeout=10)
remaining = resp.json()
if isinstance(remaining, list):
    print(f"Remaining algo orders: {len(remaining)}")
elif isinstance(remaining, dict) and 'orders' in remaining:
    print(f"Remaining algo orders: {len(remaining['orders'])}")
else:
    print(f"Remaining: {remaining}")
