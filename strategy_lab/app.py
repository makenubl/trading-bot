"""Strategy Lab - Flask App"""
import os, sys, threading
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, jsonify, flash
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from strategy_lab.models import StrategyConfig, BacktestResult
from strategy_lab.backtest_engine import BacktestEngine

app = Flask(__name__)
app.secret_key = 'strategy-lab-secret'
DATA_DIR = os.path.join(os.path.dirname(__file__), 'data')
STRATEGIES_DIR = os.path.join(DATA_DIR, 'strategies')
RESULTS_DIR = os.path.join(DATA_DIR, 'results')
os.makedirs(STRATEGIES_DIR, exist_ok=True)
os.makedirs(RESULTS_DIR, exist_ok=True)
active_jobs = {}

def load_all_strategies():
    s = []
    if os.path.exists(STRATEGIES_DIR):
        for f in os.listdir(STRATEGIES_DIR):
            if f.endswith('.json'):
                x = StrategyConfig.load(os.path.join(STRATEGIES_DIR, f))
                if x: s.append(x)
    return sorted(s, key=lambda x: x.created_at, reverse=True)

def load_all_results():
    r = []
    if os.path.exists(RESULTS_DIR):
        for f in os.listdir(RESULTS_DIR):
            if f.endswith('.json'):
                x = BacktestResult.load(os.path.join(RESULTS_DIR, f))
                if x: r.append(x)
    return sorted(r, key=lambda x: x.run_at, reverse=True)

def get_strategy(sid): return StrategyConfig.load(os.path.join(STRATEGIES_DIR, f"{sid}.json"))
def get_result(rid): return BacktestResult.load(os.path.join(RESULTS_DIR, f"{rid}.json"))
def get_results_for_strategy(sid): return [r for r in load_all_results() if r.strategy_id == sid]

@app.route('/')
def index():
    return render_template('index.html', strategies=load_all_strategies(), results=load_all_results()[:10], active_jobs=active_jobs)

@app.route('/strategy/new', methods=['GET', 'POST'])
def new_strategy():
    if request.method == 'POST':
        tp = request.form.getlist('trading_pairs') or ['SOLUSDT','DOGEUSDT','PEPEUSDT','SHIBUSDT','WIFUSDT','FLOKIUSDT']
        vc = request.form.getlist('volatile_coins') or ['PEPEUSDT','SHIBUSDT','WIFUSDT','FLOKIUSDT','DOGEUSDT']
        s = StrategyConfig(name=request.form.get('name','New'), description=request.form.get('description',''),
            min_signal_strength=float(request.form.get('min_signal_strength',0.60)),
            min_signal_strength_volatile=float(request.form.get('min_signal_strength_volatile',0.50)),
            rsi_oversold=int(request.form.get('rsi_oversold',30)), rsi_overbought=int(request.form.get('rsi_overbought',70)),
            rsi_safety_low=int(request.form.get('rsi_safety_low',35)), rsi_safety_high=int(request.form.get('rsi_safety_high',65)),
            stop_loss_pct=float(request.form.get('stop_loss_pct',0.8)), take_profit_pct=float(request.form.get('take_profit_pct',1.6)),
            max_open_positions=int(request.form.get('max_open_positions',3)),
            max_position_size_pct=float(request.form.get('max_position_size_pct',15)),
            daily_loss_limit_pct=float(request.form.get('daily_loss_limit_pct',2.0)),
            trading_pairs=tp, volatile_coins=vc,
            weight_momentum_strong=float(request.form.get('weight_momentum_strong',0.30)),
            weight_trend=float(request.form.get('weight_trend',0.20)),
            weight_rsi_extreme=float(request.form.get('weight_rsi_extreme',0.15)),
            weight_bb=float(request.form.get('weight_bb',0.10)), weight_macd=float(request.form.get('weight_macd',0.10)),
            weight_stoch=float(request.form.get('weight_stoch',0.10)), weight_volume=float(request.form.get('weight_volume',0.05)))
        s.save(os.path.join(STRATEGIES_DIR, f"{s.strategy_id}.json"))
        flash(f'Created "{s.name}"', 'success')
        return redirect(url_for('strategy_detail', strategy_id=s.strategy_id))
    return render_template('strategy_form.html', strategy=None)

@app.route('/strategy/<strategy_id>')
def strategy_detail(strategy_id):
    s = get_strategy(strategy_id)
    if not s: flash('Not found','error'); return redirect(url_for('index'))
    return render_template('strategy_detail.html', strategy=s, results=get_results_for_strategy(strategy_id))

@app.route('/strategy/<strategy_id>/edit', methods=['GET','POST'])
def edit_strategy(strategy_id):
    s = get_strategy(strategy_id)
    if not s: flash('Not found','error'); return redirect(url_for('index'))
    if request.method == 'POST':
        s.name = request.form.get('name', s.name)
        s.description = request.form.get('description', s.description)
        s.min_signal_strength = float(request.form.get('min_signal_strength', s.min_signal_strength))
        s.min_signal_strength_volatile = float(request.form.get('min_signal_strength_volatile', s.min_signal_strength_volatile))
        s.rsi_oversold = int(request.form.get('rsi_oversold', s.rsi_oversold))
        s.rsi_overbought = int(request.form.get('rsi_overbought', s.rsi_overbought))
        s.rsi_safety_low = int(request.form.get('rsi_safety_low', s.rsi_safety_low))
        s.rsi_safety_high = int(request.form.get('rsi_safety_high', s.rsi_safety_high))
        s.stop_loss_pct = float(request.form.get('stop_loss_pct', s.stop_loss_pct))
        s.take_profit_pct = float(request.form.get('take_profit_pct', s.take_profit_pct))
        s.max_open_positions = int(request.form.get('max_open_positions', s.max_open_positions))
        s.max_position_size_pct = float(request.form.get('max_position_size_pct', s.max_position_size_pct))
        s.daily_loss_limit_pct = float(request.form.get('daily_loss_limit_pct', s.daily_loss_limit_pct))
        tp = request.form.getlist('trading_pairs')
        vc = request.form.getlist('volatile_coins')
        if tp: s.trading_pairs = tp
        if vc: s.volatile_coins = vc
        s.weight_momentum_strong = float(request.form.get('weight_momentum_strong', s.weight_momentum_strong))
        s.weight_trend = float(request.form.get('weight_trend', s.weight_trend))
        s.weight_rsi_extreme = float(request.form.get('weight_rsi_extreme', s.weight_rsi_extreme))
        s.weight_bb = float(request.form.get('weight_bb', s.weight_bb))
        s.weight_macd = float(request.form.get('weight_macd', s.weight_macd))
        s.weight_stoch = float(request.form.get('weight_stoch', s.weight_stoch))
        s.weight_volume = float(request.form.get('weight_volume', s.weight_volume))
        s.save(os.path.join(STRATEGIES_DIR, f"{s.strategy_id}.json"))
        flash('Updated!', 'success')
        return redirect(url_for('strategy_detail', strategy_id=s.strategy_id))
    return render_template('strategy_form.html', strategy=s)

@app.route('/strategy/<strategy_id>/clone')
def clone_strategy(strategy_id):
    o = get_strategy(strategy_id)
    if not o: flash('Not found','error'); return redirect(url_for('index'))
    c = StrategyConfig(name=f"{o.name} (Copy)", description=f"Cloned from {o.name}",
        min_signal_strength=o.min_signal_strength, min_signal_strength_volatile=o.min_signal_strength_volatile,
        rsi_oversold=o.rsi_oversold, rsi_overbought=o.rsi_overbought,
        rsi_safety_low=o.rsi_safety_low, rsi_safety_high=o.rsi_safety_high,
        stop_loss_pct=o.stop_loss_pct, take_profit_pct=o.take_profit_pct,
        max_open_positions=o.max_open_positions, max_position_size_pct=o.max_position_size_pct,
        daily_loss_limit_pct=o.daily_loss_limit_pct,
        trading_pairs=o.trading_pairs[:], volatile_coins=o.volatile_coins[:],
        weight_momentum_strong=o.weight_momentum_strong, weight_trend=o.weight_trend,
        weight_rsi_extreme=o.weight_rsi_extreme, weight_bb=o.weight_bb,
        weight_macd=o.weight_macd, weight_stoch=o.weight_stoch, weight_volume=o.weight_volume)
    c.save(os.path.join(STRATEGIES_DIR, f"{c.strategy_id}.json"))
    flash(f'Cloned!', 'success')
    return redirect(url_for('edit_strategy', strategy_id=c.strategy_id))

@app.route('/strategy/<strategy_id>/delete', methods=['POST'])
def delete_strategy(strategy_id):
    p = os.path.join(STRATEGIES_DIR, f"{strategy_id}.json")
    if os.path.exists(p): os.remove(p); flash('Deleted','success')
    return redirect(url_for('index'))

@app.route('/backtest', methods=['GET','POST'])
def run_backtest():
    if request.method == 'POST':
        sid = request.form.get('strategy_id')
        sd = request.form.get('start_date')
        ed = request.form.get('end_date')
        s = get_strategy(sid)
        if not s: flash('Not found','error'); return redirect(url_for('index'))
        jid = f"{sid}_{datetime.now().strftime('%Y%m%d%H%M%S')}"
        active_jobs[jid] = {'strategy': s.name, 'status': 'running'}
        def run_async():
            try:
                r = BacktestEngine().run_backtest(s, sd, ed)
                r.save(os.path.join(RESULTS_DIR, f"{r.result_id}.json"))
                active_jobs[jid]['status'] = 'complete'
                active_jobs[jid]['result_id'] = r.result_id
            except Exception as e:
                active_jobs[jid]['status'] = 'error'
                active_jobs[jid]['error'] = str(e)
        threading.Thread(target=run_async).start()
        flash(f'Backtest started!', 'info')
        return redirect(url_for('index'))
    sid = request.args.get('strategy_id')
    s = get_strategy(sid) if sid else None
    ed = datetime.now().strftime('%Y-%m-%d')
    sd = (datetime.now() - timedelta(days=730)).strftime('%Y-%m-%d')
    return render_template('backtest_form.html', strategy=s, strategies=load_all_strategies(), start_date=sd, end_date=ed)

@app.route('/result/<result_id>')
def view_result(result_id):
    r = get_result(result_id)
    if not r: flash('Not found','error'); return redirect(url_for('index'))
    return render_template('results.html', result=r, strategy=get_strategy(r.strategy_id))

@app.route('/compare')
def compare_strategies():
    a = load_all_strategies()
    s1 = get_strategy(request.args.get('s1')) if request.args.get('s1') else None
    s2 = get_strategy(request.args.get('s2')) if request.args.get('s2') else None
    r1 = get_results_for_strategy(s1.strategy_id)[0] if s1 and get_results_for_strategy(s1.strategy_id) else None
    r2 = get_results_for_strategy(s2.strategy_id)[0] if s2 and get_results_for_strategy(s2.strategy_id) else None
    return render_template('compare.html', all_strategies=a, s1=s1, s2=s2, r1=r1, r2=r2)

@app.route('/save-current', methods=['POST'])
def save_current_strategy():
    try:
        from config.settings import MIN_SIGNAL_STRENGTH, MIN_SIGNAL_STRENGTH_VOLATILE, STOP_LOSS_PCT, TAKE_PROFIT_PCT, MAX_OPEN_POSITIONS, MAX_POSITION_SIZE_PCT, DAILY_LOSS_LIMIT_PCT
        from config.pairs import TRADING_PAIRS, VOLATILE_COINS
        s = StrategyConfig(name="Baseline (Live)", description="Current live config",
            min_signal_strength=MIN_SIGNAL_STRENGTH, min_signal_strength_volatile=MIN_SIGNAL_STRENGTH_VOLATILE,
            rsi_safety_low=35, rsi_safety_high=65, stop_loss_pct=STOP_LOSS_PCT, take_profit_pct=TAKE_PROFIT_PCT,
            max_open_positions=MAX_OPEN_POSITIONS, max_position_size_pct=MAX_POSITION_SIZE_PCT,
            daily_loss_limit_pct=DAILY_LOSS_LIMIT_PCT, trading_pairs=list(TRADING_PAIRS), volatile_coins=list(VOLATILE_COINS))
        s.save(os.path.join(STRATEGIES_DIR, f"{s.strategy_id}.json"))
        flash(f'Saved! ID: {s.strategy_id}', 'success')
        return redirect(url_for('strategy_detail', strategy_id=s.strategy_id))
    except Exception as e:
        flash(f'Error: {e}', 'error')
        return redirect(url_for('index'))

if __name__ == '__main__':
    print("Strategy Lab - http://127.0.0.1:5001")
    app.run(debug=True, port=5001)
