#!/usr/bin/env python3
import sys
sys.path.insert(0, '.')
from flask import Flask, jsonify
from datetime import datetime

app = Flask(__name__)

@app.route('/')
def index():
    return '''<html><head><title>Trading Bot</title>
<style>body{font-family:system-ui;background:#0f0f23;color:#fff;padding:40px}
.card{background:#16213e;padding:20px;border-radius:12px;margin:10px 0}
.green{color:#00d4aa}.val{font-size:32px;font-weight:bold}</style></head>
<body><h1>Trading Bot Dashboard</h1>
<div class="card"><div>Balance</div><div class="val green" id="bal">Loading...</div></div>
<div class="card"><div>Trades Today</div><div class="val" id="trades">Loading...</div></div>
<div class="card"><div>Open Positions</div><div class="val" id="pos">Loading...</div></div>
<script>
fetch("/api/data").then(r=>r.json()).then(d=>{
document.getElementById("bal").textContent="$"+d.balance.toFixed(2);
document.getElementById("trades").textContent=d.trades_today;
document.getElementById("pos").textContent=d.positions;
});
setInterval(()=>location.reload(),30000);
</script></body></html>'''

@app.route('/api/data')
def api_data():
    try:
        from core.exchange import BinanceExchange
        ex = BinanceExchange()
        acc = ex.client.futures_account()
        bal = float(acc.get('totalWalletBalance', 0))
        trades = ex.client.futures_account_trades(limit=50)
        today = datetime.now().date()
        today_count = len([t for t in trades if datetime.fromtimestamp(t['time']/1000).date() == today])
        positions = ex.client.futures_position_information()
        open_pos = len([p for p in positions if float(p.get('positionAmt', 0)) != 0])
        return jsonify({'balance': bal, 'trades_today': today_count, 'positions': open_pos})
    except Exception as e:
        return jsonify({'balance': 0, 'trades_today': 0, 'positions': 0, 'error': str(e)})

if __name__ == "__main__":
    print("\n⚡ Dashboard: http://localhost:5001\n")
    app.run(host='0.0.0.0', port=5001)
