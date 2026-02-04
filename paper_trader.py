"""Paper Trading Runner - Builds Track Record with Capital-Adaptive Strategies"""
import sys
import os
import time
import json
from datetime import datetime
from typing import Dict, List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.exchange import BinanceExchange
from core.paper_trading import PaperTradingEngine
from strategies.capital_adaptive import CapitalAdaptiveStrategy
from risk.advanced_risk import AdvancedRiskManager, RiskLimits
import pandas as pd

class PaperTradingRunner:
    def __init__(self, initial_capital: float = 1000000):
        self.exchange = BinanceExchange()
        self.paper = PaperTradingEngine(initial_balance=initial_capital)
        self.strategy = CapitalAdaptiveStrategy(initial_capital)
        self.symbols = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT']
        self.log_file = 'data/paper_trading_log.json'
        self.trade_history = []
        self._load_history()
        
    def _load_history(self):
        if os.path.exists(self.log_file):
            try:
                with open(self.log_file, 'r') as f:
                    self.trade_history = json.load(f)
            except:
                self.trade_history = []
    
    def _save_history(self):
        os.makedirs(os.path.dirname(self.log_file), exist_ok=True)
        with open(self.log_file, 'w') as f:
            json.dump(self.trade_history, f, indent=2, default=str)
    
    def get_ohlcv(self, symbol: str, limit: int = 500) -> pd.DataFrame:
        try:
            klines = self.exchange.client.futures_klines(symbol=symbol, interval='1h', limit=limit)
            df = pd.DataFrame(klines, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume', 'close_time', 'quote_volume', 'trades', 'taker_buy_base', 'taker_buy_quote', 'ignore'])
            for col in ['open', 'high', 'low', 'close', 'volume']:
                df[col] = df[col].astype(float)
            df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
            return df
        except Exception as e:
            print(f"  Error getting {symbol} data: {e}")
            return None
    
    def check_positions(self, prices: Dict[str, float]):
        positions = self.paper.get_positions()  # Returns list of dicts
        for pos in positions:
            symbol = pos['symbol']
            if symbol not in prices:
                continue
            price = prices[symbol]
            # Note: Paper trading doesn't store SL/TP, so we skip this for now
    
    def _close_position(self, symbol: str, price: float, reason: str):
        success, msg, result = self.paper.close_position(symbol, price)
        if success:
            log_entry = {'timestamp': datetime.now().isoformat(), 'action': 'CLOSE', 'symbol': symbol, 'price': price, 'reason': reason, 'pnl': result.get('pnl', 0), 'equity': self.paper.get_account_summary()['equity']}
            self.trade_history.append(log_entry)
            self._save_history()
            print(f"  📤 CLOSED {symbol} @ ${price:,.2f} ({reason}) P&L: ${result.get('pnl', 0):,.2f}")
    
    def run_iteration(self):
        print(f"\n{'='*60}")
        print(f"📊 SCAN: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"{'='*60}")
        
        summary = self.paper.get_account_summary()
        print(f"💰 Equity: ${summary['equity']:,.2f} | Open: {summary['open_positions']}")
        
        prices = {}
        for symbol in self.symbols:
            try:
                ticker = self.exchange.client.futures_symbol_ticker(symbol=symbol)
                prices[symbol] = float(ticker['price'])
            except:
                pass
        
        self.check_positions(prices)
        
        signals_found = []
        for symbol in self.symbols:
            if symbol in [p['symbol'] for p in self.paper.get_positions()]:
                continue
            if summary['open_positions'] >= 5:
                break
            
            df = self.get_ohlcv(symbol, limit=350)
            if df is None or len(df) < 300:
                continue
            
            signal = self.strategy.generate_signal(df, symbol)
            
            if signal.type.value in ['long', 'short'] and signal.confidence >= 0.7:
                signals_found.append(signal)
                position_value = summary['equity'] * 0.02
                quantity = position_value / signal.entry_price
                side = 'BUY' if signal.type.value == 'long' else 'SELL'
                
                success, msg, result = self.paper.place_market_order(symbol=symbol, side=side, quantity=quantity, current_price=signal.entry_price, leverage=1)
                
                if success:
                    log_entry = {'timestamp': datetime.now().isoformat(), 'action': 'OPEN', 'symbol': symbol, 'side': signal.type.value.upper(), 'price': signal.entry_price, 'quantity': quantity, 'confidence': signal.confidence, 'equity': summary['equity']}
                    self.trade_history.append(log_entry)
                    self._save_history()
                    print(f"  📥 OPENED {signal.type.value.upper()} {symbol} @ ${signal.entry_price:,.2f}")
        
        if not signals_found:
            print("  No signals - market conditions not favorable")
        
        positions = self.paper.get_positions()
        if positions:
            print(f"\n📋 Open Positions:")
            for pos in positions:
                sym = pos['symbol']
                current_price = prices.get(sym, pos['entry_price'])
                pnl = (current_price - pos['entry_price']) * pos['quantity'] if pos['side'] == 'LONG' else (pos['entry_price'] - current_price) * pos['quantity']
                print(f"    {sym}: {pos['side']} @ ${pos['entry_price']:,.2f} | P&L: ${pnl:,.2f}")
    
    def run(self, interval_minutes: int = 60):
        print("=" * 60)
        print("🚀 PAPER TRADING STARTED - Building Track Record")
        print("=" * 60)
        print(f"Strategy: {self.strategy.name}")
        print(f"Initial Capital: $1,000,000")
        print(f"Scan Interval: {interval_minutes} minutes")
        print(f"Symbols: {', '.join(self.symbols)}")
        print("=" * 60)
        
        try:
            while True:
                self.run_iteration()
                print(f"\n⏳ Next scan in {interval_minutes} minutes...")
                time.sleep(interval_minutes * 60)
        except KeyboardInterrupt:
            print("\n\n🛑 Paper trading stopped")
            self._print_summary()
    
    def _print_summary(self):
        summary = self.paper.get_account_summary()
        metrics = self.paper.get_performance_metrics()
        print("\n" + "=" * 60)
        print("📊 PERFORMANCE SUMMARY")
        print("=" * 60)
        print(f"Final Equity:    ${summary['equity']:,.2f}")
        print(f"Total P&L:       ${summary['equity'] - 1000000:,.2f}")
        print(f"Return:          {((summary['equity'] / 1000000) - 1) * 100:.2f}%")
        print(f"Total Trades:    {metrics['total_trades']}")
        print(f"Win Rate:        {metrics['win_rate']:.1f}%")
        print("=" * 60)

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--interval', type=int, default=60, help='Scan interval in minutes')
    parser.add_argument('--capital', type=float, default=1000000)
    args = parser.parse_args()
    runner = PaperTradingRunner(initial_capital=args.capital)
    runner.run(interval_minutes=args.interval)
