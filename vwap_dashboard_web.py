#!/usr/bin/env python3
"""
VWAP Trading Dashboard - Web Version
Run this to see dashboard at http://localhost:5000
"""
import os
import sys
import json
from datetime import datetime
from flask import Flask, render_template_string
from dotenv import load_dotenv
load_dotenv()

from binance.client import Client

app = Flask(__name__)

# Configuration
SYMBOL = "ETHUSDT"
INTERVAL = "15m"
VWAP_PERIOD = 6
API_KEY = os.getenv("BINANCE_API_KEY", "")
API_SECRET = os.getenv("BINANCE_API_SECRET", "")

client = Client(API_KEY, API_SECRET)

def get_klines(limit=100):
    """Get candlestick data"""
    klines = client.futures_klines(
        symbol=SYMBOL,
        interval=INTERVAL,
        limit=limit
    )
    
    data = []
    for k in klines:
        data.append({
            'time': k[0],
            'open': float(k[1]),
            'high': float(k[2]),
            'low': float(k[3]),
            'close': float(k[4]),
            'volume': float(k[5]),
        })
    return data

def calculate_vwap(data, period=VWAP_PERIOD):
    """Calculate rolling VWAP"""
    if len(data) < period:
        return None
    
    window = data[-period:]
    tp = [(h + l + c) / 3 for h, l, c in zip(
        [d['high'] for d in window],
        [d['low'] for d in window],
        [d['close'] for d in window]
    )]
    
    vwap = sum(t * v for t, v in zip(tp, [d['volume'] for d in window])) / sum(d['volume'] for d in window)
    return vwap

def get_vwap_at_time(data, idx):
    """Calculate VWAP at a specific index"""
    if idx < VWAP_PERIOD:
        return None
    
    window = data[idx-VWAP_PERIOD:idx]
    if len(window) < VWAP_PERIOD:
        return None
    
    tp = [(d['high'] + d['low'] + d['close']) / 3 for d in window]
    vwap = sum(t * v for t, v in zip(tp, [d['volume'] for d in window])) / sum(d['volume'] for d in window)
    return vwap

def get_positions():
    """Get open positions"""
    account = client.futures_account()
    positions = []
    for pos in account['positions']:
        amt = float(pos['positionAmt'])
        if amt != 0 and pos['symbol'] == SYMBOL:
            positions.append({
                'side': 'LONG' if amt > 0 else 'SHORT',
                'size': abs(amt),
                'entry_price': float(pos['entryPrice']),
                'unrealized_pnl': float(pos['unrealizedProfit']),
            })
    return positions

@app.route('/')
def index():
    # Get data
    data = get_klines(100)
    current_price = data[-1]['close']
    vwap = calculate_vwap(data)
    signal = "LONG" if current_price > vwap else "SHORT"
    
    # Get positions
    positions = get_positions()
    has_position = len(positions) > 0
    
    # Get balance
    account = client.futures_account_balance()
    usdt_balance = float([a for a in account if a['asset'] == 'USDT'][0]['balance'])
    
    # Get candle history
    candles = []
    for i in range(len(data)-6, len(data)):
        candle_vwap = get_vwap_at_time(data, i)
        if candle_vwap:
            candles.append({
                'time': datetime.fromtimestamp(data[i]['time'] / 1000).strftime('%H:%M'),
                'close': data[i]['close'],
                'vwap': candle_vwap,
                'signal': 'LONG' if data[i]['close'] > candle_vwap else 'SHORT'
            })
    
    # Flip status
    flip_status = ""
    would_flip = False
    if has_position:
        pos = positions[0]
        would_flip = (pos['side'] == "LONG" and signal == "SHORT") or (pos['side'] == "SHORT" and signal == "LONG")
        flip_status = "⚠️ YES - Would Close!" if would_flip else "✅ No - Keep Holding"
    
    return render_template_string('''<!DOCTYPE html>
<html>
<head>
    <title>VWAP Trading Dashboard</title>
    <meta http-equiv="refresh" content="30">
    <style>
        body { font-family: monospace; background: #1a1a2e; color: #eee; padding: 20px; }
        h1 { color: #00d4ff; }
        .box { background: #16213e; padding: 20px; border-radius: 10px; margin: 10px 0; }
        .green { color: #00ff88; }
        .red { color: #ff4444; }
        .yellow { color: #ffcc00; }
        table { width: 100%; border-collapse: collapse; }
        th, td { padding: 10px; text-align: left; border-bottom: 1px solid #333; }
        th { color: #00d4ff; }
        .signal-long { color: #00ff88; font-weight: bold; }
        .signal-short { color: #ff4444; font-weight: bold; }
        .profit { color: #00ff88; }
        .loss { color: #ff4444; }
    </style>
</head>
<body>
    <h1>📊 VWAP Trading Dashboard</h1>
    
    <div class="box">
        <h2>📊 Market Data (15m)</h2>
        <p>Current Price: <span class="{{ 'signal-long' if signal == 'LONG' else 'signal-short' }}">${{ "%.2f"|format(current_price) }}</span></p>
        <p>VWAP (6-bar): <span class="yellow">${{ "%.2f"|format(vwap) }}</span></p>
        <p>Signal: <span class="{{ 'signal-long' if signal == 'LONG' else 'signal-short' }}">{{ signal }}</span></p>
        <p>Price vs VWAP: {{ "%.3f"|format((current_price - vwap) / vwap * 100) }}%</p>
    </div>
    
    <div class="box">
        <h2>💰 Account</h2>
        <p>Balance: <span class="yellow">${{ "%.2f"|format(usdt_balance) }}</span></p>
    </div>
    
    <div class="box">
        <h2>📍 Current Position</h2>
        {% if has_position %}
        <p>Side: <span class="{{ 'signal-long' if pos.side == 'LONG' else 'signal-short' }}">{{ pos.side }}</span></p>
        <p>Entry Price: ${{ "%.2f"|format(pos.entry_price) }}</p>
        <p>Size: {{ pos.size }} ETH</p>
        <p>Unrealized P&L: <span class="{{ 'profit' if pos.unrealized_pnl >= 0 else 'loss' }}">${{ "%.2f"|format(pos.unrealized_pnl) }}</span></p>
        <p>Current Signal: {{ signal }}</p>
        <p>Flip Status: {{ flip_status }}</p>
        {% else %}
        <p>Status: NO OPEN POSITION</p>
        <p>Current Signal: {{ signal }}</p>
        {% endif %}
    </div>
    
    <div class="box">
        <h2>🕯️ Last 6 Candles (Signal at Close)</h2>
        <table>
            <tr><th>Time</th><th>Close</th><th>VWAP</th><th>Signal</th></tr>
            {% for c in candles %}
            <tr>
                <td>{{ c.time }}</td>
                <td>${{ "%.2f"|format(c.close) }}</td>
                <td>${{ "%.2f"|format(c.vwap) }}</td>
                <td class="{{ 'signal-long' if c.signal == 'LONG' else 'signal-short' }}">{{ c.signal }}</td>
            </tr>
            {% endfor %}
        </table>
    </div>
    
    <p><small>Updated: {{ datetime.now().strftime('%Y-%m-%d %H:%M:%S') }}</small></p>
</body>
</html>''', 
        current_price=current_price,
        vwap=vwap,
        signal=signal,
        has_position=has_position,
        pos=positions[0] if has_position else None,
        usdt_balance=usdt_balance,
        candles=candles,
        flip_status=flip_status,
        would_flip=would_flip,
        datetime=datetime
    )

if __name__ == "__main__":
    print("=" * 50)
    print("VWAP Dashboard Web Server")
    print("Open: http://localhost:5000")
    print("=" * 50)
    app.run(host='0.0.0.0', port=5000, debug=False)
