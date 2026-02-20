#!/usr/bin/env python3
"""
Lightweight API server to expose trading bot data for Vercel frontend
Allows CORS so Vercel can fetch data
"""
from flask import Flask, jsonify
from flask_cors import CORS
import json
import subprocess
from pathlib import Path

app = Flask(__name__)
CORS(app)  # Allow all origins for Vercel

BASE_DIR = Path(__file__).parent
RISK_STATE_FILE = BASE_DIR / "data" / "risk_state.json"
LOG_FILE = BASE_DIR / "logs" / "trading_bot.log"


@app.route('/api/status')
def get_status():
    """Get bot status and trading data"""
    try:
        # Bot status
        bot_running = False
        bot_pid = None
        result = subprocess.run(['ps', 'aux'], capture_output=True, text=True)
        for line in result.stdout.split('\n'):
            if 'python' in line.lower() and 'main.py' in line and 'grep' not in line:
                parts = line.split()
                bot_running = True
                bot_pid = parts[1]
                break

        # Risk state
        risk_data = None
        if RISK_STATE_FILE.exists():
            with open(RISK_STATE_FILE, 'r') as f:
                risk_data = json.load(f)

        # Recent trades (last 10)
        recent_trades = []
        if risk_data and 'trade_history' in risk_data:
            for trade in risk_data['trade_history'][-10:]:
                recent_trades.append({
                    'symbol': trade['symbol'],
                    'side': trade['side'],
                    'pnl': round(trade['pnl'], 2),
                    'pnl_pct': round(trade.get('pnl_pct', 0), 2),
                    'closed_at': trade.get('closed_at', '')[:19]  # Trim to datetime
                })
            recent_trades.reverse()

        # Open positions
        open_positions = []
        if risk_data and 'open_positions' in risk_data:
            for symbol, pos in risk_data['open_positions'].items():
                open_positions.append({
                    'symbol': symbol,
                    'side': pos['side'],
                    'entry_price': pos['entry_price'],
                    'quantity': pos['quantity'],
                    'opened_at': pos.get('opened_at', '')[:19]
                })

        # Stats
        daily_pnl = risk_data.get('daily_realized_pnl', 0) if risk_data else 0
        daily_trades = risk_data.get('daily_trades_count', 0) if risk_data else 0
        daily_wins = risk_data.get('daily_wins', 0) if risk_data else 0
        daily_losses = risk_data.get('daily_losses', 0) if risk_data else 0
        win_rate = (daily_wins / daily_trades * 100) if daily_trades > 0 else 0

        return jsonify({
            'success': True,
            'bot': {
                'running': bot_running,
                'pid': bot_pid,
                'version': 'v2.3.0'
            },
            'capital': round(risk_data.get('current_capital', 0), 2) if risk_data else 0,
            'daily_pnl': round(daily_pnl, 2),
            'daily_trades': daily_trades,
            'daily_wins': daily_wins,
            'daily_losses': daily_losses,
            'win_rate': round(win_rate, 1),
            'open_positions': open_positions,
            'recent_trades': recent_trades
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/logs')
def get_logs():
    """Get recent batch aggregation events and logs"""
    try:
        # Get batch aggregation events
        batch_events = []
        if LOG_FILE.exists():
            result = subprocess.run(
                ['grep', '-E', '📊|Batch Aggregation|Taking.*LONG|Taking.*SHORT|Skipping cycle', str(LOG_FILE)],
                capture_output=True, text=True
            )
            lines = result.stdout.strip().split('\n')
            batch_events = [line for line in lines if line][-10:]  # Last 10

        # Get recent logs (last 50 lines)
        recent_logs = []
        if LOG_FILE.exists():
            result = subprocess.run(['tail', '-50', str(LOG_FILE)], capture_output=True, text=True)
            recent_logs = result.stdout.strip().split('\n')[-50:]

        return jsonify({
            'success': True,
            'batch_events': batch_events,
            'recent_logs': recent_logs
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/health')
def health():
    """Health check endpoint"""
    return jsonify({'status': 'ok'})


if __name__ == '__main__':
    print("=" * 60)
    print("🌐 API Server Starting...")
    print("=" * 60)
    print("📡 Endpoint: http://localhost:5002")
    print("📊 Status: http://localhost:5002/api/status")
    print("📝 Logs: http://localhost:5002/api/logs")
    print("=" * 60)
    print("\nFor Vercel deployment, expose via ngrok:")
    print("  ngrok http 5002")
    print("\nPress Ctrl+C to stop\n")

    app.run(host='0.0.0.0', port=5002, debug=False)
