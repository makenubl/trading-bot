"""Production Dashboard v3.0"""
from flask import Flask, render_template_string, jsonify, request
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

app = Flask(__name__)
dashboard_state = {'mode': 'paper', 'trading_enabled': False}

DASHBOARD_HTML = '''
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>Trading Bot Pro v3.0</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <link href="https://cdn.jsdelivr.net/npm/bootstrap-icons@1.10.0/font/bootstrap-icons.css" rel="stylesheet">
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <style>
        :root { --bg-primary: #0d1117; --bg-secondary: #161b22; --bg-tertiary: #21262d; --text-primary: #f0f6fc; --text-secondary: #8b949e; --border-color: #30363d; --accent-green: #238636; --accent-red: #da3633; --accent-blue: #1f6feb; }
        body { background: var(--bg-primary); color: var(--text-primary); font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; margin: 0; padding: 20px; }
        .top-bar { background: var(--bg-secondary); border-bottom: 1px solid var(--border-color); padding: 16px 24px; margin: -20px -20px 20px -20px; display: flex; justify-content: space-between; align-items: center; }
        .logo { font-size: 20px; font-weight: 600; display: flex; align-items: center; gap: 10px; }
        .logo i { color: var(--accent-blue); }
        .badge-live { background: var(--accent-green); padding: 6px 12px; border-radius: 20px; font-size: 12px; }
        .badge-paper { background: #d29922; color: #000; padding: 6px 12px; border-radius: 20px; font-size: 12px; }
        .card { background: var(--bg-secondary); border: 1px solid var(--border-color); border-radius: 12px; padding: 20px; margin-bottom: 20px; }
        .stat-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; margin-bottom: 24px; }
        .stat-card { background: var(--bg-tertiary); border-radius: 10px; padding: 16px; }
        .stat-label { font-size: 12px; color: var(--text-secondary); margin-bottom: 8px; }
        .stat-value { font-size: 24px; font-weight: 600; }
        .positive { color: var(--accent-green); }
        .negative { color: var(--accent-red); }
        table { width: 100%; border-collapse: collapse; }
        th, td { padding: 12px; text-align: left; border-bottom: 1px solid var(--border-color); }
        th { font-size: 12px; color: var(--text-secondary); text-transform: uppercase; }
        .mode-switch { display: flex; background: var(--bg-tertiary); border-radius: 8px; padding: 4px; margin-bottom: 20px; }
        .mode-btn { flex: 1; padding: 10px; text-align: center; border-radius: 6px; cursor: pointer; }
        .mode-btn.active { background: var(--accent-blue); color: white; }
        .chart-container { height: 300px; }
        @media (max-width: 768px) { .stat-grid { grid-template-columns: repeat(2, 1fr); } }
    </style>
</head>
<body>
    <div class="top-bar">
        <div class="logo"><i class="bi bi-graph-up-arrow"></i> Trading Bot Pro v3.0</div>
        <div><span id="modeBadge" class="badge-paper"><i class="bi bi-circle-fill"></i> PAPER MODE</span></div>
    </div>
    <div class="mode-switch">
        <div class="mode-btn" id="mode-paper" onclick="setMode('paper')">📝 Paper</div>
        <div class="mode-btn" id="mode-manual" onclick="setMode('manual')">✋ Manual</div>
        <div class="mode-btn" id="mode-live" onclick="setMode('live')">🚀 Live</div>
    </div>
    <div class="stat-grid">
        <div class="stat-card"><div class="stat-label">Portfolio Value</div><div class="stat-value" id="portfolioValue">$10,000.00</div></div>
        <div class="stat-card"><div class="stat-label">Today P&L</div><div class="stat-value positive" id="dailyPnl">$0.00</div></div>
        <div class="stat-card"><div class="stat-label">Open Positions</div><div class="stat-value" id="openPositions">0</div></div>
        <div class="stat-card"><div class="stat-label">Win Rate</div><div class="stat-value" id="winRate">0%</div></div>
    </div>
    <div class="card"><h3 style="margin-bottom:16px"><i class="bi bi-graph-up"></i> Equity Curve</h3><div class="chart-container"><canvas id="equityChart"></canvas></div></div>
    <div class="card"><h3 style="margin-bottom:16px"><i class="bi bi-activity"></i> Recent Trades</h3><table><thead><tr><th>Time</th><th>Symbol</th><th>Side</th><th>Entry</th><th>Exit</th><th>P&L</th></tr></thead><tbody id="recentTradesBody"><tr><td colspan="6" style="text-align:center;color:var(--text-secondary)">No trades yet</td></tr></tbody></table></div>
    <div class="card"><h3 style="margin-bottom:16px"><i class="bi bi-shield-check"></i> Risk Status</h3><table><tr><td>Circuit Breaker</td><td class="positive" id="circuitBreaker">OK</td></tr><tr><td>Current Drawdown</td><td id="drawdown">0.0%</td></tr><tr><td>Daily Loss Limit</td><td>2.0%</td></tr><tr><td>Max Drawdown Limit</td><td>10.0%</td></tr></table></div>
    <script>
        let equityChart = null;
        function initChart() {
            const ctx = document.getElementById('equityChart').getContext('2d');
            equityChart = new Chart(ctx, { type: 'line', data: { labels: [], datasets: [{ label: 'Equity', data: [], borderColor: '#1f6feb', backgroundColor: 'rgba(31,111,235,0.1)', fill: true, tension: 0.4 }] }, options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { x: { grid: { color: '#30363d' }, ticks: { color: '#8b949e' } }, y: { grid: { color: '#30363d' }, ticks: { color: '#8b949e' } } } } });
        }
        function setMode(mode) {
            document.querySelectorAll('.mode-btn').forEach(b => b.classList.remove('active'));
            document.getElementById('mode-' + mode).classList.add('active');
            const badge = document.getElementById('modeBadge');
            if (mode === 'paper') { badge.className = 'badge-paper'; badge.innerHTML = '<i class="bi bi-circle-fill"></i> PAPER MODE'; }
            else if (mode === 'manual') { badge.className = 'badge-paper'; badge.innerHTML = '<i class="bi bi-hand-index"></i> MANUAL MODE'; }
            else { badge.className = 'badge-live'; badge.innerHTML = '<i class="bi bi-circle-fill"></i> LIVE MODE'; }
            fetch('/api/mode', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({mode: mode}) });
        }
        function updateDashboard() {
            fetch('/api/status').then(r => r.json()).then(data => {
                document.getElementById('portfolioValue').textContent = '$' + (data.equity || 0).toLocaleString(undefined, {minimumFractionDigits: 2});
                const pnl = data.daily_pnl || 0;
                document.getElementById('dailyPnl').textContent = '$' + pnl.toFixed(2);
                document.getElementById('dailyPnl').className = 'stat-value ' + (pnl >= 0 ? 'positive' : 'negative');
                document.getElementById('openPositions').textContent = data.open_positions || 0;
                document.getElementById('winRate').textContent = (data.win_rate || 0).toFixed(1) + '%';
            });
            fetch('/api/trades').then(r => r.json()).then(data => {
                const tbody = document.getElementById('recentTradesBody');
                if (data.trades && data.trades.length > 0) {
                    tbody.innerHTML = data.trades.slice(-10).reverse().map(t => '<tr><td>'+t.timestamp+'</td><td>'+t.symbol+'</td><td>'+t.side+'</td><td>$'+t.entry_price.toFixed(2)+'</td><td>$'+(t.exit_price||0).toFixed(2)+'</td><td class="'+(t.pnl>=0?'positive':'negative')+'">$'+t.pnl.toFixed(2)+'</td></tr>').join('');
                }
            });
            fetch('/api/risk').then(r => r.json()).then(data => {
                document.getElementById('circuitBreaker').textContent = data.trading_enabled ? 'OK' : 'TRIGGERED';
                document.getElementById('circuitBreaker').className = data.trading_enabled ? 'positive' : 'negative';
                document.getElementById('drawdown').textContent = (data.current_drawdown || 0).toFixed(2) + '%';
            });
        }
        document.addEventListener('DOMContentLoaded', function() { initChart(); setMode('paper'); updateDashboard(); setInterval(updateDashboard, 5000); });
    </script>
</body>
</html>
'''

@app.route('/')
def index():
    return render_template_string(DASHBOARD_HTML)

@app.route('/api/status')
def api_status():
    try:
        from core.paper_trading import PaperTradingEngine
        paper = PaperTradingEngine()
        summary = paper.get_account_summary()
        metrics = paper.get_performance_metrics()
        return jsonify({'equity': summary['equity'], 'daily_pnl': summary.get('unrealized_pnl', 0), 'open_positions': summary['open_positions'], 'win_rate': metrics['win_rate'], 'total_trades': metrics['total_trades'], 'mode': dashboard_state['mode']})
    except Exception as e:
        return jsonify({'equity': 10000, 'daily_pnl': 0, 'open_positions': 0, 'win_rate': 0, 'total_trades': 0, 'mode': dashboard_state['mode'], 'error': str(e)})

@app.route('/api/mode', methods=['POST'])
def api_set_mode():
    data = request.json
    dashboard_state['mode'] = data.get('mode', 'paper')
    return jsonify({'success': True, 'mode': dashboard_state['mode']})

@app.route('/api/trades')
def api_trades():
    try:
        from core.paper_trading import PaperTradingEngine
        paper = PaperTradingEngine()
        trades = paper.trade_history[-50:] if paper.trade_history else []
        return jsonify({'trades': trades, 'count': len(trades)})
    except Exception as e:
        return jsonify({'trades': [], 'count': 0, 'error': str(e)})

@app.route('/api/positions')
def api_positions():
    try:
        from core.paper_trading import PaperTradingEngine
        paper = PaperTradingEngine()
        positions = [{'symbol': k, **v} for k, v in paper.positions.items()]
        return jsonify({'positions': positions, 'count': len(positions)})
    except Exception as e:
        return jsonify({'positions': [], 'count': 0, 'error': str(e)})

@app.route('/api/signals')
def api_signals():
    return jsonify({'signals': [], 'count': 0})

@app.route('/api/risk')
def api_risk():
    try:
        from risk.advanced_risk import AdvancedRiskManager
        risk_mgr = AdvancedRiskManager(initial_equity=1000000)
        status = risk_mgr.get_risk_status()
        return jsonify(status)
    except Exception as e:
        return jsonify({'trading_enabled': True, 'current_drawdown': 0, 'daily_pnl': 0, 'error': str(e)})

def run_dashboard(host='0.0.0.0', port=8080, debug=False):
    print(f"\n🚀 Starting Dashboard v3.0 at http://localhost:{port}")
    app.run(host=host, port=port, debug=debug, threaded=True)

if __name__ == '__main__':
    run_dashboard(debug=True)
