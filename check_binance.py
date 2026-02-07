#!/usr/bin/env python3
"""Quick script to check recent Binance trades"""
import os
from dotenv import load_dotenv
from binance.client import Client
from datetime import datetime

load_dotenv()

api_key = os.getenv('BINANCE_API_KEY')
api_secret = os.getenv('BINANCE_API_SECRET')

client = Client(api_key, api_secret)

# Get recent futures trades
print("=" * 80)
print("RECENT BINANCE FUTURES TRADES")
print("=" * 80)

trades = client.futures_account_trades(limit=20)
for t in trades[-15:]:
    ts = datetime.fromtimestamp(t['time'] / 1000)
    pnl = float(t['realizedPnl'])
    pnl_str = f"+${pnl:.4f}" if pnl >= 0 else f"-${abs(pnl):.4f}"
    print(f"{ts} | {t['symbol']:15} | {t['side']:4} | Qty: {t['qty']:10} | Price: {t['price']:12} | PnL: {pnl_str}")

# Get account balance
account = client.futures_account_balance()
for asset in account:
    if asset['asset'] == 'USDT':
        print(f"\nUSDT Balance: ${float(asset['balance']):.2f}")
        print(f"Available: ${float(asset['availableBalance']):.2f}")

# Get open positions
positions = client.futures_position_information()
open_positions = [p for p in positions if float(p['positionAmt']) != 0]
if open_positions:
    print(f"\nOPEN POSITIONS ({len(open_positions)}):")
    for p in open_positions:
        amt = float(p['positionAmt'])
        upnl = float(p['unRealizedProfit'])
        side = "LONG" if amt > 0 else "SHORT"
        print(f"  {p['symbol']:15} | {side:5} | Qty: {abs(amt):10} | Entry: {p['entryPrice']:12} | uPnL: ${upnl:.4f}")
else:
    print("\nNo open positions")
