#!/usr/bin/env python3
"""Check today's ROI from Binance Futures trades"""
import os
from dotenv import load_dotenv
from binance.client import Client
from datetime import datetime, timezone

load_dotenv()

api_key = os.getenv('BINANCE_API_KEY')
api_secret = os.getenv('BINANCE_API_SECRET')

client = Client(api_key, api_secret)

# Get today's start timestamp (UTC)
today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
today_start_ms = int(today_start.timestamp() * 1000)

print("=" * 80)
print(f"TODAY'S TRADING PERFORMANCE - {today_start.strftime('%Y-%m-%d')}")
print("=" * 80)

# Get all trades since today start
trades = client.futures_account_trades(startTime=today_start_ms)

total_pnl = 0.0
winning_trades = 0
losing_trades = 0
trade_count = 0
pnl_by_symbol = {}

for t in trades:
    pnl = float(t['realizedPnl'])
    if pnl != 0:  # Only count trades with realized PnL (closed positions)
        total_pnl += pnl
        trade_count += 1
        symbol = t['symbol']
        
        if symbol not in pnl_by_symbol:
            pnl_by_symbol[symbol] = {'pnl': 0.0, 'wins': 0, 'losses': 0}
        
        pnl_by_symbol[symbol]['pnl'] += pnl
        if pnl > 0:
            winning_trades += 1
            pnl_by_symbol[symbol]['wins'] += 1
        else:
            losing_trades += 1
            pnl_by_symbol[symbol]['losses'] += 1

# Get account balance
account = client.futures_account_balance()
usdt_balance = 0.0
for asset in account:
    if asset['asset'] == 'USDT':
        usdt_balance = float(asset['balance'])
        available = float(asset['availableBalance'])

# Calculate ROI
# ROI = (Today's PnL / Starting Balance) * 100
# Starting balance = current - today's PnL
starting_balance = usdt_balance - total_pnl
roi = (total_pnl / starting_balance * 100) if starting_balance > 0 else 0

print(f"\n📊 SUMMARY:")
print(f"   Trades closed today: {trade_count}")
print(f"   Winning trades: {winning_trades}")
print(f"   Losing trades: {losing_trades}")
if trade_count > 0:
    print(f"   Win Rate: {winning_trades/trade_count*100:.1f}%")

print(f"\n💰 PnL:")
pnl_str = f"+${total_pnl:.2f}" if total_pnl >= 0 else f"-${abs(total_pnl):.2f}"
print(f"   Today's Realized PnL: {pnl_str}")
print(f"   Starting Balance (est): ${starting_balance:.2f}")
print(f"   Current Balance: ${usdt_balance:.2f}")
print(f"   Available Balance: ${available:.2f}")

roi_str = f"+{roi:.2f}%" if roi >= 0 else f"{roi:.2f}%"
print(f"\n📈 TODAY'S ROI: {roi_str}")

# Get open positions (unrealized PnL)
positions = client.futures_position_information()
open_positions = [p for p in positions if float(p['positionAmt']) != 0]
total_upnl = 0.0

if open_positions:
    print(f"\n📍 OPEN POSITIONS ({len(open_positions)}):")
    for p in open_positions:
        amt = float(p['positionAmt'])
        upnl = float(p['unRealizedProfit'])
        total_upnl += upnl
        side = "LONG" if amt > 0 else "SHORT"
        entry = float(p['entryPrice'])
        mark = float(p['markPrice'])
        pnl_pct = ((mark - entry) / entry * 100) if side == "LONG" else ((entry - mark) / entry * 100)
        upnl_str = f"+${upnl:.4f}" if upnl >= 0 else f"-${abs(upnl):.4f}"
        print(f"   {p['symbol']:15} | {side:5} | Entry: {entry:.6f} | Mark: {mark:.6f} | {pnl_pct:+.2f}% | uPnL: {upnl_str}")
    
    total_upnl_str = f"+${total_upnl:.2f}" if total_upnl >= 0 else f"-${abs(total_upnl):.2f}"
    print(f"\n   Total Unrealized PnL: {total_upnl_str}")
    
    # Combined ROI
    combined_pnl = total_pnl + total_upnl
    combined_roi = (combined_pnl / starting_balance * 100) if starting_balance > 0 else 0
    combined_roi_str = f"+{combined_roi:.2f}%" if combined_roi >= 0 else f"{combined_roi:.2f}%"
    combined_pnl_str = f"+${combined_pnl:.2f}" if combined_pnl >= 0 else f"-${abs(combined_pnl):.2f}"
    print(f"\n📊 COMBINED (Realized + Unrealized):")
    print(f"   Total PnL: {combined_pnl_str}")
    print(f"   Combined ROI: {combined_roi_str}")
else:
    print("\n📍 No open positions")

# Show breakdown by symbol (top performers/worst)
if pnl_by_symbol:
    print(f"\n📋 PnL BY SYMBOL:")
    sorted_symbols = sorted(pnl_by_symbol.items(), key=lambda x: x[1]['pnl'], reverse=True)
    for symbol, data in sorted_symbols[:5]:  # Top 5
        pnl_str = f"+${data['pnl']:.2f}" if data['pnl'] >= 0 else f"-${abs(data['pnl']):.2f}"
        print(f"   {symbol:15} | {pnl_str:>10} | W:{data['wins']} L:{data['losses']}")
    if len(sorted_symbols) > 10:
        print("   ...")
    for symbol, data in sorted_symbols[-3:]:  # Worst 3
        if symbol not in [s[0] for s in sorted_symbols[:5]]:
            pnl_str = f"+${data['pnl']:.2f}" if data['pnl'] >= 0 else f"-${abs(data['pnl']):.2f}"
            print(f"   {symbol:15} | {pnl_str:>10} | W:{data['wins']} L:{data['losses']}")

print("\n" + "=" * 80)
