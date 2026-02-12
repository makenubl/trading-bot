"""Quick check for open positions and dashboard API data"""
from core.exchange import BinanceExchange

ex = BinanceExchange()
pos = ex.get_positions()
open_pos = [p for p in pos if float(p.get('positionAmt', 0)) != 0]
print(f"Open positions: {len(open_pos)}")
for p in open_pos:
    sym = p['symbol']
    amt = p['positionAmt']
    entry = p['entryPrice']
    pnl = p['unRealizedProfit']
    mark = p.get('markPrice', '?')
    lev = p.get('leverage', '?')
    print(f"  {sym}: amt={amt} entry={entry} mark={mark} pnl={pnl} lev={lev}x")

if not open_pos:
    print("  No open positions found on Binance!")

# Also check risk state for trade history
import json, os
risk_file = os.path.join('data', 'risk_state.json')
if os.path.exists(risk_file):
    with open(risk_file) as f:
        state = json.load(f)
    trades = state.get('trade_history', [])
    print(f"\nTrade history: {len(trades)} trades")
    for t in trades[-5:]:
        print(f"  {t.get('symbol')} {t.get('side')} pnl={t.get('pnl')} closed={t.get('closed_at','open')}")
else:
    print(f"\nNo risk_state.json found at {risk_file}")
