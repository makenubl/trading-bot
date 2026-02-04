#!/usr/bin/env python3
"""Production Trading Bot v3.0 - $1M Ready"""
import os
import sys
import argparse
from datetime import datetime

def print_banner():
    print("""
╔══════════════════════════════════════════════════════════════╗
║          🚀 TRADING BOT PRO v3.0 - PRODUCTION READY 🚀       ║
╠══════════════════════════════════════════════════════════════╣
║  Backtesting ✓  Paper Trading ✓  Risk Management ✓  Live ✓   ║
╚══════════════════════════════════════════════════════════════╝
    """)

def cmd_status():
    """Show system status"""
    from core.exchange import BinanceExchange as Exchange
    from risk.advanced_risk import AdvancedRiskManager
    from core.paper_trading import PaperTradingEngine
    
    print("\n📊 SYSTEM STATUS")
    print("=" * 50)
    
    # Exchange connection
    try:
        exchange = Exchange()
        balance = exchange.get_usdt_balance()
        print(f"✅ Exchange Connected: ${balance:.2f} USDT")
    except Exception as e:
        print(f"❌ Exchange Error: {e}")
    
    # Risk manager
    try:
        risk = AdvancedRiskManager()
        print(risk.get_risk_report())
    except Exception as e:
        print(f"⚠️  Risk Manager: {e}")
    
    # Paper trading
    try:
        paper = PaperTradingEngine()
        summary = paper.get_account_summary()
        print(f"\n📝 Paper Trading: ${summary['equity']:,.2f} equity")
    except Exception as e:
        print(f"⚠️  Paper Trading: {e}")

def cmd_backtest(args):
    """Run backtesting"""
    from backtesting.data_loader import HistoricalDataLoader
    from backtesting.engine import BacktestEngine
    from strategies.advanced import MomentumStrategy, MeanReversionStrategy, BreakoutStrategy
    from datetime import timedelta
    
    symbols = [s.strip().upper() for s in args.symbols.split(',')]
    end_date = args.end or datetime.now().strftime('%Y-%m-%d')
    start_date = args.start or (datetime.now() - timedelta(days=90)).strftime('%Y-%m-%d')
    
    print(f"\n🔬 BACKTESTING")
    print("=" * 50)
    print(f"Symbols: {symbols}")
    print(f"Period: {start_date} to {end_date}")
    print(f"Capital: ${args.capital:,.2f}")
    print(f"Strategy: {args.strategy}")
    print("=" * 50)
    
    loader = HistoricalDataLoader()
    print("\n📊 Loading data...")
    all_data = {}
    for symbol in symbols:
        df = loader.load_ohlcv(symbol, '1h', start_date, end_date)
        if df is not None and len(df) > 100:
            all_data[symbol] = df
    
    if not all_data:
        print("❌ No data loaded")
        return
    
    strategies = {
        'momentum': MomentumStrategy(),
        'mean_reversion': MeanReversionStrategy(),
        'breakout': BreakoutStrategy()
    }
    strategy = strategies.get(args.strategy, MomentumStrategy())
    
    engine = BacktestEngine(initial_capital=args.capital)
    results = engine.run(all_data, strategy)
    print(engine.get_summary())

def cmd_paper(args):
    """Start paper trading"""
    from core.paper_trading import PaperTradingEngine
    
    paper = PaperTradingEngine(initial_balance=args.capital)
    summary = paper.get_account_summary()
    
    print("\n📝 PAPER TRADING MODE")
    print("=" * 50)
    print(f"Balance: ${summary['balance']:,.2f}")
    print(f"Equity: ${summary['equity']:,.2f}")
    print(f"Open Positions: {summary['open_positions']}")
    print(f"Total Trades: {summary['total_trades']}")

def cmd_dashboard(args):
    """Start web dashboard"""
    print("\n🌐 Starting Dashboard...")
    try:
        from dashboard_v3 import run_dashboard
        run_dashboard(port=args.port)
    except ImportError:
        from dashboard import run_dashboard
        run_dashboard(port=args.port)

def main():
    print_banner()
    
    parser = argparse.ArgumentParser(description='Trading Bot Pro v3.0')
    subparsers = parser.add_subparsers(dest='command', help='Commands')
    
    # Status command
    subparsers.add_parser('status', help='Show system status')
    
    # Backtest command
    bt_parser = subparsers.add_parser('backtest', help='Run backtesting')
    bt_parser.add_argument('--symbols', default='BTCUSDT,ETHUSDT', help='Symbols')
    bt_parser.add_argument('--start', help='Start date (YYYY-MM-DD)')
    bt_parser.add_argument('--end', help='End date (YYYY-MM-DD)')
    bt_parser.add_argument('--capital', type=float, default=10000, help='Initial capital')
    bt_parser.add_argument('--strategy', default='momentum', choices=['momentum', 'mean_reversion', 'breakout'])
    
    # Paper trading command
    paper_parser = subparsers.add_parser('paper', help='Paper trading mode')
    paper_parser.add_argument('--capital', type=float, default=10000, help='Initial capital')
    
    # Dashboard command
    dash_parser = subparsers.add_parser('dashboard', help='Start web dashboard')
    dash_parser.add_argument('--port', type=int, default=8080, help='Port number')
    
    args = parser.parse_args()
    
    if args.command == 'status':
        cmd_status()
    elif args.command == 'backtest':
        cmd_backtest(args)
    elif args.command == 'paper':
        cmd_paper(args)
    elif args.command == 'dashboard':
        cmd_dashboard(args)
    else:
        parser.print_help()

if __name__ == '__main__':
    main()
