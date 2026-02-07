#!/usr/bin/env python3
"""Quick 7-day validation run with 3 coins to test backtest engine"""
import sys, os
sys.path.insert(0, '/Users/ubl/trading-bot')
os.chdir('/Users/ubl/trading-bot')

# Import and override for quick test
import backtest_v231 as bt

# Override to fewer coins for speed test
bt.TEST_COINS = ['DOGEUSDT', 'SOLUSDT', 'WIFUSDT']

bt.run_backtest(days=7)
