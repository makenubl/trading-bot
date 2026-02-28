#!/usr/bin/env python3
"""Quick script to check open positions and recent trades."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.exchange import BinanceExchange
from datetime import datetime, timezone

ex = BinanceExchange()

# ── Open Positions ──────────────────────────────────────────────
positions = ex.client.futures_position_information()
open_pos = [p for p in positions if float(p.get('positionAmt', 0)) != 0]
print(f'=== OPEN POSITIONS ({len(open_pos)}) ===')
for p in open_pos:
    sym = p['symbol']
    amt = float(p['positionAmt'])
    entry = float(p['entryPrice'])
    mark = float(p['markPrice'])
    pnl = float(p['unRealizedProfit'])
    lev = p.get('leverage', '?')
    side = 'LONG' if amt > 0 else 'SHORT'
    notional = abs(amt) * entry
    pnl_pct = (pnl / notional) * 100 if notional > 0 else 0
    print(f'  {sym:15s} {side:5s} qty={amt:>12.4f} entry={entry:>12.4f} mark={mark:>12.4f} PnL={pnl:>+9.4f} USDT ({pnl_pct:>+6.2f}%) lev={lev}x notional=${notional:.2f}')

total_pnl = sum(float(p['unRealizedProfit']) for p in open_pos)
print(f'\nTotal Unrealized PnL: {total_pnl:+.4f} USDT')

# ── Account Summary ─────────────────────────────────────────────
acc = ex.client.futures_account()
wallet = float(acc['totalWalletBalance'])
margin = float(acc['totalMarginBalance'])
avail = float(acc['availableBalance'])
upnl = float(acc['totalUnrealizedProfit'])
print(f'\nWallet Balance:    {wallet:.4f} USDT')
print(f'Margin Balance:    {margin:.4f} USDT')
print(f'Available Balance: {avail:.4f} USDT')
print(f'Total Unreal PnL:  {upnl:+.4f} USDT')

# ── Recent Trades (last 50) ─────────────────────────────────────
trades = ex.client.futures_account_trades(limit=50)
today = datetime.now(timezone.utc).date()
today_trades = [t for t in trades if datetime.fromtimestamp(t['time']/1000, tz=timezone.utc).date() == today]
print(f'\n=== TODAY TRADES ({len(today_trades)}) ===')
realized_pnl = 0
for t in today_trades:
    sym = t['symbol']
    side = t['side']
    qty = float(t['qty'])
    price = float(t['price'])
    rpnl = float(t['realizedPnl'])
    commission = float(t['commission'])
    ts = datetime.fromtimestamp(t['time']/1000, tz=timezone.utc).strftime('%H:%M:%S')
    realized_pnl += rpnl
    if rpnl != 0:
        print(f'  {ts} {sym:15s} {side:5s} qty={qty:>10.4f} price={price:>10.4f} PnL={rpnl:>+8.4f} fee={commission:.4f}')

print(f'\nToday Realized PnL: {realized_pnl:+.4f} USDT')

# ── Open Orders ──────────────────────────────────────────────────
orders = ex.client.futures_get_open_orders()
print(f'\n=== OPEN ORDERS ({len(orders)}) ===')
for o in orders:
    sym = o['symbol']
    side = o['side']
    otype = o['type']
    price = float(o['price'])
    stop = float(o.get('stopPrice', 0))
    qty = float(o['origQty'])
    status = o['status']
    print(f'  {sym:15s} {side:5s} {otype:20s} qty={qty:>10.4f} price={price:>10.4f} stop={stop:>10.4f} {status}')

# ── Check what direction the bot is trading ──────────────────────
print('\n=== DIRECTION ANALYSIS ===')
longs = [p for p in open_pos if float(p['positionAmt']) > 0]
shorts = [p for p in open_pos if float(p['positionAmt']) < 0]
print(f'  Long positions:  {len(longs)}')
print(f'  Short positions: {len(shorts)}')
for p in open_pos:
    sym = p['symbol']
    amt = float(p['positionAmt'])
    entry = float(p['entryPrice'])
    mark = float(p['markPrice'])
    side = 'LONG' if amt > 0 else 'SHORT'
    if side == 'SHORT':
        move = ((entry - mark) / entry) * 100
        print(f'  {sym:15s} SHORT: entry={entry:.4f} mark={mark:.4f} price moved {move:+.2f}% (positive=profit)')
    else:
        move = ((mark - entry) / entry) * 100
        print(f'  {sym:15s} LONG:  entry={entry:.4f} mark={mark:.4f} price moved {move:+.2f}% (positive=profit)')
