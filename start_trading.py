#!/usr/bin/env python3
"""Smart Trading Starter - Auto-selects strategy based on account balance"""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import argparse
from core.exchange import BinanceExchange
from strategies.capital_adaptive import CapitalAdaptiveStrategy, get_strategy_for_capital


def print_banner():
    print("""
╔═══════════════════════════════════════════════════════════════╗
║           CAPITAL-ADAPTIVE TRADING BOT                       ║
║   Automatically adjusts strategy based on your account size   ║
╚═══════════════════════════════════════════════════════════════╝
""")


def get_account_balance():
    try:
        exchange = BinanceExchange()
        account = exchange.client.futures_account()
        balance = float(account.get('totalWalletBalance', 0))
        available = float(account.get('availableBalance', 0))
        return balance, available
    except Exception as e:
        print(f"Error getting balance: {e}")
        return None, None


def display_tier_info(tier_name, config):
    lev = config.get('leverage', 1)
    pos = config.get('position_size_pct', 0.1) * 100
    sl = config.get('stop_loss_pct', 0.02) * 100
    tp = config.get('take_profit_pct', 0.04) * 100
    style = config.get('description', 'Unknown')
    
    print(f"""
┌─────────────────────────────────────────────────────────────────┐
│  SELECTED TIER: {tier_name.upper():<47} │
├─────────────────────────────────────────────────────────────────┤
│  Leverage:      {lev}x                                              │
│  Position Size: {pos:.0f}%                                             │
│  Stop Loss:     {sl:.1f}%                                            │
│  Take Profit:   {tp:.1f}%                                           │
│  Style:         {style:<47}│
└─────────────────────────────────────────────────────────────────┘
""")


def calculate_projections(capital, tier_name):
    daily_returns = {
        'micro': 0.10, 'small': 0.018, 'medium': 0.0038,
        'large': 0.00068, 'institutional': 0.00011
    }
    
    daily_return = daily_returns.get(tier_name, 0.001)
    monthly = capital * (1 + daily_return) ** 30 - capital
    quarterly = capital * (1 + daily_return) ** 90 - capital
    yearly = capital * (1 + daily_return) ** 365 - capital
    months_to_double = 70 / (daily_return * 100) / 30 if daily_return > 0 else float('inf')
    
    print(f"""
📊 PROFIT PROJECTIONS (based on backtest)
──────────────────────────────────────────────────
  Starting Capital:  ${capital:,.2f}
  
  30-Day Projection: ${monthly:>+12,.2f} ({monthly/capital*100:+.1f}%)
  90-Day Projection: ${quarterly:>+12,.2f} ({quarterly/capital*100:+.1f}%)
  1-Year Projection: ${yearly:>+12,.2f} ({yearly/capital*100:+.1f}%)
  
  Time to Double:    ~{months_to_double:.1f} months
""")
    
    if tier_name in ['micro', 'small']:
        print("""
⚠️  HIGH RISK WARNING:
  • High leverage = High liquidation risk
  • Could lose 50-100% in bad market
  • Only use money you can afford to lose
""")


def show_all_tiers():
    print("""
╔═══════════════════════════════════════════════════════════════════════════════╗
║                        CAPITAL TIER COMPARISON                                ║
╠════════════╦═══════════════╦══════════╦══════════╦══════════╦════════════════╣
║ Tier       ║ Capital Range ║ Leverage ║ Position ║ Max DD   ║ Est. Monthly   ║
╠════════════╬═══════════════╬══════════╬══════════╬══════════╬════════════════╣
║ MICRO      ║ $5 - $100     ║   10x    ║   30%    ║  ~50%    ║  +100-500%     ║
║ SMALL      ║ $100 - $1K    ║    5x    ║   20%    ║  ~25%    ║  +30-100%      ║
║ MEDIUM     ║ $1K - $10K    ║    3x    ║   10%    ║  ~10%    ║  +10-30%       ║
║ LARGE      ║ $10K - $100K  ║    2x    ║    5%    ║   ~5%    ║  +2-5%         ║
║ INSTIT.    ║ $100K+        ║    1x    ║    2%    ║   ~2%    ║  +0.3-1%       ║
╚════════════╩═══════════════╩══════════╩══════════╩══════════╩════════════════╝
""")


def main():
    parser = argparse.ArgumentParser(description='Smart Trading Bot')
    parser.add_argument('--mode', choices=['live', 'paper', 'info'], default='info')
    parser.add_argument('--capital', type=float, default=None)
    args = parser.parse_args()
    
    print_banner()
    show_all_tiers()
    
    if args.capital:
        balance = args.capital
        print(f"💰 Using capital: ${balance:,.2f}")
    else:
        balance, available = get_account_balance()
        if balance is None:
            print("Could not get balance. Use --capital to specify.")
            return
        print(f"💰 Account: ${balance:,.2f} (Available: ${available:,.2f})")
    
    strategy = CapitalAdaptiveStrategy(balance)
    display_tier_info(strategy.tier, strategy.config)
    calculate_projections(balance, strategy.tier)
    
    if args.mode == 'info':
        print("""
📋 NEXT STEPS:
  • Paper trading:  python3 start_trading.py --mode paper
  • Live trading:   python3 start_trading.py --mode live
  • Dashboard:      python3 dashboard_v3.py
""")
    elif args.mode == 'paper':
        print(f"\n🎮 Starting PAPER TRADING with ${balance:,.2f}...")
        from paper_trader import PaperTradingRunner
        runner = PaperTradingRunner(initial_capital=balance)
        try:
            runner.run(interval_minutes=5)
        except KeyboardInterrupt:
            print("\n⏹️ Paper trading stopped")
    elif args.mode == 'live':
        confirm = input(f"\n⚠️ LIVE TRADE ${balance:,.2f}? Type 'YES': ")
        if confirm.strip() != 'YES':
            print("❌ Cancelled")
            return
        print("✅ Starting live trading...")
        from main_v3 import TradingBot
        bot = TradingBot()
        bot.run()


if __name__ == '__main__':
    main()
