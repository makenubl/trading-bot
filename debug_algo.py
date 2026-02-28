#!/usr/bin/env python3
"""Debug: test algo orders API directly."""
import sys, os, json, hmac, hashlib, time, requests
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core.exchange import BinanceExchange

ex = BinanceExchange()

# Test the raw algo orders API
base_url = "https://fapi.binance.com"
timestamp = int(time.time() * 1000)
query_string = f"timestamp={timestamp}"
signature = hmac.new(ex.api_secret.encode(), query_string.encode(), hashlib.sha256).hexdigest()
headers = {'X-MBX-APIKEY': ex.api_key}
url = f"{base_url}/fapi/v1/openAlgoOrders?{query_string}&signature={signature}"

print(f"URL: {url[:80]}...")
response = requests.get(url, headers=headers, timeout=10)
print(f"Status: {response.status_code}")
print(f"Response: {json.dumps(response.json(), indent=2)[:2000]}")

# Also try the v2 endpoint
print("\n=== Try /fapi/v1/algo/openOrders ===")
timestamp = int(time.time() * 1000)
query_string = f"timestamp={timestamp}"
signature = hmac.new(ex.api_secret.encode(), query_string.encode(), hashlib.sha256).hexdigest()
url2 = f"{base_url}/fapi/v1/algo/openOrders?{query_string}&signature={signature}"
response2 = requests.get(url2, headers=headers, timeout=10)
print(f"Status: {response2.status_code}")
print(f"Response: {json.dumps(response2.json(), indent=2)[:2000]}")

# Try the wrapper
print("\n=== get_algo_orders() wrapper ===")
algo = ex.get_algo_orders()
print(f"  Found: {len(algo)} algo orders")
for o in algo:
    print(f"  {o}")

# Also try get_open_orders wrapper with include_algo
print("\n=== get_open_orders(include_algo=True) for EGLDUSDT ===")
orders = ex.get_open_orders('EGLDUSDT', include_algo=True)
print(f"  Found: {len(orders)} orders")
for o in orders:
    print(f"  type={o.get('type')} stop={o.get('stopPrice')} status={o.get('status')}")
