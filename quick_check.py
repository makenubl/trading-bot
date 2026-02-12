"""Quick check of balance and recent trades"""
import os, sys
os.environ['PYTHONIOENCODING'] = 'utf-8'
os.environ['PYTHONUTF8'] = '1'

from core.exchange import BinanceExchange
from datetime import datetime

ex = BinanceExchange()
balance = ex.get_total_balance()
positions = ex.get_positions()

print(f"Current Balance: ${balance:.4f}")
print(f"Open positions: {len(positions)}")

for p in positions:
    print(f"  {p['symbol']} {p['side']} size={p['size']} entry=${p['entry_price']} pnl=${p['unrealized_pnl']:.4f}")

# Recent trades
trades = ex.client.futures_account_trades(limit=20)
print(f"\nRecent trades ({len(trades)}):")
for t in trades[-15:]:
    ts = datetime.fromtimestamp(t['time']/1000).strftime('%H:%M:%S')
    pnl = float(t['realizedPnl'])
    if pnl != 0:
        print(f"  {ts} | {t['symbol']:15s} {t['side']:4s} qty={t['qty']:>10s} @ {t['price']:>10s} | PnL: ${pnl:+.4f}")
