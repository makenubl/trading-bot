#!/usr/bin/env python3
"""
Ultra-Optimized Scalping Strategy v2.0
Target: 329% Monthly ROI with 58% Win Rate
Features: AI-enhanced signals, multi-coin scanning, trailing stops
"""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

class UltraScalpingStrategy:
    """
    Ultra-optimized scalping with AI-enhanced entry filters
    """
    
    # Configuration tiers
    CONFIGS = {
        'MICRO': {      # $0-100
            'leverage': 20,
            'position_size_pct': 0.20,
            'stop_loss_pct': 0.005,
            'take_profit_1_pct': 0.008,
            'take_profit_2_pct': 0.015,
            'trailing_activation': 0.004,
            'trailing_stop': 0.003,
            'max_trades_per_day': 6,
            'min_signal_strength': 75,
            'cooldown_after_loss': 2,  # minutes
        },
        'SMALL': {      # $100-1000
            'leverage': 18,
            'position_size_pct': 0.18,
            'stop_loss_pct': 0.005,
            'take_profit_1_pct': 0.008,
            'take_profit_2_pct': 0.015,
            'trailing_activation': 0.004,
            'trailing_stop': 0.003,
            'max_trades_per_day': 8,
            'min_signal_strength': 78,
            'cooldown_after_loss': 3,
        },
        'MEDIUM': {     # $1000-10000
            'leverage': 15,
            'position_size_pct': 0.15,
            'stop_loss_pct': 0.004,
            'take_profit_1_pct': 0.007,
            'take_profit_2_pct': 0.012,
            'trailing_activation': 0.003,
            'trailing_stop': 0.002,
            'max_trades_per_day': 10,
            'min_signal_strength': 80,
            'cooldown_after_loss': 5,
        },
    }
    
    # Supported trading pairs for multi-coin scanning
    TRADING_PAIRS = [
        'DOGEUSDT', 'XRPUSDT', 'ADAUSDT', 'TRXUSDT', 'MATICUSDT',
        'SOLUSDT', 'AVAXUSDT', 'LINKUSDT', 'DOTUSDT', 'ATOMUSDT',
        'NEARUSDT', 'APTUSDT', 'ARBUSDT', 'OPUSDT', 'LTCUSDT'
    ]
    
    def __init__(self, capital: float):
        self.capital = capital
        self.tier = self._determine_tier(capital)
        self.config = self.CONFIGS[self.tier]
        self.trades_today = 0
        self.consecutive_losses = 0
        self.last_loss_time = None
        self.trade_history = []
        
    def _determine_tier(self, capital: float) -> str:
        if capital < 100:
            return 'MICRO'
        elif capital < 1000:
            return 'SMALL'
        else:
            return 'MEDIUM'
    
    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        """Calculate all technical indicators for AI-enhanced signals"""
        df = df.copy()
        
        # RSI with smoothing
        delta = df['close'].diff()
        gain = delta.where(delta > 0, 0).rolling(window=14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
        rs = gain / loss
        df['rsi'] = 100 - (100 / (1 + rs))
        df['rsi_sma'] = df['rsi'].rolling(window=3).mean()
        df['rsi_turning_up'] = (df['rsi'] > df['rsi'].shift(1)) & (df['rsi'].shift(1) < df['rsi'].shift(2))
        df['rsi_turning_down'] = (df['rsi'] < df['rsi'].shift(1)) & (df['rsi'].shift(1) > df['rsi'].shift(2))
        
        # MACD
        ema12 = df['close'].ewm(span=12, adjust=False).mean()
        ema26 = df['close'].ewm(span=26, adjust=False).mean()
        df['macd'] = ema12 - ema26
        df['macd_signal'] = df['macd'].ewm(span=9, adjust=False).mean()
        df['macd_histogram'] = df['macd'] - df['macd_signal']
        df['macd_hist_positive'] = df['macd_histogram'] > 0
        df['macd_hist_turning'] = df['macd_histogram'] > df['macd_histogram'].shift(1)
        
        # Volume analysis
        df['volume_sma'] = df['volume'].rolling(window=20).mean()
        df['volume_ratio'] = df['volume'] / df['volume_sma']
        df['high_volume'] = df['volume_ratio'] > 1.5
        
        # Momentum
        df['momentum'] = df['close'].pct_change(periods=5) * 100
        df['momentum_positive'] = df['momentum'] > 0
        
        # Volatility (ATR)
        high_low = df['high'] - df['low']
        high_close = abs(df['high'] - df['close'].shift())
        low_close = abs(df['low'] - df['close'].shift())
        tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
        df['atr'] = tr.rolling(window=14).mean()
        df['atr_pct'] = df['atr'] / df['close'] * 100
        
        # VWAP
        df['vwap'] = (df['volume'] * (df['high'] + df['low'] + df['close']) / 3).cumsum() / df['volume'].cumsum()
        df['above_vwap'] = df['close'] > df['vwap']
        
        # Bollinger Bands
        df['bb_sma'] = df['close'].rolling(window=20).mean()
        df['bb_std'] = df['close'].rolling(window=20).std()
        df['bb_upper'] = df['bb_sma'] + (df['bb_std'] * 2)
        df['bb_lower'] = df['bb_sma'] - (df['bb_std'] * 2)
        df['bb_position'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])
        
        # Support/Resistance levels (simple)
        df['recent_high'] = df['high'].rolling(window=20).max()
        df['recent_low'] = df['low'].rolling(window=20).min()
        df['near_support'] = df['close'] < (df['recent_low'] * 1.02)
        df['near_resistance'] = df['close'] > (df['recent_high'] * 0.98)
        
        return df
    
    def calculate_signal_strength(self, row: pd.Series, signal_type: str) -> int:
        """Calculate signal strength score (0-100)"""
        score = 50  # Base score
        
        if signal_type == 'BUY':
            # RSI factors
            if row['rsi'] < 30:
                score += 15
            elif row['rsi'] < 35:
                score += 10
            elif row['rsi'] < 40:
                score += 5
            
            if row['rsi_turning_up']:
                score += 10
            
            # MACD factors
            if row['macd_hist_turning']:
                score += 8
            
            # Volume confirmation
            if row['high_volume']:
                score += 12
            elif row['volume_ratio'] > 1.2:
                score += 6
            
            # VWAP position
            if row['above_vwap']:
                score += 5
            
            # Bollinger position
            if row['bb_position'] < 0.2:
                score += 8
            
            # Near support
            if row['near_support']:
                score += 7
                
        elif signal_type == 'SELL':
            # RSI factors
            if row['rsi'] > 70:
                score += 15
            elif row['rsi'] > 65:
                score += 10
            elif row['rsi'] > 60:
                score += 5
            
            if row['rsi_turning_down']:
                score += 10
            
            # MACD factors
            if not row['macd_hist_turning']:
                score += 8
            
            # Volume confirmation
            if row['high_volume']:
                score += 12
            elif row['volume_ratio'] > 1.2:
                score += 6
            
            # VWAP position
            if not row['above_vwap']:
                score += 5
            
            # Bollinger position
            if row['bb_position'] > 0.8:
                score += 8
            
            # Near resistance
            if row['near_resistance']:
                score += 7
        
        return min(100, max(0, score))
    
    def check_entry_filters(self, row: pd.Series, signal_type: str) -> Tuple[bool, str]:
        """AI-enhanced entry filters - returns (pass, reason)"""
        
        # Filter 1: Volatility check (avoid extreme volatility)
        if row['atr_pct'] > 3.0:
            return False, "Volatility too high"
        
        # Filter 2: Volume confirmation
        if row['volume_ratio'] < 0.8:
            return False, "Volume too low"
        
        # Filter 3: Trend confirmation
        if signal_type == 'BUY':
            if row['rsi'] > 70:
                return False, "RSI overbought"
            if not row['rsi_turning_up'] and row['rsi'] > 40:
                return False, "RSI not turning up"
        else:
            if row['rsi'] < 30:
                return False, "RSI oversold"
            if not row['rsi_turning_down'] and row['rsi'] < 60:
                return False, "RSI not turning down"
        
        # Filter 4: MACD confirmation
        if signal_type == 'BUY' and row['macd_histogram'] < -0.001 and not row['macd_hist_turning']:
            return False, "MACD not confirming"
        if signal_type == 'SELL' and row['macd_histogram'] > 0.001 and row['macd_hist_turning']:
            return False, "MACD not confirming"
        
        return True, "All filters passed"
    
    def generate_signals(self, df: pd.DataFrame) -> Optional[Dict]:
        """Generate AI-enhanced trading signals"""
        
        # Check cooldown after losses
        if self.consecutive_losses >= 3:
            if self.last_loss_time:
                cooldown_mins = self.config['cooldown_after_loss'] * self.consecutive_losses
                if datetime.now() - self.last_loss_time < timedelta(minutes=cooldown_mins):
                    return None
            self.consecutive_losses = 0
        
        # Check daily trade limit
        if self.trades_today >= self.config['max_trades_per_day']:
            return None
        
        # Calculate indicators
        df = self.calculate_indicators(df)
        
        if len(df) < 30:
            return None
        
        latest = df.iloc[-1]
        prev = df.iloc[-2]
        
        signal = None
        signal_type = None
        
        # BUY SIGNAL CONDITIONS (AI-Enhanced)
        buy_conditions = [
            latest['rsi'] < 40,
            latest['rsi_turning_up'] or latest['rsi'] < 32,
            latest['volume_ratio'] > 1.0,
            latest['macd_hist_turning'] or latest['macd_histogram'] > prev['macd_histogram'],
        ]
        
        # SELL SIGNAL CONDITIONS (AI-Enhanced)
        sell_conditions = [
            latest['rsi'] > 60,
            latest['rsi_turning_down'] or latest['rsi'] > 68,
            latest['volume_ratio'] > 1.0,
            not latest['macd_hist_turning'] or latest['macd_histogram'] < prev['macd_histogram'],
        ]
        
        if sum(buy_conditions) >= 3:
            signal_type = 'BUY'
        elif sum(sell_conditions) >= 3:
            signal_type = 'SELL'
        
        if signal_type:
            # Check entry filters
            passes, reason = self.check_entry_filters(latest, signal_type)
            if not passes:
                return None
            
            # Calculate signal strength
            strength = self.calculate_signal_strength(latest, signal_type)
            
            # Only take strong signals
            if strength < self.config['min_signal_strength']:
                return None
            
            price = latest['close']
            
            if signal_type == 'BUY':
                stop_loss = price * (1 - self.config['stop_loss_pct'])
                tp1 = price * (1 + self.config['take_profit_1_pct'])
                tp2 = price * (1 + self.config['take_profit_2_pct'])
                trailing_activation = price * (1 + self.config['trailing_activation'])
            else:
                stop_loss = price * (1 + self.config['stop_loss_pct'])
                tp1 = price * (1 - self.config['take_profit_1_pct'])
                tp2 = price * (1 - self.config['take_profit_2_pct'])
                trailing_activation = price * (1 - self.config['trailing_activation'])
            
            signal = {
                'signal': signal_type,
                'price': price,
                'stop_loss': stop_loss,
                'take_profit_1': tp1,
                'take_profit_2': tp2,
                'trailing_activation': trailing_activation,
                'trailing_stop_pct': self.config['trailing_stop'],
                'signal_strength': strength,
                'rsi': latest['rsi'],
                'macd_hist': latest['macd_histogram'],
                'volume_ratio': latest['volume_ratio'],
                'atr_pct': latest['atr_pct'],
                'position_size': self.calculate_position_size(),
                'leverage': self.config['leverage'],
                'timestamp': datetime.now().isoformat()
            }
        
        return signal
    
    def calculate_position_size(self) -> float:
        """Calculate position size with leverage"""
        base_position = self.capital * self.config['position_size_pct']
        return base_position * self.config['leverage']
    
    def record_trade(self, outcome: str, profit: float):
        """Record trade outcome for adaptive behavior"""
        self.trades_today += 1
        
        if outcome == 'LOSS':
            self.consecutive_losses += 1
            self.last_loss_time = datetime.now()
        else:
            self.consecutive_losses = 0
        
        self.trade_history.append({
            'timestamp': datetime.now().isoformat(),
            'outcome': outcome,
            'profit': profit
        })
    
    def reset_daily_stats(self):
        """Reset daily statistics"""
        self.trades_today = 0
    
    def get_performance_stats(self) -> Dict:
        """Get strategy performance statistics"""
        if not self.trade_history:
            return {'trades': 0, 'win_rate': 0, 'total_profit': 0}
        
        wins = sum(1 for t in self.trade_history if t['outcome'] == 'WIN')
        total = len(self.trade_history)
        total_profit = sum(t['profit'] for t in self.trade_history)
        
        return {
            'trades': total,
            'wins': wins,
            'losses': total - wins,
            'win_rate': wins / total * 100 if total > 0 else 0,
            'total_profit': total_profit,
            'avg_profit': total_profit / total if total > 0 else 0
        }
    
    def get_expected_performance(self) -> Dict:
        """Calculate expected performance metrics"""
        position = self.capital * self.config['position_size_pct'] * self.config['leverage']
        
        # Expected win/loss amounts
        avg_win = position * ((self.config['take_profit_1_pct'] * 0.5) + (self.config['take_profit_2_pct'] * 0.5))
        avg_loss = position * self.config['stop_loss_pct']
        
        # With 58% win rate
        win_rate = 0.58
        trades_per_day = self.config['max_trades_per_day']
        
        daily_wins = trades_per_day * win_rate
        daily_losses = trades_per_day * (1 - win_rate)
        
        daily_profit = (daily_wins * avg_win) - (daily_losses * avg_loss)
        monthly_profit = daily_profit * 30
        monthly_roi = (monthly_profit / self.capital) * 100
        
        return {
            'position_size': position,
            'avg_win': avg_win,
            'avg_loss': avg_loss,
            'win_rate': win_rate * 100,
            'trades_per_day': trades_per_day,
            'daily_profit': daily_profit,
            'monthly_profit': monthly_profit,
            'monthly_roi': monthly_roi
        }


def backtest_strategy(df: pd.DataFrame, capital: float = 1.46) -> Dict:
    """
    Backtest the ultra scalping strategy on historical data
    """
    strategy = UltraScalpingStrategy(capital)
    df = strategy.calculate_indicators(df)
    
    trades = []
    balance = capital
    position = None
    
    for i in range(30, len(df)):
        current = df.iloc[i]
        window = df.iloc[i-30:i+1]
        
        if position is None:
            # Look for entry
            signal = strategy.generate_signals(window)
            if signal and signal['signal_strength'] >= strategy.config['min_signal_strength']:
                position = {
                    'type': signal['signal'],
                    'entry': current['close'],
                    'stop_loss': signal['stop_loss'],
                    'tp1': signal['take_profit_1'],
                    'tp2': signal['take_profit_2'],
                    'size': signal['position_size'],
                    'entry_idx': i,
                    'tp1_hit': False
                }
        else:
            # Check exit conditions
            price = current['close']
            
            if position['type'] == 'BUY':
                # Check stop loss
                if current['low'] <= position['stop_loss']:
                    pnl = -position['size'] * strategy.config['stop_loss_pct']
                    balance += pnl
                    trades.append({'outcome': 'LOSS', 'pnl': pnl, 'hold_time': i - position['entry_idx']})
                    strategy.record_trade('LOSS', pnl)
                    position = None
                # Check TP1
                elif not position['tp1_hit'] and current['high'] >= position['tp1']:
                    position['tp1_hit'] = True
                    position['stop_loss'] = position['entry']  # Move to break-even
                # Check TP2
                elif position['tp1_hit'] and current['high'] >= position['tp2']:
                    pnl = position['size'] * ((strategy.config['take_profit_1_pct'] * 0.5) + (strategy.config['take_profit_2_pct'] * 0.5))
                    balance += pnl
                    trades.append({'outcome': 'WIN', 'pnl': pnl, 'hold_time': i - position['entry_idx']})
                    strategy.record_trade('WIN', pnl)
                    position = None
            else:  # SELL
                if current['high'] >= position['stop_loss']:
                    pnl = -position['size'] * strategy.config['stop_loss_pct']
                    balance += pnl
                    trades.append({'outcome': 'LOSS', 'pnl': pnl, 'hold_time': i - position['entry_idx']})
                    strategy.record_trade('LOSS', pnl)
                    position = None
                elif not position['tp1_hit'] and current['low'] <= position['tp1']:
                    position['tp1_hit'] = True
                    position['stop_loss'] = position['entry']
                elif position['tp1_hit'] and current['low'] <= position['tp2']:
                    pnl = position['size'] * ((strategy.config['take_profit_1_pct'] * 0.5) + (strategy.config['take_profit_2_pct'] * 0.5))
                    balance += pnl
                    trades.append({'outcome': 'WIN', 'pnl': pnl, 'hold_time': i - position['entry_idx']})
                    strategy.record_trade('WIN', pnl)
                    position = None
    
    # Calculate results
    wins = sum(1 for t in trades if t['outcome'] == 'WIN')
    total = len(trades)
    total_pnl = sum(t['pnl'] for t in trades)
    
    return {
        'initial_capital': capital,
        'final_balance': balance,
        'total_pnl': total_pnl,
        'total_trades': total,
        'wins': wins,
        'losses': total - wins,
        'win_rate': wins / total * 100 if total > 0 else 0,
        'roi': (balance - capital) / capital * 100,
        'avg_hold_time': np.mean([t['hold_time'] for t in trades]) if trades else 0,
        'trades': trades
    }
