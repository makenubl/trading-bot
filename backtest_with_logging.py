#!/usr/bin/env python3
"""
BACKTEST WITH TRADE LOGGING
===========================
Runs backtest and saves trades to trade_history.json
so you can see the logging system in action

STANDALONE - No dependencies on other project modules
"""

import pandas as pd
import numpy as np
import requests
from datetime import datetime, timedelta
import json
import os
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum
import logging

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s | %(message)s')
logger = logging.getLogger(__name__)


# ============================================================================
# ENUMS AND DATA CLASSES (Standalone copies)
# ============================================================================

class MarketRegime(Enum):
    LOW_VOL = "LOW_VOL"
    MEDIUM = "MEDIUM"
    HIGH_VOL = "HIGH_VOL"
    EXTREME = "EXTREME"


class StrategyType(Enum):
    MEAN_REV = "MEAN_REV"
    BREAKOUT = "BREAKOUT"
    MOMENTUM = "MOMENTUM"
    NONE = "NONE"


@dataclass
class TradeLog:
    id: str
    symbol: str
    direction: str
    strategy: StrategyType
    regime: MarketRegime
    entry_price: float
    entry_time: datetime
    exit_price: Optional[float] = None
    exit_time: Optional[datetime] = None
    exit_reason: Optional[str] = None
    pnl_pct: Optional[float] = None
    pnl_usd: Optional[float] = None
    leverage: int = 10
    indicators: Dict = field(default_factory=dict)
    
    def to_dict(self) -> dict:
        return {
            'id': self.id,
            'symbol': self.symbol,
            'direction': self.direction,
            'strategy': self.strategy.value,
            'regime': self.regime.value,
            'entry_price': self.entry_price,
            'entry_time': self.entry_time.isoformat(),
            'exit_price': self.exit_price,
            'exit_time': self.exit_time.isoformat() if self.exit_time else None,
            'exit_reason': self.exit_reason,
            'pnl_pct': self.pnl_pct,
            'pnl_usd': self.pnl_usd,
            'leverage': self.leverage,
            'indicators': self.indicators,
        }


class TradeTracker:
    def __init__(self, log_file: str = 'trade_history.json'):
        self.log_file = log_file
        self.trades: List[TradeLog] = []
    
    def save_history(self):
        with open(self.log_file, 'w') as f:
            json.dump([t.to_dict() for t in self.trades], f, indent=2)
    
    def log_entry(self, trade: TradeLog):
        self.trades.append(trade)
        self.save_history()
        logger.info(f"📥 ENTRY | {trade.symbol} | {trade.direction} | {trade.strategy.value} | ${trade.entry_price:.4f}")
    
    def log_exit(self, trade_id: str, exit_price: float, exit_reason: str, pnl_pct: float, pnl_usd: float):
        for trade in self.trades:
            if trade.id == trade_id:
                trade.exit_price = exit_price
                trade.exit_time = datetime.now()
                trade.exit_reason = exit_reason
                trade.pnl_pct = pnl_pct
                trade.pnl_usd = pnl_usd
                self.save_history()
                emoji = "✅" if pnl_usd > 0 else "❌"
                logger.info(f"{emoji} EXIT | {trade.symbol} | {exit_reason} | {pnl_pct:+.2f}% | ${pnl_usd:+.2f}")
                return
    
    def print_summary(self):
        closed = [t for t in self.trades if t.exit_time]
        if not closed:
            print("No closed trades")
            return
        
        total_pnl = sum(t.pnl_usd for t in closed if t.pnl_usd)
        wins = sum(1 for t in closed if t.pnl_usd and t.pnl_usd > 0)
        wr = wins / len(closed) * 100 if closed else 0
        
        print(f"\n{'='*70}")
        print(f"📊 TRADE SUMMARY")
        print(f"{'='*70}")
        print(f"Total Trades: {len(closed)}")
        print(f"Win Rate: {wr:.1f}% ({wins}W / {len(closed)-wins}L)")
        print(f"Total PnL: ${total_pnl:.2f}")


def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate all technical indicators"""
    df = df.copy()
    
    # RSI
    delta = df['close'].diff()
    gain = delta.where(delta > 0, 0).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    df['rsi'] = 100 - (100 / (1 + gain / (loss + 0.0001)))
    
    # Bollinger Bands
    df['sma_20'] = df['close'].rolling(20).mean()
    df['std_20'] = df['close'].rolling(20).std()
    df['bb_upper'] = df['sma_20'] + 2 * df['std_20']
    df['bb_lower'] = df['sma_20'] - 2 * df['std_20']
    df['bb_pct'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'] + 0.0001)
    
    # ATR
    tr = pd.concat([
        df['high'] - df['low'],
        abs(df['high'] - df['close'].shift()),
        abs(df['low'] - df['close'].shift())
    ], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()
    df['atr_pct'] = (df['atr'] / df['close']) * 100
    
    # ADX (simplified)
    plus_dm = df['high'].diff().clip(lower=0)
    minus_dm = (-df['low'].diff()).clip(lower=0)
    atr_14 = tr.rolling(14).mean()
    plus_di = 100 * (plus_dm.rolling(14).mean() / (atr_14 + 0.0001))
    minus_di = 100 * (minus_dm.rolling(14).mean() / (atr_14 + 0.0001))
    dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di + 0.0001)
    df['adx'] = dx.rolling(14).mean()
    
    return df


def detect_regime(df: pd.DataFrame) -> MarketRegime:
    atr_pct = df['atr_pct'].iloc[-1]
    if atr_pct < 1.5:
        return MarketRegime.LOW_VOL
    elif atr_pct < 3.0:
        return MarketRegime.MEDIUM
    elif atr_pct < 5.0:
        return MarketRegime.HIGH_VOL
    else:
        return MarketRegime.EXTREME


def fetch_binance_data(symbol: str, interval: str = '1h', days: int = 30) -> pd.DataFrame:
    """Fetch historical data from Binance"""
    url = "https://api.binance.com/api/v3/klines"
    end_time = int(datetime.now().timestamp() * 1000)
    start_time = int((datetime.now() - timedelta(days=days)).timestamp() * 1000)
    
    params = {
        'symbol': symbol,
        'interval': interval,
        'startTime': start_time,
        'endTime': end_time,
        'limit': 1000
    }
    
    response = requests.get(url, params=params)
    data = response.json()
    
    df = pd.DataFrame(data, columns=[
        'timestamp', 'open', 'high', 'low', 'close', 'volume',
        'close_time', 'quote_volume', 'trades', 'taker_buy_base', 
        'taker_buy_quote', 'ignore'
    ])
    
    for col in ['open', 'high', 'low', 'close', 'volume']:
        df[col] = df[col].astype(float)
    
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    return df


def run_backtest_with_logging():
    """Run backtest and log all trades"""
    
    print("=" * 70)
    print("🔄 BACKTEST WITH TRADE LOGGING")
    print("=" * 70)
    
    # Clear existing trade history for fresh start
    if os.path.exists('trade_history.json'):
        os.remove('trade_history.json')
        print("   Cleared existing trade history")
    
    tracker = TradeTracker()
    
    # Top 3 coins from backtests
    coins = ['APTUSDT', 'BTCUSDT', 'XRPUSDT']
    
    capital = 40.0  # Your capital
    leverage = 10
    risk_pct = 2.0
    
    all_trades = []
    
    for symbol in coins:
        print(f"\n📊 Processing {symbol}...")
        
        try:
            df = fetch_binance_data(symbol, '1h', 30)
            df = calculate_indicators(df)
        except Exception as e:
            print(f"   ❌ Error fetching data: {e}")
            continue
        
        print(f"   Loaded {len(df)} candles")
        
        # Backtest variables
        position = None
        cooldown = 0
        trades = []
        
        for i in range(50, len(df)):
            row = df.iloc[i]
            prev_row = df.iloc[i-1]
            timestamp = row['timestamp']
            
            if cooldown > 0:
                cooldown -= 1
                continue
            
            # Check for exit first
            if position:
                current_price = row['close']
                
                if position['direction'] == 'LONG':
                    pnl_pct = (current_price - position['entry']) / position['entry'] * 100 * leverage
                else:
                    pnl_pct = (position['entry'] - current_price) / position['entry'] * 100 * leverage
                
                # Dynamic TP/SL
                atr_pct = row['atr_pct']
                tp = atr_pct * 2.0
                sl = atr_pct * 1.0
                
                exit_reason = None
                if pnl_pct >= tp:
                    exit_reason = 'TP'
                elif pnl_pct <= -sl:
                    exit_reason = 'SL'
                elif i - position['bar'] >= 12:  # Max 12 candles
                    exit_reason = 'TIME'
                
                if exit_reason:
                    pnl_usd = capital * (risk_pct / 100) * (pnl_pct / sl)
                    
                    # Log the exit
                    tracker.log_exit(
                        position['id'], 
                        current_price, 
                        exit_reason, 
                        pnl_pct, 
                        pnl_usd
                    )
                    
                    trades.append({
                        'symbol': symbol,
                        'direction': position['direction'],
                        'entry': position['entry'],
                        'exit': current_price,
                        'pnl_pct': pnl_pct,
                        'pnl_usd': pnl_usd,
                        'exit_reason': exit_reason,
                    })
                    
                    position = None
                    cooldown = 3
                    continue
            
            # Check for entry
            if position is None:
                regime = detect_regime(df.iloc[:i+1])
                
                # Only trade in LOW_VOL
                if regime != MarketRegime.LOW_VOL:
                    continue
                
                # Must be ranging
                if row['adx'] > 25:
                    continue
                
                direction = None
                indicators = {
                    'rsi': row['rsi'],
                    'bb_pct': row['bb_pct'],
                    'adx': row['adx'],
                    'atr_pct': row['atr_pct'],
                }
                
                # LONG signal
                if (row['bb_pct'] < 0.15 and 
                    row['rsi'] < 35 and 
                    row['rsi'] > prev_row['rsi'] and
                    row['close'] > prev_row['close']):
                    direction = 'LONG'
                
                # SHORT signal
                elif (row['bb_pct'] > 0.85 and 
                      row['rsi'] > 65 and 
                      row['rsi'] < prev_row['rsi'] and
                      row['close'] < prev_row['close']):
                    direction = 'SHORT'
                
                if direction:
                    trade_id = f"{symbol}_{timestamp.strftime('%Y%m%d_%H%M%S')}"
                    
                    trade = TradeLog(
                        id=trade_id,
                        symbol=symbol,
                        direction=direction,
                        strategy=StrategyType.MEAN_REV,
                        regime=regime,
                        entry_price=row['close'],
                        entry_time=timestamp.to_pydatetime(),
                        leverage=leverage,
                        indicators=indicators,
                    )
                    
                    tracker.log_entry(trade)
                    
                    position = {
                        'id': trade_id,
                        'direction': direction,
                        'entry': row['close'],
                        'bar': i,
                    }
        
        # Close any remaining position
        if position:
            current_price = df.iloc[-1]['close']
            if position['direction'] == 'LONG':
                pnl_pct = (current_price - position['entry']) / position['entry'] * 100 * leverage
            else:
                pnl_pct = (position['entry'] - current_price) / position['entry'] * 100 * leverage
            pnl_usd = capital * (risk_pct / 100) * (pnl_pct / 1.5)
            
            tracker.log_exit(position['id'], current_price, 'EOD', pnl_pct, pnl_usd)
        
        all_trades.extend(trades)
        
        # Summary for this coin
        if trades:
            wins = sum(1 for t in trades if t['pnl_usd'] > 0)
            total_pnl = sum(t['pnl_usd'] for t in trades)
            print(f"   ✅ {len(trades)} trades, {wins}W/{len(trades)-wins}L, ${total_pnl:.2f}")
    
    # Print final summary
    print("\n" + "=" * 70)
    tracker.print_summary()
    
    print("\n" + "=" * 70)
    print("✅ Trade history saved to trade_history.json")
    print("   Run 'python check_trades.py' to analyze trades")
    print("=" * 70)


if __name__ == '__main__':
    run_backtest_with_logging()
