"""Check funding rates for all pairs"""
from core.exchange import BinanceExchange
from config import settings

ex = BinanceExchange()
pairs = ['SOLUSDT', 'DOGEUSDT', '1000BONKUSDT', '1000PEPEUSDT', 'XRPUSDT', 'HYPEUSDT', 'ZECUSDT']
print(f"FUNDING_SKIP_SHORTS_ENABLED:   {settings.FUNDING_SKIP_SHORTS_ENABLED}")
print(f"FUNDING_SKIP_SHORTS_THRESHOLD: {settings.FUNDING_SKIP_SHORTS_THRESHOLD} ({settings.FUNDING_SKIP_SHORTS_THRESHOLD*100:.4f}%)")
print()
for p in pairs:
    try:
        f = ex.get_funding_rate(p)
        rate = f['current_rate']
        below = rate < settings.FUNDING_SKIP_SHORTS_THRESHOLD
        status = "BLOCKED" if below else "OK"
        print(f"  {p:18s}  funding={rate*100:+.4f}%  {status}")
    except Exception as e:
        print(f"  {p:18s}  ERROR: {e}")
