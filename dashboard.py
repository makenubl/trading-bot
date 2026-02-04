"""Trading Bot Dashboard v2.1 - Manual Confirmation Mode"""
from flask import Flask, jsonify, request
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

app = Flask(__name__)
_scanner_cache = {'data': None, 'timestamp': None}
_pending_trades = {}

HTML = '''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Trading Bot Dashboard</title>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
:root{--bg:#0a0e17;--card:#1a2235;--border:#2d3748;--text:#f9fafb;--muted:#9ca3af;--blue:#3b82f6;--green:#10b981;--red:#ef4444;--yellow:#f59e0b;--purple:#8b5cf6;--orange:#f97316}
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:Inter,sans-serif;background:var(--bg);color:var(--text);min-height:100vh}
.container{max-width:1600px;margin:0 auto;padding:20px}
.header{display:flex;justify-content:space-between;align-items:center;padding:20px 0;border-bottom:1px solid var(--border);margin-bottom:20px;flex-wrap:wrap;gap:16px}
.logo{display:flex;align-items:center;gap:16px}
.logo-icon{width:48px;height:48px;background:linear-gradient(135deg,#4facfe,#00f2fe);border-radius:12px;display:flex;align-items:center;justify-content:center;font-size:24px}
.logo h1{font-size:24px;background:linear-gradient(135deg,#fff,#a5b4fc);-webkit-background-clip:text;-webkit-text-fill-color:transparent}
.logo span{display:block;font-size:13px;color:var(--muted)}
.header-controls{display:flex;align-items:center;gap:20px}
.mode-switch{display:flex;align-items:center;gap:12px;padding:10px 16px;background:var(--card);border:1px solid var(--border);border-radius:12px}
.mode-switch.manual{border-color:var(--orange);background:rgba(249,115,22,.1)}
.mode-switch.auto{border-color:var(--green);background:rgba(16,185,129,.1)}
.mode-label{font-size:13px;font-weight:500}
.toggle{position:relative;width:52px;height:28px;cursor:pointer}
.toggle input{opacity:0;width:0;height:0}
.toggle-slider{position:absolute;inset:0;background:var(--orange);border-radius:28px;transition:.3s}
.toggle-slider:before{content:'';position:absolute;height:22px;width:22px;left:3px;bottom:3px;background:#fff;border-radius:50%;transition:.3s}
.toggle input:checked+.toggle-slider{background:var(--green)}
.toggle input:checked+.toggle-slider:before{transform:translateX(24px)}
.mode-status{font-size:11px;padding:4px 8px;border-radius:6px;font-weight:600}
.mode-status.manual{background:rgba(249,115,22,.2);color:var(--orange)}
.mode-status.auto{background:rgba(16,185,129,.2);color:var(--green)}
.status{display:flex;align-items:center;gap:8px;padding:8px 16px;background:rgba(16,185,129,.1);border:1px solid var(--green);border-radius:24px;color:var(--green);font-size:13px}
.pulse{width:8px;height:8px;background:currentColor;border-radius:50%;animation:pulse 2s infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.5}}
.tabs{display:flex;gap:8px;margin-bottom:20px;border-bottom:1px solid var(--border);padding-bottom:12px;flex-wrap:wrap}
.tab{padding:10px 20px;background:transparent;border:none;color:var(--muted);font-size:14px;font-weight:500;cursor:pointer;border-radius:8px;transition:.2s}
.tab:hover{background:var(--card);color:var(--text)}
.tab.active{background:var(--blue);color:#fff}
.tab-content{display:none}
.tab-content.active{display:block}
.stats{display:grid;grid-template-columns:repeat(5,1fr);gap:16px;margin-bottom:20px}
.stat{background:var(--card);border:1px solid var(--border);border-radius:16px;padding:20px}
.stat-icon{width:40px;height:40px;border-radius:10px;display:flex;align-items:center;justify-content:center;font-size:18px;margin-bottom:12px}
.stat-label{font-size:13px;color:var(--muted);margin-bottom:4px}
.stat-value{font-size:28px;font-weight:700;font-family:'JetBrains Mono'}
.badge{display:inline-flex;padding:4px 10px;border-radius:6px;font-size:12px;font-weight:500}
.badge.green{background:rgba(16,185,129,.15);color:var(--green)}
.badge.red{background:rgba(239,68,68,.15);color:var(--red)}
.badge.blue{background:rgba(59,130,246,.15);color:var(--blue)}
.badge.orange{background:rgba(249,115,22,.15);color:var(--orange)}
.badge.gray{background:rgba(107,114,128,.15);color:var(--muted)}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-bottom:20px}
.card{background:var(--card);border:1px solid var(--border);border-radius:16px;overflow:hidden}
.card-header{display:flex;justify-content:space-between;align-items:center;padding:16px 20px;border-bottom:1px solid var(--border)}
.card-title{font-size:15px;font-weight:600;display:flex;align-items:center;gap:10px}
.card-body{padding:20px}
.filters{background:var(--bg);border-radius:12px;padding:16px;margin-bottom:16px}
.filter-row{display:flex;gap:16px;align-items:center;margin-bottom:10px;font-size:13px;flex-wrap:wrap}
.filter-row:last-child{margin-bottom:0}
.filter-row label{display:flex;align-items:center;gap:6px;cursor:pointer}
.filter-row select{background:var(--card);color:var(--text);border:1px solid var(--border);padding:6px 12px;border-radius:8px;font-size:13px}
.opp{display:flex;align-items:center;gap:16px;padding:14px;background:var(--bg);border-radius:12px;margin-bottom:10px;flex-wrap:wrap}
.opp-icon{width:44px;height:44px;border-radius:10px;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:11px;flex-shrink:0}
.opp-icon.long{background:rgba(16,185,129,.15);color:var(--green)}
.opp-icon.short{background:rgba(239,68,68,.15);color:var(--red)}
.opp-details{flex:1;min-width:150px}
.opp-symbol{font-weight:600;font-size:14px}
.opp-reason{font-size:12px;color:var(--muted)}
.opp-price{font-family:'JetBrains Mono';font-size:12px;color:var(--blue)}
.opp-actions{display:flex;gap:8px}
.opp-actions button{padding:8px 16px;border:none;border-radius:8px;font-size:12px;font-weight:600;cursor:pointer;transition:.2s}
.opp-actions .btn-execute{background:var(--green);color:#fff}
.opp-actions .btn-execute:hover{background:#059669}
.opp-actions .btn-skip{background:var(--border);color:var(--muted)}
.opp-actions .btn-skip:hover{background:#4b5563}
.ring-container{display:flex;flex-direction:column;align-items:center}
.ring-box{position:relative;width:160px;height:160px}
.ring{transform:rotate(-90deg)}
.ring-bg{fill:none;stroke:var(--border);stroke-width:12}
.ring-fill{fill:none;stroke:url(#grad);stroke-width:12;stroke-linecap:round;stroke-dasharray:408;stroke-dashoffset:408;transition:1s}
.ring-center{position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);text-align:center}
.ring-value{font-size:32px;font-weight:700;font-family:'JetBrains Mono'}
.ring-label{font-size:12px;color:var(--muted)}
.alert-item{display:flex;gap:12px;padding:12px 14px;border-radius:10px;margin-bottom:8px;border-left:3px solid;font-size:13px}
.alert-item.info{background:rgba(59,130,246,.1);border-color:var(--blue)}
.alert-item.success{background:rgba(16,185,129,.1);border-color:var(--green)}
.alert-item.warning{background:rgba(245,158,11,.1);border-color:var(--yellow)}
.alert-item.error{background:rgba(239,68,68,.1);border-color:var(--red)}
.empty{text-align:center;padding:40px;color:var(--muted)}
.empty-icon{font-size:48px;margin-bottom:16px;opacity:.5}
.form-group{margin-bottom:16px}
.form-group label{display:block;font-size:13px;font-weight:500;margin-bottom:6px;color:var(--muted)}
.form-group input,.form-group select{width:100%;padding:10px 14px;background:var(--bg);border:1px solid var(--border);border-radius:8px;color:var(--text);font-size:14px}
.form-group input:focus,.form-group select:focus{outline:none;border-color:var(--blue)}
.btn{padding:10px 20px;border:none;border-radius:8px;font-size:14px;font-weight:500;cursor:pointer;transition:.2s}
.btn-primary{background:var(--blue);color:#fff}
.btn-primary:hover{background:#2563eb}
.btn-danger{background:var(--red);color:#fff}
.btn-sm{padding:6px 12px;font-size:12px}
.ai-model{background:var(--bg);border-radius:12px;padding:16px;margin-bottom:12px;border:1px solid var(--border)}
.ai-model.primary{border-color:var(--blue)}
.ai-model-header{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;flex-wrap:wrap;gap:8px}
.ai-model-name{font-weight:600;display:flex;align-items:center;gap:8px}
.ai-model-stats{display:flex;gap:16px;font-size:13px;color:var(--muted)}
.trades-table{width:100%;border-collapse:collapse}
.trades-table th{text-align:left;padding:12px 16px;font-size:12px;font-weight:600;color:var(--muted);text-transform:uppercase;border-bottom:1px solid var(--border)}
.trades-table td{padding:14px 16px;font-size:13px;border-bottom:1px solid var(--border)}
.mono{font-family:'JetBrains Mono'}
.green{color:var(--green)}
.red{color:var(--red)}
.toast{position:fixed;bottom:20px;right:20px;padding:16px 24px;background:var(--card);border:1px solid var(--border);border-radius:12px;display:none;z-index:1000;animation:slideIn .3s ease}
.toast.success{border-color:var(--green)}
.toast.error{border-color:var(--red)}
.toast.warning{border-color:var(--yellow)}
.toast.show{display:flex;align-items:center;gap:12px}
@keyframes slideIn{from{transform:translateX(100%);opacity:0}to{transform:translateX(0);opacity:1}}
.pending-count{background:var(--orange);color:#fff;padding:2px 8px;border-radius:10px;font-size:11px;font-weight:600;margin-left:8px}
.modal{display:none;position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:1000;align-items:center;justify-content:center}
.modal.show{display:flex}
.modal-content{background:var(--card);border:1px solid var(--border);border-radius:16px;padding:24px;max-width:500px;width:90%}
.modal-header{display:flex;justify-content:space-between;align-items:center;margin-bottom:20px}
.modal-title{font-size:18px;font-weight:600}
.modal-close{background:none;border:none;color:var(--muted);font-size:24px;cursor:pointer}
.modal-body{margin-bottom:20px}
.trade-detail{display:flex;justify-content:space-between;padding:10px 0;border-bottom:1px solid var(--border)}
.trade-detail:last-child{border:none}
.trade-detail-label{color:var(--muted)}
.trade-detail-value{font-weight:500;font-family:'JetBrains Mono'}
.modal-footer{display:flex;gap:12px;justify-content:flex-end}
@media(max-width:1200px){.stats{grid-template-columns:repeat(3,1fr)}.grid{grid-template-columns:1fr}}
@media(max-width:768px){.stats{grid-template-columns:repeat(2,1fr)}.header{flex-direction:column;align-items:flex-start}}
</style>
</head>
<body>
<div class="container">
<header class="header">
<div class="logo"><div class="logo-icon">🤖</div><div><h1>Trading Bot</h1><span>Binance Futures • Automated</span></div></div>
<div class="header-controls">
<div class="mode-switch manual" id="mode-switch">
<span class="mode-label">Mode:</span>
<label class="toggle"><input type="checkbox" id="auto-mode"><span class="toggle-slider"></span></label>
<span class="mode-status manual" id="mode-status">MANUAL</span>
</div>
<div class="status"><span class="pulse"></span><span id="status-text">Connecting...</span></div>
<div class="mono" id="time" style="color:var(--muted)">--:--:--</div>
</div>
</header>

<div class="tabs">
<button class="tab active" data-tab="dashboard">📊 Dashboard</button>
<button class="tab" data-tab="pending">⏳ Pending<span class="pending-count" id="pending-count" style="display:none">0</span></button>
<button class="tab" data-tab="trades">📋 History</button>
<button class="tab" data-tab="ai">🧠 AI</button>
<button class="tab" data-tab="settings">⚙️ Settings</button>
</div>

<div class="tab-content active" id="tab-dashboard">
<div class="stats">
<div class="stat"><div class="stat-icon" style="background:rgba(59,130,246,.15)">💰</div><div class="stat-label">Balance</div><div class="stat-value" id="balance">$0.00</div><div class="badge blue" id="bal-badge">Loading...</div></div>
<div class="stat"><div class="stat-icon" style="background:rgba(16,185,129,.15)">📈</div><div class="stat-label">P&L</div><div class="stat-value" id="pnl">$0.00</div><div class="badge gray" id="pnl-badge">No trades</div></div>
<div class="stat"><div class="stat-icon" style="background:rgba(139,92,246,.15)">🎯</div><div class="stat-label">Win Rate</div><div class="stat-value" id="winrate">--%</div><div class="badge blue" id="winrate-badge">0 trades</div></div>
<div class="stat"><div class="stat-icon" style="background:rgba(6,182,212,.15)">📊</div><div class="stat-label">Positions</div><div class="stat-value" id="positions">0</div><div class="badge blue">Max: 3</div></div>
<div class="stat"><div class="stat-icon" style="background:rgba(245,158,11,.15)">🔍</div><div class="stat-label">Scanning</div><div class="stat-value" id="pairs">0</div><div class="badge" style="background:rgba(245,158,11,.15);color:var(--yellow)">Live</div></div>
</div>
<div class="grid">
<div class="card">
<div class="card-header"><div class="card-title">🚀 Opportunities</div><span style="color:var(--muted);font-size:12px" id="opp-hint">Manual: Review before execute</span></div>
<div class="card-body">
<div class="filters">
<div class="filter-row"><label><input type="checkbox" id="f-long" checked> LONG</label><label><input type="checkbox" id="f-short" checked> SHORT</label><span style="color:var(--muted)">Min Funding:</span><select id="f-funding"><option value="0">Any</option><option value="0.01">0.01%</option><option value="0.03" selected>0.03%</option><option value="0.05">0.05%</option></select></div>
</div>
<div id="opps"><div class="empty"><div class="empty-icon">🔍</div><p>Scanning...</p></div></div>
</div>
</div>
<div class="card">
<div class="card-header"><div class="card-title">🎯 Daily Target</div></div>
<div class="card-body">
<div class="ring-container">
<div class="ring-box">
<svg class="ring" width="160" height="160"><defs><linearGradient id="grad" x1="0%" y1="0%" x2="100%"><stop offset="0%" style="stop-color:#10b981"/><stop offset="100%" style="stop-color:#06b6d4"/></linearGradient></defs><circle class="ring-bg" cx="80" cy="80" r="65"/><circle class="ring-fill" id="ring" cx="80" cy="80" r="65"/></svg>
<div class="ring-center"><div class="ring-value" id="prog">0%</div><div class="ring-label">of 6% target</div></div>
</div>
</div>
<div style="margin-top:20px;padding:16px;background:var(--bg);border-radius:12px">
<div style="display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--border)"><span style="color:var(--muted)">Target</span><span class="green">+6%</span></div>
<div style="display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--border)"><span style="color:var(--muted)">Loss Limit</span><span class="red">-4%</span></div>
<div style="display:flex;justify-content:space-between;padding:8px 0"><span style="color:var(--muted)">Leverage</span><span>3x</span></div>
</div>
</div>
</div>
</div>
<div class="card"><div class="card-header"><div class="card-title">🔔 Alerts</div></div><div class="card-body" id="alerts"><div class="alert-item info">ℹ️ Starting...</div></div></div>
</div>

<div class="tab-content" id="tab-pending">
<div class="card">
<div class="card-header"><div class="card-title">⏳ Pending Confirmations</div><span class="badge orange" id="pending-badge">Manual Mode</span></div>
<div class="card-body" id="pending-trades"><div class="empty"><div class="empty-icon">✅</div><p>No pending trades</p></div></div>
</div>
</div>

<div class="tab-content" id="tab-trades">
<div class="card"><div class="card-header"><div class="card-title">📋 Trade History</div></div><div class="card-body" id="trades-content"><div class="empty"><div class="empty-icon">📭</div><p>No trades yet</p></div></div></div>
</div>

<div class="tab-content" id="tab-ai">
<div class="grid">
<div class="card"><div class="card-header"><div class="card-title">🧠 AI Models</div></div><div class="card-body" id="ai-models"><div class="empty"><div class="empty-icon">🤖</div><p>No AI models</p></div></div></div>
<div class="card"><div class="card-header"><div class="card-title">➕ Add Model</div></div><div class="card-body">
<form id="add-ai-form">
<div class="form-group"><label>Name</label><input type="text" id="ai-name" placeholder="GPT-4 Validator" required></div>
<div class="form-group"><label>Provider</label><select id="ai-provider"><option value="openai">OpenAI</option><option value="anthropic">Anthropic</option><option value="google">Google</option></select></div>
<div class="form-group"><label>Model</label><select id="ai-model"><option value="gpt-4-turbo">GPT-4 Turbo</option><option value="gpt-4">GPT-4</option><option value="claude-3-opus">Claude 3 Opus</option></select></div>
<div class="form-group"><label>API Key</label><input type="password" id="ai-key" placeholder="sk-..." required></div>
<div class="form-group"><label><input type="checkbox" id="ai-primary"> Primary</label></div>
<button type="submit" class="btn btn-primary">Add</button>
</form>
</div></div>
</div>
</div>

<div class="tab-content" id="tab-settings">
<div class="grid">
<div class="card"><div class="card-header"><div class="card-title">⚙️ Settings</div></div><div class="card-body">
<div class="form-group"><label>Starting Balance</label><input type="number" id="set-balance" value="5.85" step="0.01"></div>
<div class="form-group"><label>Daily Target %</label><input type="number" id="set-target" value="6.0" step="0.1"></div>
<div class="form-group"><label>Loss Limit %</label><input type="number" id="set-loss" value="4.0" step="0.1"></div>
<div class="form-group"><label>Risk/Trade %</label><input type="number" id="set-risk" value="1.5" step="0.1"></div>
<div class="form-group"><label>Leverage</label><input type="number" id="set-leverage" value="3" min="1" max="20"></div>
<button class="btn btn-primary" onclick="saveSettings()">Save</button>
</div></div>
<div class="card"><div class="card-header"><div class="card-title">🎛️ Mode Info</div></div><div class="card-body">
<div style="padding:16px;background:var(--bg);border-radius:12px;margin-bottom:12px">
<strong>🖐️ Manual Mode</strong><p style="font-size:12px;color:var(--muted);margin-top:4px">Review each trade before execution. Full control.</p>
</div>
<div style="padding:16px;background:var(--bg);border-radius:12px">
<strong>🤖 Auto Mode</strong><p style="font-size:12px;color:var(--muted);margin-top:4px">Bot executes automatically. Ensure risk settings are correct.</p>
</div>
</div></div>
</div>
</div>
</div>

<div class="toast" id="toast"><span id="toast-icon">✅</span><span id="toast-msg">Message</span></div>

<div class="modal" id="confirm-modal">
<div class="modal-content">
<div class="modal-header"><span class="modal-title">📋 Confirm Trade</span><button class="modal-close" onclick="closeModal()">&times;</button></div>
<div class="modal-body" id="modal-body"></div>
<div class="modal-footer">
<button class="btn btn-sm" style="background:var(--border)" onclick="skipTrade()">Skip</button>
<button class="btn btn-sm btn-danger" onclick="closeModal()">Cancel</button>
<button class="btn btn-sm" style="background:var(--green);color:#fff" onclick="executeTrade()">🚀 Execute</button>
</div>
</div>
</div>

<script>
let manualMode=true,currentTrade=null,pendingTrades=[];

document.querySelectorAll('.tab').forEach(t=>t.addEventListener('click',()=>{
document.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));
document.querySelectorAll('.tab-content').forEach(x=>x.classList.remove('active'));
t.classList.add('active');document.getElementById('tab-'+t.dataset.tab).classList.add('active');
if(t.dataset.tab==='trades')loadTrades();if(t.dataset.tab==='ai')loadAIModels();if(t.dataset.tab==='pending')updatePendingUI();
}));

document.getElementById('auto-mode').addEventListener('change',async function(){
manualMode=!this.checked;updateModeUI();
await fetch('/api/mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({manual:manualMode})});
showToast(manualMode?'Manual Mode: Approve each trade':'Auto Mode: Bot executes automatically',manualMode?'warning':'success');
});

function updateModeUI(){
const sw=document.getElementById('mode-switch'),st=document.getElementById('mode-status');
if(manualMode){sw.className='mode-switch manual';st.className='mode-status manual';st.textContent='MANUAL';document.getElementById('opp-hint').textContent='Manual: Review before execute';}
else{sw.className='mode-switch auto';st.className='mode-status auto';st.textContent='AUTO';document.getElementById('opp-hint').textContent='Auto: Executes automatically';}
}

function showToast(msg,type='success'){const t=document.getElementById('toast');document.getElementById('toast-icon').textContent=type==='success'?'✅':type==='error'?'❌':'⚠️';document.getElementById('toast-msg').textContent=msg;t.className='toast show '+type;setTimeout(()=>t.classList.remove('show'),3000);}

setInterval(()=>document.getElementById('time').textContent=new Date().toLocaleTimeString('en-US',{hour12:false}),1000);

function setRing(p){document.getElementById('ring').style.strokeDashoffset=408-(Math.min(100,Math.max(0,p))/100)*408;document.getElementById('prog').textContent=p.toFixed(1)+'%';}

function reviewTrade(opp){
currentTrade=opp;const body=document.getElementById('modal-body');
const risk=(5.85*0.015).toFixed(2),qty=(risk/opp.price*3).toFixed(4);
body.innerHTML='<div style="text-align:center;margin-bottom:20px"><div class="opp-icon '+opp.action.toLowerCase()+'" style="width:60px;height:60px;font-size:16px;margin:0 auto 12px">'+opp.action+'</div><div style="font-size:20px;font-weight:700">'+opp.symbol+'</div></div><div class="trade-detail"><span class="trade-detail-label">Direction</span><span class="trade-detail-value '+(opp.action==='LONG'?'green':'red')+'">'+opp.action+'</span></div><div class="trade-detail"><span class="trade-detail-label">Price</span><span class="trade-detail-value">$'+(opp.price?.toFixed(4)||'--')+'</span></div><div class="trade-detail"><span class="trade-detail-label">Reason</span><span class="trade-detail-value" style="font-size:11px;max-width:200px;text-align:right">'+opp.reason+'</span></div><div class="trade-detail"><span class="trade-detail-label">Risk</span><span class="trade-detail-value">$'+risk+' (1.5%)</span></div><div class="trade-detail"><span class="trade-detail-label">Quantity</span><span class="trade-detail-value">'+qty+'</span></div><div class="trade-detail"><span class="trade-detail-label">Leverage</span><span class="trade-detail-value">3x</span></div><div class="trade-detail"><span class="trade-detail-label">Stop Loss</span><span class="trade-detail-value red">-2%</span></div><div class="trade-detail"><span class="trade-detail-label">Take Profit</span><span class="trade-detail-value green">+4%</span></div>';
document.getElementById('confirm-modal').classList.add('show');
}

function closeModal(){document.getElementById('confirm-modal').classList.remove('show');currentTrade=null;}

async function executeTrade(){
if(!currentTrade)return;closeModal();showToast('Executing...','warning');
try{const r=await fetch('/api/execute',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(currentTrade)});const d=await r.json();
if(d.success){showToast('Executed: '+currentTrade.symbol+' '+currentTrade.action,'success');pendingTrades=pendingTrades.filter(t=>t.symbol!==currentTrade.symbol);updatePendingCount();}
else{showToast(d.error||'Failed','error');}}catch(e){showToast('Error: '+e.message,'error');}}

async function skipTrade(){if(!currentTrade)return;closeModal();
await fetch('/api/skip',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(currentTrade)});
showToast('Skipped: '+currentTrade.symbol,'warning');pendingTrades=pendingTrades.filter(t=>t.symbol!==currentTrade.symbol);updatePendingCount();}

function updatePendingCount(){const el=document.getElementById('pending-count');el.textContent=pendingTrades.length;el.style.display=pendingTrades.length>0?'inline-flex':'none';}

function updatePendingUI(){
const div=document.getElementById('pending-trades');
if(pendingTrades.length===0){div.innerHTML='<div class="empty"><div class="empty-icon">✅</div><p>No pending</p></div>';}
else{div.innerHTML=pendingTrades.map(o=>'<div class="opp" style="border:1px solid var(--orange)"><div class="opp-icon '+o.action.toLowerCase()+'">'+o.action+'</div><div class="opp-details"><div class="opp-symbol">'+o.symbol+'</div><div class="opp-reason">'+o.reason+'</div></div><div class="opp-actions"><button class="btn-execute" onclick=\'reviewTrade('+JSON.stringify(o).replace(/'/g,"&#39;")+')\'">Review</button><button class="btn-skip" onclick="skipPending(\''+o.symbol+'\')">Skip</button></div></div>').join('');}
}

async function skipPending(sym){pendingTrades=pendingTrades.filter(t=>t.symbol!==sym);updatePendingCount();updatePendingUI();await fetch('/api/skip',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:sym})});showToast('Skipped: '+sym,'warning');}

async function update(){
try{const f={showLong:document.getElementById('f-long').checked,showShort:document.getElementById('f-short').checked,minFunding:document.getElementById('f-funding').value};
const r=await fetch('/api/status?showLong='+f.showLong+'&showShort='+f.showShort+'&minFunding='+f.minFunding);const d=await r.json();
if(d.manual_mode!==undefined){manualMode=d.manual_mode;document.getElementById('auto-mode').checked=!manualMode;updateModeUI();}
document.getElementById('status-text').textContent='Connected';
document.getElementById('balance').textContent='$'+d.balance.toFixed(2);
document.getElementById('bal-badge').textContent='Start: $'+d.starting_balance.toFixed(2);
const has=d.total_trades>0;
document.getElementById('pnl').textContent='$'+(has?d.realized_pnl.toFixed(2):'0.00');
const pb=document.getElementById('pnl-badge');if(has){pb.className='badge '+(d.realized_pnl>=0?'green':'red');pb.textContent=(d.realized_pnl>=0?'+':'')+d.realized_pnl_pct.toFixed(2)+'%';}else{pb.className='badge gray';pb.textContent='No trades';}
document.getElementById('winrate').textContent=(has?d.win_rate.toFixed(0):'--')+'%';
document.getElementById('winrate-badge').textContent=d.total_trades+' trades';
document.getElementById('positions').textContent=d.open_positions||0;
document.getElementById('pairs').textContent=d.pairs_monitored||0;
setRing(has?(d.realized_pnl_pct/6)*100:0);
if(d.opportunities&&d.opportunities.length>0){
if(manualMode){document.getElementById('opps').innerHTML=d.opportunities.slice(0,5).map(o=>'<div class="opp"><div class="opp-icon '+o.action.toLowerCase()+'">'+o.action+'</div><div class="opp-details"><div class="opp-symbol">'+o.symbol+'</div><div class="opp-price">$'+(o.price?.toFixed(4)||'--')+'</div><div class="opp-reason">'+o.reason+'</div></div><div class="opp-actions"><button class="btn-execute" onclick=\'reviewTrade('+JSON.stringify(o).replace(/'/g,"&#39;")+')\'">Review</button><button class="btn-skip" onclick="showToast(\'Skipped\',\'warning\')">Skip</button></div></div>').join('');d.opportunities.forEach(o=>{if(!pendingTrades.find(p=>p.symbol===o.symbol))pendingTrades.push(o);});updatePendingCount();}
else{document.getElementById('opps').innerHTML=d.opportunities.slice(0,5).map(o=>'<div class="opp"><div class="opp-icon '+o.action.toLowerCase()+'">'+o.action+'</div><div class="opp-details"><div class="opp-symbol">'+o.symbol+'</div><div class="opp-price">$'+(o.price?.toFixed(4)||'--')+'</div><div class="opp-reason">'+o.reason+'</div></div><span class="badge blue">Auto</span></div>').join('');}}
else{document.getElementById('opps').innerHTML='<div class="empty"><div class="empty-icon">🔍</div><p>No opportunities</p></div>';}
if(d.alerts&&d.alerts.length>0){const ic={info:'ℹ️',success:'✅',warning:'⚠️',error:'🚨'};document.getElementById('alerts').innerHTML=d.alerts.slice(0,5).map(a=>'<div class="alert-item '+a.type+'">'+ic[a.type]+' <div><div style="font-size:11px;color:var(--muted)">'+a.time+'</div>'+a.message+'</div></div>').join('');}
}catch(e){document.getElementById('status-text').textContent='Error';}}

async function loadTrades(){try{const r=await fetch('/api/trades');const t=await r.json();const d=document.getElementById('trades-content');if(t.length===0){d.innerHTML='<div class="empty"><div class="empty-icon">📭</div><p>No trades</p></div>';}else{d.innerHTML='<table class="trades-table"><thead><tr><th>Symbol</th><th>Side</th><th>Status</th><th>Entry</th><th>P&L</th></tr></thead><tbody>'+t.map(x=>'<tr><td><strong>'+x.symbol+'</strong></td><td><span class="badge '+(x.side==='LONG'?'green':'red')+'">'+x.side+'</span></td><td><span class="badge '+(x.status==='OPEN'?'blue':x.outcome==='WIN'?'green':'red')+'">'+x.status+'</span></td><td class="mono">$'+(x.entry_price||0).toFixed(4)+'</td><td class="mono '+(x.pnl>=0?'green':'red')+'">'+(x.pnl?(x.pnl>=0?'+':'')+x.pnl.toFixed(2):'-')+'</td></tr>').join('')+'</tbody></table>';}}catch(e){}}

async function loadAIModels(){try{const r=await fetch('/api/ai-models');const m=await r.json();const d=document.getElementById('ai-models');if(m.length===0){d.innerHTML='<div class="empty"><div class="empty-icon">🤖</div><p>No AI models</p></div>';}else{d.innerHTML=m.map(x=>'<div class="ai-model '+(x.is_primary?'primary':'')+'"><div class="ai-model-header"><div class="ai-model-name">'+(x.is_primary?'⭐':'🤖')+' '+x.name+'</div><button class="btn btn-sm btn-danger" onclick="deleteAI('+x.id+')">Delete</button></div><div class="ai-model-stats"><span>'+x.provider+'</span><span>'+x.model_id+'</span></div></div>').join('');}}catch(e){}}

document.getElementById('add-ai-form').addEventListener('submit',async e=>{e.preventDefault();const data={name:document.getElementById('ai-name').value,provider:document.getElementById('ai-provider').value,model_id:document.getElementById('ai-model').value,api_key:document.getElementById('ai-key').value,is_primary:document.getElementById('ai-primary').checked};try{const r=await fetch('/api/ai-models',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});if(r.ok){document.getElementById('add-ai-form').reset();loadAIModels();showToast('Added!','success');}}catch(e){}});

async function deleteAI(id){if(!confirm('Delete?'))return;await fetch('/api/ai-models/'+id,{method:'DELETE'});loadAIModels();showToast('Deleted','warning');}

async function saveSettings(){const s={starting_balance:parseFloat(document.getElementById('set-balance').value),daily_target:parseFloat(document.getElementById('set-target').value),daily_loss:parseFloat(document.getElementById('set-loss').value),risk_per_trade:parseFloat(document.getElementById('set-risk').value),leverage:parseInt(document.getElementById('set-leverage').value)};await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(s)});showToast('Saved!','success');}

['f-long','f-short','f-funding'].forEach(id=>document.getElementById(id).addEventListener('change',update));
update();setInterval(update,10000);
</script>
</body>
</html>'''

_manual_mode = True
_skipped = set()

@app.route('/')
def index():
    return HTML

@app.route('/api/mode', methods=['GET', 'POST'])
def mode():
    global _manual_mode
    if request.method == 'POST':
        _manual_mode = request.json.get('manual', True)
        try:
            from data.database import set_setting
            set_setting('manual_mode', '1' if _manual_mode else '0')
        except: pass
        return jsonify({'success': True, 'manual': _manual_mode})
    return jsonify({'manual': _manual_mode})

@app.route('/api/execute', methods=['POST'])
def execute():
    data = request.json
    symbol, action = data.get('symbol'), data.get('action')
    try:
        import warnings; warnings.filterwarnings('ignore')
        from core.exchange import BinanceExchange
        from data.database import db_session
        exchange = BinanceExchange()
        ticker = exchange.client.futures_symbol_ticker(symbol=symbol)
        price = float(ticker['price'])
        balance = exchange.get_usdt_balance()
        risk = balance * 0.015
        leverage = 3
        try: exchange.client.futures_change_leverage(symbol=symbol, leverage=leverage)
        except: pass
        info = exchange.client.futures_exchange_info()
        prec = 3
        for s in info['symbols']:
            if s['symbol'] == symbol: prec = s['quantityPrecision']; break
        qty = round((risk * leverage) / price, prec)
        side = 'BUY' if action.upper() == 'LONG' else 'SELL'
        order = exchange.client.futures_create_order(symbol=symbol, side=side, type='MARKET', quantity=qty)
        with db_session() as conn:
            conn.cursor().execute('INSERT INTO trades (symbol,side,status,entry_price,quantity,leverage,entry_time,strategy,signal_reason) VALUES (?,?,?,?,?,?,?,?,?)',
                (symbol, action.upper(), 'OPEN', price, qty, leverage, datetime.now(), 'manual', data.get('reason','')))
        return jsonify({'success': True, 'order_id': order.get('orderId'), 'symbol': symbol, 'price': price, 'quantity': qty})
    except Exception as e:
        err = str(e)
        if 'insufficient' in err.lower(): err = 'Insufficient balance'
        elif 'permission' in err.lower(): err = 'API lacks Futures permission'
        return jsonify({'success': False, 'error': err}), 400

@app.route('/api/skip', methods=['POST'])
def skip():
    global _skipped
    _skipped.add(request.json.get('symbol'))
    return jsonify({'success': True})

@app.route('/api/status')
def status():
    global _scanner_cache, _manual_mode, _skipped
    try:
        import warnings; warnings.filterwarnings('ignore')
        from core.exchange import BinanceExchange
        exchange = BinanceExchange()
        balance = exchange.get_usdt_balance()
        starting, now = 5.85, datetime.now()
        try:
            from data.database import get_setting
            m = get_setting('manual_mode', '1')
            _manual_mode = m == '1'
        except: pass
        total_trades, total_pnl, win_rate = 0, 0, 0
        try:
            from data.database import get_trade_stats
            s = get_trade_stats()
            total_trades, total_pnl, win_rate = s['total_trades'], s['total_pnl'], s['win_rate']
        except: pass
        pnl_pct = (total_pnl/starting*100) if starting > 0 and total_pnl != 0 else 0
        show_long = request.args.get('showLong','true') == 'true'
        show_short = request.args.get('showShort','true') == 'true'
        opps, pairs = [], 544
        if _scanner_cache['data'] is None or _scanner_cache['timestamp'] is None or (now - _scanner_cache['timestamp']).seconds > 60:
            try:
                from strategies.dynamic_scanner import DynamicMarketScanner
                scanner = DynamicMarketScanner(exchange)
                raw = scanner.get_best_opportunities()[:10]
                all_opps = []
                for o in raw:
                    try: p = float(exchange.client.futures_symbol_ticker(symbol=o['symbol'])['price'])
                    except: p = 0
                    all_opps.append({'symbol': o['symbol'], 'action': o['action'], 'reason': o['reason'], 'price': p})
                pairs = len(scanner.get_all_futures_symbols())
                _scanner_cache = {'data': {'opps': all_opps, 'pairs': pairs}, 'timestamp': now}
            except:
                if _scanner_cache['data']: all_opps, pairs = _scanner_cache['data']['opps'], _scanner_cache['data']['pairs']
                else: all_opps = []
        else: all_opps, pairs = _scanner_cache['data']['opps'], _scanner_cache['data']['pairs']
        for o in all_opps:
            if o['symbol'] in _skipped: continue
            if o['action'].upper() == 'LONG' and not show_long: continue
            if o['action'].upper() == 'SHORT' and not show_short: continue
            opps.append(o)
        open_pos = 0
        try:
            for p in exchange.client.futures_account().get('positions', []):
                if float(p.get('positionAmt', 0)) != 0: open_pos += 1
        except: pass
        alerts = [
            {'type': 'warning' if _manual_mode else 'info', 'time': now.strftime('%H:%M'), 'message': ('Manual Mode: Review trades before execution' if _manual_mode else 'Auto Mode: Bot executes automatically')},
            {'type': 'info', 'time': now.strftime('%H:%M'), 'message': f'Balance: ${balance:.2f} | Scanning {pairs} pairs'}
        ]
        if opps: alerts.append({'type': 'info', 'time': now.strftime('%H:%M'), 'message': f'{len(opps)} opportunities found'})
        return jsonify({'balance': balance, 'starting_balance': starting, 'realized_pnl': total_pnl, 'realized_pnl_pct': pnl_pct, 'win_rate': win_rate, 'total_trades': total_trades, 'open_positions': open_pos, 'pairs_monitored': pairs, 'opportunities': opps, 'alerts': alerts, 'manual_mode': _manual_mode})
    except Exception as e:
        return jsonify({'balance': 5.85, 'starting_balance': 5.85, 'realized_pnl': 0, 'realized_pnl_pct': 0, 'win_rate': 0, 'total_trades': 0, 'open_positions': 0, 'pairs_monitored': 0, 'opportunities': [], 'alerts': [{'type': 'error', 'time': datetime.now().strftime('%H:%M'), 'message': str(e)[:100]}], 'manual_mode': True})

@app.route('/api/trades')
def trades():
    try:
        from data.database import get_open_trades, get_closed_trades
        return jsonify(get_open_trades() + get_closed_trades(50))
    except: return jsonify([])

@app.route('/api/ai-models', methods=['GET'])
def ai_models():
    try:
        from data.database import get_ai_models
        return jsonify(get_ai_models())
    except: return jsonify([])

@app.route('/api/ai-models', methods=['POST'])
def add_ai():
    try:
        from data.database import add_ai_model
        d = request.json
        mid = add_ai_model(name=d['name'], provider=d['provider'], model_id=d['model_id'], api_key=d['api_key'], is_primary=d.get('is_primary', False))
        return jsonify({'success': True, 'id': mid})
    except Exception as e: return jsonify({'success': False, 'error': str(e)}), 400

@app.route('/api/ai-models/<int:model_id>', methods=['DELETE'])
def del_ai(model_id):
    try:
        from data.database import delete_ai_model
        delete_ai_model(model_id)
        return jsonify({'success': True})
    except Exception as e: return jsonify({'success': False, 'error': str(e)}), 400

@app.route('/api/settings', methods=['POST'])
def save_settings():
    try:
        from data.database import set_setting
        for k, v in request.json.items(): set_setting(k, v)
        return jsonify({'success': True})
    except Exception as e: return jsonify({'success': False, 'error': str(e)}), 400

if __name__ == '__main__':
    print("\n" + "="*50)
    print("🤖 Trading Bot Dashboard v2.1")
    print("="*50)
    print("🖐️  MANUAL MODE - Review each trade")
    print("🔀 Toggle to AUTO for automatic execution")
    print("="*50)
    print("�� http://localhost:8080")
    print("="*50 + "\n")
    app.run(host='0.0.0.0', port=8080, debug=False, threaded=True)
