import json
from collections import defaultdict
from datetime import datetime

s = json.load(open('data/risk_state.json'))
trades = s.get('trade_history', [])

by_date = defaultdict(lambda: {'pnl': 0, 'count': 0, 'wins': 0, 'losses': 0})
total_pnl = 0
for t in trades:
    dt = t.get('opened_at', t.get('closed_at', ''))[:10]
    pnl = t.get('pnl', 0)
    by_date[dt]['pnl'] += pnl
    by_date[dt]['count'] += 1
    if pnl > 0:
        by_date[dt]['wins'] += 1
    else:
        by_date[dt]['losses'] += 1
    total_pnl += pnl

print('=== DAILY PNL BREAKDOWN ===')
for d in sorted(by_date.keys()):
    r = by_date[d]
    wr = r['wins'] / max(r['count'], 1) * 100
    print(f"  {d}: PnL=${r['pnl']:+.4f} | {r['count']} trades | {r['wins']}W/{r['losses']}L ({wr:.0f}% WR)")

cap = s['current_capital']
print(f"\n=== TOTALS (last {len(trades)} trades) ===")
print(f"Total PnL: ${total_pnl:+.4f}")
print(f"Current balance: ${cap:.2f}")
print(f"Starting capital: $200")
print(f"Total ROI: {(cap - 200) / 200 * 100:+.2f}%")

wins = sum(1 for t in trades if t.get('pnl', 0) > 0)
losses = len(trades) - wins
print(f"Win rate: {wins}/{len(trades)} = {wins/max(len(trades),1)*100:.1f}%")
avg_win = sum(t['pnl'] for t in trades if t['pnl'] > 0) / max(wins, 1)
avg_loss = sum(t['pnl'] for t in trades if t['pnl'] <= 0) / max(losses, 1)
print(f"Avg win: ${avg_win:+.4f} | Avg loss: ${avg_loss:+.4f}")
if avg_loss != 0:
    print(f"Profit factor: {abs(sum(t['pnl'] for t in trades if t['pnl']>0) / sum(t['pnl'] for t in trades if t['pnl']<=0)):.2f}")

dates = sorted(by_date.keys())
if len(dates) >= 2:
    d0 = datetime.strptime(dates[0], '%Y-%m-%d')
    d1 = datetime.strptime(dates[-1], '%Y-%m-%d')
    days = max((d1 - d0).days, 1)
    daily_avg = total_pnl / days
    monthly = daily_avg * 30
    print(f"\n=== MONTHLY PROJECTION ===")
    print(f"Days of data: {days}")
    print(f"Avg daily PnL: ${daily_avg:+.4f}")
    print(f"Projected monthly PnL: ${monthly:+.2f}")
    print(f"Projected monthly ROI (on $200 start): {monthly / 200 * 100:+.2f}%")
    print(f"Projected monthly ROI (on ${cap:.2f} current): {monthly / cap * 100:+.2f}%")
