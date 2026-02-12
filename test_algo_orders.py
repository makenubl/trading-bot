"""Test algo orders endpoint with proper timestamp"""
import hmac, hashlib, requests, time
from config.settings import BINANCE_API_KEY, BINANCE_API_SECRET
from binance.client import Client

# Get proper timestamp offset
c = Client(BINANCE_API_KEY, BINANCE_API_SECRET)
server_time = c.get_server_time()
local_time = int(time.time() * 1000)
offset = server_time['serverTime'] - local_time
print(f"Timestamp offset: {offset}ms")

# Query algo orders with correct timestamp
base_url = "https://fapi.binance.com"
timestamp = int(time.time() * 1000) + offset
query_string = f"timestamp={timestamp}"
signature = hmac.new(BINANCE_API_SECRET.encode(), query_string.encode(), hashlib.sha256).hexdigest()
headers = {'X-MBX-APIKEY': BINANCE_API_KEY}
url = f"{base_url}/fapi/v1/openAlgoOrders?{query_string}&signature={signature}"

print(f"\nQuerying: {url[:80]}...")
response = requests.get(url, headers=headers, timeout=10)
print(f"Status: {response.status_code}")
data = response.json()
print(f"Response type: {type(data)}")
print(f"Response: {data}")

# If it's a dict with 'orders' key
if isinstance(data, dict) and 'orders' in data:
    orders = data['orders']
    print(f"\n=== ALGO ORDERS ({len(orders)}) ===")
    for o in orders:
        print(f"  {o.get('symbol')} | {o.get('orderType')} | {o.get('side')} | trigger={o.get('triggerPrice')} | qty={o.get('quantity')} | status={o.get('algoStatus')}")
elif isinstance(data, list):
    print(f"\n=== ALGO ORDERS ({len(data)}) ===")
    for o in data:
        print(f"  {o.get('symbol')} | {o.get('orderType')} | {o.get('side')} | trigger={o.get('triggerPrice')} | qty={o.get('quantity')} | status={o.get('algoStatus')}")
