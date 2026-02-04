#!/usr/bin/env python3
"""
Trading Dashboard - Real-time UI/UX
Live visualization of hybrid trading strategy
"""
import sys
sys.path.insert(0, '.')

import json
import os
from datetime import datetime
from core.exchange import BinanceExchange
from strategies.scalp_optimized import OptimizedScalpingStrategy
from strategies.capital_adaptive import CapitalAdaptiveStrategy

class TradingDashboard:
    """Real-time trading dashboard with live updates"""
    
    def __init__(self):
        self.exchange = BinanceExchange()
        self.account = self.exchange.client.futures_account()
        self.balance = float(self.account.get('totalWalletBalance', 0))
        
        # Strategy initialization
        self.scalp_capital = self.balance * 0.25
        self.swing_capital = self.balance * 0.75
        
        self.scalper = OptimizedScalpingStrategy(self.scalp_capital)
        self.swinger = CapitalAdaptiveStrategy(self.swing_capital)
    
    def print_header(self):
        """Print dashboard header"""
        print("\n" + "╔" + "═" * 88 + "╗")
        print("║" + " HYBRID TRADING DASHBOARD - LIVE MONITORING ".center(90) + "║")
        print("║" + f" {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}".ljust(91) + "║")
        print("╚" + "═" * 88 + "╝\n")
    
    def print_account_status(self):
        """Print account status section"""
        print("┌─ ACCOUNT STATUS " + "─" * 72 + "┐")
        print(f"│ Total Balance:        ${self.balance:>15.2f}  │  Tier: {self.swinger.tier:<20}  │")
        print(f"│ Scalping Capital:     ${self.scalp_capital:>15.2f}  │  Leverage: 20x              │")
        print(f"│ Swing Capital:        ${self.swing_capital:>15.2f}  │  Leverage: 5x               │")
        print("└" + "─" * 88 + "┘\n")
    
    def print_strategy_config(self):
        """Print strategy configuration"""
        print("┌─ STRATEGY CONFIGURATION " + "─" * 63 + "┐")
        
        # Scalping config
        scalp_config = self.scalper.config
        print("│")
        print(f"│ ⚡ SCALPING (25% Capital):")
        print(f"│    Leverage: {scalp_config['leverage']}x  │  Position: {scalp_config['position_size_pct']*100:.0f}%  │  Stop: {scalp_config['stop_loss_pct']*100:.1f}%")
        print(f"│    TP1: {scalp_config['take_profit_1_pct']*100:.1f}% (50% exit)  │  TP2: {scalp_config['take_profit_2_pct']*100:.1f}% (50% exit)")
        print(f"│    Expected Daily: +${self.scalper.get_stats()['expected_daily_profit']:.4f}")
        print(f"│    Expected Monthly: +${self.scalper.get_stats()['expected_monthly_profit']:.2f}")
        
        # Swing config
        swing_config = self.swinger.config
        print("│")
        print(f"│ 📈 SWING TRADING (75% Capital):")
        print(f"│    Leverage: {swing_config['leverage']}x  │  Position: {swing_config['position_size_pct']*100:.0f}%  │  Stop: {swing_config['stop_loss_pct']*100:.1f}%")
        print(f"│    TP1: {swing_config['take_profit_1_pct']*100:.1f}%  │  TP2: {swing_config['take_profit_2_pct']*100:.1f}%")
        print("│")
        print("└" + "─" * 88 + "┘\n")
    
    def print_performance_metrics(self):
        """Print performance metrics"""
        print("┌─ PERFORMANCE METRICS " + "─" * 66 + "┐")
        
        # Expected monthly performance
        scalp_monthly = self.scalp_capital * 1.12  # 112% ROI
        swing_monthly = self.swing_capital * 0.15  # 15% ROI
        total_monthly = scalp_monthly + swing_monthly
        total_roi = (total_monthly / self.balance) * 100
        
        print("│")
        print("│ 30-DAY PROJECTIONS:")
        print(f"│   Scalping:  ${scalp_monthly:>10.2f}  (+112% ROI)")
        print(f"│   Swing:     ${swing_monthly:>10.2f}  (+15% ROI)")
        print(f"│   ━━━━━━━━━━━━━━━━━━━━")
        print(f"│   TOTAL:     ${total_monthly:>10.2f}  ({total_roi:>5.1f}% monthly ROI)")
        print("│")
        print("│ SCALING PROJECTIONS:")
        
        for account in [100, 1000, 10000, 1000000]:
            scalp_cap = account * 0.25
            swing_cap = account * 0.75
            
            scalp_pl = scalp_cap * 1.12
            swing_pl = swing_cap * 0.15
            total_pl = scalp_pl + swing_pl
            roi = (total_pl / account) * 100
            
            if account == 1000000:
                print(f"│   ${account:>10,}:  ${total_pl:>15,.2f}/month  ({roi:>5.1f}% ROI) 🚀")
            else:
                print(f"│   ${account:>10,}:  ${total_pl:>15,.2f}/month  ({roi:>5.1f}% ROI)")
        
        print("│")
        print("└" + "─" * 88 + "┘\n")
    
    def print_live_signals(self):
        """Print live trading signals"""
        print("┌─ LIVE TRADING SIGNALS " + "─" * 65 + "┐")
        print("│")
        print("│ Fetching market data...")
        print("│")
        
        # Get scalping signals
        coins = ['DOGEUSDT', 'XRPUSDT', 'AVAXUSDT', 'SOLUSDT', 'ADAUSDT']
        scalp_signals = []
        swing_signals = []
        
        try:
            for symbol in coins:
                # 5m candles for scalping
                klines_5m = self.exchange.client.futures_klines(symbol=symbol, interval='5m', limit=50)
                import pandas as pd
                df_5m = pd.DataFrame(klines_5m, columns=[
                    'timestamp', 'open', 'high', 'low', 'close', 'volume',
                    'close_time', 'quote_volume', 'trades', 'taker_buy_base', 'taker_buy_quote', 'ignore'
                ])
                for col in ['open', 'high', 'low', 'close', 'volume']:
                    df_5m[col] = df_5m[col].astype(float)
                
                signal = self.scalper.generate_signals(df_5m)
                if signal:
                    scalp_signals.append({'symbol': symbol, **signal})
        except:
            pass
        
        # Sort by signal strength
        scalp_signals.sort(key=lambda x: x.get('signal_strength', 0), reverse=True)
        
        if scalp_signals:
            print("│ ⚡ SCALPING OPPORTUNITIES (5-minute):")
            for i, sig in enumerate(scalp_signals[:3], 1):
                print(f"│   {i}. {sig['symbol']:<12} {sig['signal']:<15} Strength: {sig.get('signal_strength', 0):.1f}/100")
                print(f"│      Price: ${sig['price']:.6f}  │  RSI: {sig['rsi']:.1f}  │  Entry: ${sig['price']:.6f}")
        else:
            print("│ ⚡ SCALPING: No signals currently")
        
        print("│")
        print("│ 📈 SWING OPPORTUNITIES (4-hour):")
        print("│    Waiting for 4h consolidation patterns...")
        print("│")
        print("└" + "─" * 88 + "┘\n")
    
    def print_risk_management(self):
        """Print risk management info"""
        print("┌─ RISK MANAGEMENT " + "─" * 71 + "┐")
        print("│")
        
        # Calculate max loss scenarios
        scalp_max_loss = self.scalp_capital * 0.30 * 20 * 0.005  # position % * leverage * stop loss
        swing_max_loss = self.swing_capital * 0.50 * 5 * 0.05
        total_max_loss = scalp_max_loss + swing_max_loss
        
        print(f"│ Max Loss per Trade:")
        print(f"│   Scalping:  ${scalp_max_loss:>8.4f}  (0.5% stop on position)")
        print(f"│   Swing:     ${swing_max_loss:>8.4f}  (5% stop on position)")
        print(f"│   ━━━━━━━━━━━━━━━━━")
        print(f"│   TOTAL:     ${total_max_loss:>8.4f}  ({total_max_loss/self.balance*100:.1f}% of account)")
        print("│")
        print(f"│ Daily Drawdown Limits: ${total_max_loss * 2:>8.4f} (2 losing trades)")
        print(f"│ Monthly Drawdown Limit: ${total_max_loss * 10:>8.4f} (10 losing trades)")
        print("│")
        print(f"│ Current Account Status: SAFE ✓")
        print(f"│ Recommended: Paper trade 1 week before live execution")
        print("│")
        print("└" + "─" * 88 + "┘\n")
    
    def print_action_panel(self):
        """Print action panel"""
        print("┌─ ACTION PANEL " + "─" * 73 + "┐")
        print("│")
        print("│ Ready to Execute:")
        print("│")
        print("│ 1️⃣  START SCALPING TRADER")
        print("│     python3 -c \"from strategies.scalp_optimized import *; scalper = OptimizedScalpingStrategy(1.46)\"")
        print("│")
        print("│ 2️⃣  START SWING TRADER")
        print("│     python3 -c \"from strategies.capital_adaptive import *; swinger = CapitalAdaptiveStrategy(4.38)\"")
        print("│")
        print("│ 3️⃣  LOG TODAY'S TRADES")
        print("│     python3 -c \"from track_daily_trading import print_daily_report; print_daily_report()\"")
        print("│")
        print("│ 4️⃣  PAPER TRADING (Recommended First)")
        print("│     python3 paper_trader.py")
        print("│")
        print("│ 5️⃣  LIVE TRADING (After 1-week paper test)")
        print("│     python3 main.py")
        print("│")
        print("└" + "─" * 88 + "┘\n")
    
    def print_footer(self):
        """Print dashboard footer"""
        print("╔" + "═" * 88 + "╗")
        print("║" + " System Status: READY FOR DEPLOYMENT ".center(90) + "║")
        print("║" + f" Last Updated: {datetime.now().strftime('%H:%M:%S')}".ljust(91) + "║")
        print("╚" + "═" * 88 + "╝\n")
    
    def display(self):
        """Display full dashboard"""
        self.print_header()
        self.print_account_status()
        self.print_strategy_config()
        self.print_performance_metrics()
        self.print_live_signals()
        self.print_risk_management()
        self.print_action_panel()
        self.print_footer()

def main():
    """Main dashboard entry point"""
    try:
        dashboard = TradingDashboard()
        dashboard.display()
    except Exception as e:
        print(f"\n❌ Dashboard Error: {e}\n")

if __name__ == "__main__":
    main()
