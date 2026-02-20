#!/usr/bin/env python3
"""
Order Flow Strategy Monitoring API Server
Provides real-time data for dashboard monitoring

Run: python3 api_server_orderflow.py
Access: http://localhost:5003
"""

from flask import Flask, jsonify, request
from flask_cors import CORS
import json
import sqlite3
import os
from datetime import datetime, timedelta
import re

app = Flask(__name__)
CORS(app)  # Enable CORS for frontend

# Paths
RISK_STATE_FILE = 'data/risk_state.json'
DB_FILE = 'data/trading_bot.db'
LOG_FILE = 'logs/orderflow_$10_test.log'

@app.route('/api/health')
def health():
    """Health check endpoint"""
    return jsonify({'status': 'ok', 'timestamp': datetime.now().isoformat()})

@app.route('/api/orderflow/status')
def get_orderflow_status():
    """Get comprehensive Order Flow Strategy status"""
    try:
        data = {
            'success': True,
            'timestamp': datetime.now().isoformat(),
            'bot': get_bot_status(),
            'capital': get_capital_info(),
            'trades': get_trade_statistics(),
            'open_positions': get_open_positions(),
            'recent_trades': get_recent_trades(limit=10),
        }
        return jsonify(data)
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/orderflow/signals')
def get_signal_analysis():
    """Get signal generation/rejection analysis from logs"""
    try:
        signals = parse_signals_from_logs()
        return jsonify({
            'success': True,
            'timestamp': datetime.now().isoformat(),
            'signals': signals
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/orderflow/metrics')
def get_orderflow_metrics():
    """Get real-time order flow metrics"""
    try:
        metrics = parse_orderflow_metrics_from_logs()
        return jsonify({
            'success': True,
            'timestamp': datetime.now().isoformat(),
            'metrics': metrics
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/orderflow/logs')
def get_recent_logs():
    """Get recent log entries"""
    try:
        lines = int(request.args.get('lines', 100))
        logs = get_log_tail(lines)
        return jsonify({
            'success': True,
            'timestamp': datetime.now().isoformat(),
            'logs': logs
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

# ============================================================================
# Helper Functions
# ============================================================================

def get_bot_status():
    """Check if bot is running"""
    import subprocess
    try:
        # Check if bot process is running
        result = subprocess.run(
            ['pgrep', '-f', 'python.*main.py'],
            capture_output=True,
            text=True
        )

        if result.returncode == 0:
            pid = result.stdout.strip().split('\n')[0]
            return {
                'running': True,
                'pid': pid,
                'strategy': 'Order Flow Strategy v1.0',
                'status': 'active'
            }
        else:
            return {
                'running': False,
                'pid': None,
                'strategy': 'Order Flow Strategy v1.0',
                'status': 'stopped'
            }
    except Exception as e:
        return {
            'running': False,
            'pid': None,
            'strategy': 'Order Flow Strategy v1.0',
            'status': 'unknown',
            'error': str(e)
        }

def get_capital_info():
    """Get current capital and P&L"""
    try:
        with open(RISK_STATE_FILE, 'r') as f:
            state = json.load(f)

        initial_capital = 10.0  # $10 test
        current_capital = state.get('current_capital', initial_capital)

        return {
            'initial': initial_capital,
            'current': round(current_capital, 2),
            'pnl': round(current_capital - initial_capital, 2),
            'pnl_pct': round((current_capital - initial_capital) / initial_capital * 100, 2),
            'max_daily_loss': 2.0,
            'remaining_risk': round(2.0 - abs(min(0, current_capital - initial_capital)), 2)
        }
    except Exception as e:
        return {
            'initial': 10.0,
            'current': 10.0,
            'pnl': 0.0,
            'pnl_pct': 0.0,
            'error': str(e)
        }

def get_trade_statistics():
    """Get trade statistics from database"""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()

        # All-time stats for Order Flow Strategy
        cursor.execute("""
            SELECT
                COUNT(*) as total_trades,
                SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins,
                SUM(CASE WHEN pnl < 0 THEN 1 ELSE 0 END) as losses,
                SUM(pnl) as total_pnl,
                AVG(pnl) as avg_pnl,
                MAX(pnl) as best_trade,
                MIN(pnl) as worst_trade,
                AVG(CASE WHEN exit_time IS NOT NULL
                    THEN (julianday(exit_time) - julianday(entry_time)) * 24
                    ELSE NULL END) as avg_duration_hours
            FROM trades
            WHERE strategy = 'OrderFlowStrategy'
        """)

        result = cursor.fetchone()

        if result and result[0] > 0:
            total, wins, losses, total_pnl, avg_pnl, best, worst, avg_duration = result
            win_rate = (wins / total * 100) if total > 0 else 0

            stats = {
                'total_trades': total,
                'wins': wins,
                'losses': losses,
                'win_rate': round(win_rate, 1),
                'total_pnl': round(total_pnl or 0, 2),
                'avg_pnl': round(avg_pnl or 0, 2),
                'best_trade': round(best or 0, 2),
                'worst_trade': round(worst or 0, 2),
                'avg_duration_hours': round(avg_duration or 0, 1),
                'meets_target': win_rate >= 75 if total >= 10 else None
            }
        else:
            stats = {
                'total_trades': 0,
                'wins': 0,
                'losses': 0,
                'win_rate': 0,
                'total_pnl': 0,
                'avg_pnl': 0,
                'best_trade': 0,
                'worst_trade': 0,
                'avg_duration_hours': 0,
                'meets_target': None
            }

        # Today's stats
        cursor.execute("""
            SELECT
                COUNT(*) as total,
                SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins,
                SUM(pnl) as total_pnl
            FROM trades
            WHERE strategy = 'OrderFlowStrategy'
            AND date(entry_time) = date('now')
        """)

        today_result = cursor.fetchone()
        if today_result and today_result[0] > 0:
            stats['today'] = {
                'trades': today_result[0],
                'wins': today_result[1],
                'pnl': round(today_result[2] or 0, 2)
            }
        else:
            stats['today'] = {'trades': 0, 'wins': 0, 'pnl': 0}

        conn.close()
        return stats

    except Exception as e:
        return {
            'error': str(e),
            'total_trades': 0,
            'wins': 0,
            'losses': 0,
            'win_rate': 0,
            'today': {'trades': 0, 'wins': 0, 'pnl': 0}
        }

def get_open_positions():
    """Get currently open positions"""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()

        cursor.execute("""
            SELECT
                symbol, side, entry_price, quantity, entry_time,
                stop_loss, take_profit
            FROM trades
            WHERE exit_time IS NULL
            AND strategy = 'OrderFlowStrategy'
            ORDER BY entry_time DESC
        """)

        positions = []
        for row in cursor.fetchall():
            symbol, side, entry_price, quantity, entry_time, sl, tp = row

            # Calculate current P&L (would need live price, using entry for now)
            positions.append({
                'symbol': symbol,
                'side': side,
                'entry_price': round(entry_price, 4),
                'quantity': round(quantity, 4),
                'entry_time': entry_time,
                'stop_loss': round(sl, 4) if sl else None,
                'take_profit': round(tp, 4) if tp else None,
                'value': round(entry_price * quantity, 2)
            })

        conn.close()
        return positions

    except Exception as e:
        return []

def get_recent_trades(limit=10):
    """Get recent closed trades"""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()

        cursor.execute(f"""
            SELECT
                symbol, side, entry_price, exit_price, pnl,
                entry_time, exit_time, exit_reason
            FROM trades
            WHERE exit_time IS NOT NULL
            AND strategy = 'OrderFlowStrategy'
            ORDER BY exit_time DESC
            LIMIT {limit}
        """)

        trades = []
        for row in cursor.fetchall():
            symbol, side, entry, exit, pnl, entry_time, exit_time, reason = row

            # Calculate duration
            if entry_time and exit_time:
                duration = (datetime.fromisoformat(exit_time) -
                          datetime.fromisoformat(entry_time)).total_seconds() / 3600
            else:
                duration = 0

            trades.append({
                'symbol': symbol,
                'side': side,
                'entry_price': round(entry, 4),
                'exit_price': round(exit, 4),
                'pnl': round(pnl, 2),
                'pnl_pct': round((exit - entry) / entry * 100 * (1 if side == 'LONG' else -1), 2),
                'entry_time': entry_time,
                'exit_time': exit_time,
                'duration_hours': round(duration, 1),
                'exit_reason': reason or 'unknown',
                'result': 'win' if pnl > 0 else 'loss'
            })

        conn.close()
        return trades

    except Exception as e:
        return []

def parse_signals_from_logs():
    """Parse signal generation/rejection from logs"""
    signals = []

    if not os.path.exists(LOG_FILE):
        return signals

    try:
        with open(LOG_FILE, 'r') as f:
            lines = f.readlines()[-500:]  # Last 500 lines

        current_signal = None

        for line in lines:
            # Signal generated
            if 'OrderFlow Signal:' in line:
                match = re.search(r'\[([A-Z]+)\].*OrderFlow Signal: (LONG|SHORT).*Confidence: (\d+)%.*Confluences: (\d+)', line)
                if match:
                    symbol, direction, confidence, confluences = match.groups()
                    timestamp = extract_timestamp(line)

                    current_signal = {
                        'timestamp': timestamp,
                        'symbol': symbol,
                        'type': 'generated',
                        'direction': direction,
                        'confidence': int(confidence),
                        'confluences': int(confluences),
                        'reasons': []
                    }

            # Confluence reasons (follow signal line)
            elif current_signal and '✅' in line:
                reason = line.split('✅')[-1].strip()
                if reason:
                    current_signal['reasons'].append(reason)

            # Signal rejected
            elif 'Signal rejected:' in line or 'Skipping' in line:
                match = re.search(r'\[([A-Z]+)\].*(?:Signal rejected:|Skipping)(.+)', line)
                if match:
                    symbol, reason = match.groups()
                    timestamp = extract_timestamp(line)

                    signals.append({
                        'timestamp': timestamp,
                        'symbol': symbol.strip(),
                        'type': 'rejected',
                        'reason': reason.strip(),
                        'direction': None,
                        'confidence': None
                    })

            # If we collected a complete signal, add it
            if current_signal and len(current_signal.get('reasons', [])) >= 3:
                signals.append(current_signal)
                current_signal = None

        # Add any remaining signal
        if current_signal:
            signals.append(current_signal)

        return signals[-20:]  # Return last 20 signals

    except Exception as e:
        return [{'error': str(e)}]

def parse_orderflow_metrics_from_logs():
    """Parse order flow metrics from logs"""
    metrics = {}

    if not os.path.exists(LOG_FILE):
        return metrics

    try:
        with open(LOG_FILE, 'r') as f:
            lines = f.readlines()[-200:]  # Last 200 lines

        for line in lines:
            # Order book imbalance
            if 'Order book imbalance:' in line:
                match = re.search(r'\[([A-Z]+)\].*Order book imbalance: ([+-]?\d+)%', line)
                if match:
                    symbol, imbalance = match.groups()
                    if symbol not in metrics:
                        metrics[symbol] = {}
                    metrics[symbol]['ob_imbalance'] = int(imbalance)

            # Aggressive volume
            if 'Aggressive buying:' in line or 'Aggressive selling:' in line:
                match = re.search(r'\[([A-Z]+)\].*Aggressive (buying|selling): (\d+)%', line)
                if match:
                    symbol, direction, pct = match.groups()
                    if symbol not in metrics:
                        metrics[symbol] = {}
                    metrics[symbol]['aggressive_volume'] = {
                        'direction': direction,
                        'percentage': int(pct)
                    }

            # Liquidations
            if 'liquidations' in line.lower():
                match = re.search(r'\[([A-Z]+)\].*liquidations', line)
                if match:
                    symbol = match.group(1)
                    if symbol not in metrics:
                        metrics[symbol] = {}
                    metrics[symbol]['liquidations_detected'] = True

        return metrics

    except Exception as e:
        return {'error': str(e)}

def get_log_tail(lines=100):
    """Get last N lines from log file"""
    if not os.path.exists(LOG_FILE):
        return []

    try:
        with open(LOG_FILE, 'r') as f:
            return f.readlines()[-lines:]
    except Exception as e:
        return [f"Error reading logs: {e}"]

def extract_timestamp(line):
    """Extract timestamp from log line"""
    match = re.search(r'(\d{2}:\d{2}:\d{2})', line)
    if match:
        return match.group(1)
    return datetime.now().strftime('%H:%M:%S')

# ============================================================================
# Run Server
# ============================================================================

if __name__ == '__main__':
    print("=" * 70)
    print("🚀 Order Flow Strategy Monitoring API Server")
    print("=" * 70)
    print("")
    print("API Endpoints:")
    print("  - http://localhost:5003/api/health")
    print("  - http://localhost:5003/api/orderflow/status")
    print("  - http://localhost:5003/api/orderflow/signals")
    print("  - http://localhost:5003/api/orderflow/metrics")
    print("  - http://localhost:5003/api/orderflow/logs")
    print("")
    print("Dashboard: Open dashboard-frontend and point to http://localhost:5003")
    print("")
    print("Press Ctrl+C to stop")
    print("=" * 70)
    print("")

    app.run(host='0.0.0.0', port=5003, debug=False)
