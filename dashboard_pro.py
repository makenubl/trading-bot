#!/usr/bin/env python3
"""
Trading Bot Dashboard Pro v4.0 — World-Class Production Dashboard
Reads directly from risk_state.json + live Binance account + regime detector.
Single file, zero extra dependencies (Flask only).

Run:  python dashboard_pro.py
Open:  http://localhost:8080
"""
import os
import sys
import json
import math
from datetime import datetime, timezone, timedelta
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from flask import Flask, jsonify, request, Response

app = Flask(__name__)

# ─── Data Helpers ────────────────────────────────────────────────────────────

STATE_FILE = os.path.join(os.path.dirname(__file__), "data", "risk_state.json")

def load_risk_state():
    """Load the production risk_state.json"""
    try:
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return {"current_capital": 0, "trade_history": [], "last_updated": None}


def get_exchange():
    """Get a cached BinanceExchange instance"""
    if not hasattr(get_exchange, "_inst"):
        try:
            from core.exchange import BinanceExchange
            get_exchange._inst = BinanceExchange()
        except Exception as e:
            print(f"Exchange init failed: {e}")
            get_exchange._inst = None
    return get_exchange._inst


def get_regime_state():
    """Get current regime from detector (cached 4h)"""
    try:
        from core import RegimeDetector
        from config import settings
        if not getattr(settings, 'REGIME_DETECTION_ENABLED', False):
            return {"regime": "DISABLED", "btc_price": 0, "confidence": 0,
                    "allow_longs": False, "allow_shorts": True, "size_mult": 1.0,
                    "ema50": 0, "ema200": 0, "adx": 0, "trend_strength": 0}
        if not hasattr(get_regime_state, "_det"):
            ex = get_exchange()
            get_regime_state._det = RegimeDetector(ex)
        det = get_regime_state._det
        state = det.get_regime()
        return {
            "regime": state.regime.value,
            "btc_price": round(state.btc_price, 2),
            "confidence": round(state.confidence * 100, 1),
            "allow_longs": state.allow_longs,
            "allow_shorts": state.allow_shorts,
            "size_mult": state.position_size_multiplier,
            "ema50": round(state.ema50, 2),
            "ema200": round(state.ema200, 2),
            "adx": round(state.adx, 1),
            "trend_strength": round(state.trend_strength, 2),
            "last_updated": state.last_updated.isoformat() if state.last_updated else None,
        }
    except Exception as e:
        return {"regime": "ERROR", "error": str(e), "btc_price": 0, "confidence": 0,
                "allow_longs": False, "allow_shorts": True, "size_mult": 1.0}


def compute_analytics(trades):
    """Compute comprehensive analytics from trade history"""
    if not trades:
        return {}

    wins = [t for t in trades if t.get("pnl", 0) > 0]
    losses = [t for t in trades if t.get("pnl", 0) <= 0]

    total_pnl = sum(t.get("pnl", 0) for t in trades)
    total_fees = sum(t.get("fees", 0) for t in trades)
    gross_profit = sum(t["pnl"] for t in wins) if wins else 0
    gross_loss = sum(t["pnl"] for t in losses) if losses else 0
    win_rate = (len(wins) / len(trades) * 100) if trades else 0
    avg_win = (gross_profit / len(wins)) if wins else 0
    avg_loss = (gross_loss / len(losses)) if losses else 0
    profit_factor = abs(gross_profit / gross_loss) if gross_loss else float("inf")
    expectancy = total_pnl / len(trades) if trades else 0

    # Max consecutive wins/losses
    max_consec_w = max_consec_l = curr_w = curr_l = 0
    for t in trades:
        if t.get("pnl", 0) > 0:
            curr_w += 1; curr_l = 0
            max_consec_w = max(max_consec_w, curr_w)
        else:
            curr_l += 1; curr_w = 0
            max_consec_l = max(max_consec_l, curr_l)

    # Equity curve
    equity = []
    running = 0
    for t in trades:
        running += t.get("pnl", 0)
        equity.append(round(running, 3))

    # Max drawdown
    peak = 0
    max_dd = 0
    for v in equity:
        peak = max(peak, v)
        dd = peak - v
        max_dd = max(max_dd, dd)

    # Per-symbol breakdown
    by_symbol = defaultdict(lambda: {"trades": 0, "wins": 0, "pnl": 0.0})
    for t in trades:
        s = t.get("symbol", "?")
        by_symbol[s]["trades"] += 1
        by_symbol[s]["pnl"] += t.get("pnl", 0)
        if t.get("pnl", 0) > 0:
            by_symbol[s]["wins"] += 1

    symbol_stats = []
    for sym, d in sorted(by_symbol.items(), key=lambda x: x[1]["pnl"], reverse=True):
        wr = (d["wins"] / d["trades"] * 100) if d["trades"] else 0
        symbol_stats.append({"symbol": sym, "trades": d["trades"], "pnl": round(d["pnl"], 3),
                             "win_rate": round(wr, 1)})

    # Per-hour heatmap
    hour_pnl = defaultdict(float)
    hour_count = defaultdict(int)
    for t in trades:
        try:
            dt = datetime.fromisoformat(t["opened_at"])
            h = dt.hour
            hour_pnl[h] += t.get("pnl", 0)
            hour_count[h] += 1
        except:
            pass
    hourly = [{"hour": h, "pnl": round(hour_pnl.get(h, 0), 3), "count": hour_count.get(h, 0)} for h in range(24)]

    # Hold time distribution
    hold_times = []
    for t in trades:
        try:
            o = datetime.fromisoformat(t["opened_at"])
            c = datetime.fromisoformat(t["closed_at"])
            hold_times.append((c - o).total_seconds() / 60)
        except:
            pass
    avg_hold = (sum(hold_times) / len(hold_times)) if hold_times else 0

    # Breakeven analysis
    tiny_wins = [t for t in wins if t.get("pnl_pct", 0) <= 2.0]
    full_wins = [t for t in wins if t.get("pnl_pct", 0) > 2.0]

    # Daily PnL
    daily_pnl = defaultdict(float)
    for t in trades:
        try:
            d = datetime.fromisoformat(t["closed_at"]).strftime("%Y-%m-%d")
            daily_pnl[d] += t.get("pnl", 0)
        except:
            pass
    daily_data = [{"date": d, "pnl": round(v, 3)} for d, v in sorted(daily_pnl.items())]

    return {
        "total_trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(win_rate, 1),
        "total_pnl": round(total_pnl, 3),
        "total_fees": round(total_fees, 3),
        "gross_profit": round(gross_profit, 3),
        "gross_loss": round(gross_loss, 3),
        "avg_win": round(avg_win, 4),
        "avg_loss": round(avg_loss, 4),
        "profit_factor": round(profit_factor, 2) if profit_factor != float("inf") else 999,
        "expectancy": round(expectancy, 4),
        "max_consec_wins": max_consec_w,
        "max_consec_losses": max_consec_l,
        "max_drawdown": round(max_dd, 3),
        "avg_hold_min": round(avg_hold, 1),
        "equity_curve": equity,
        "symbol_stats": symbol_stats,
        "hourly": hourly,
        "daily_pnl": daily_data,
        "tiny_wins": len(tiny_wins),
        "full_wins": len(full_wins),
        "tiny_wins_pnl": round(sum(t.get("pnl", 0) for t in tiny_wins), 3),
    }


# ─── API Routes ──────────────────────────────────────────────────────────────

@app.route("/api/overview")
def api_overview():
    """Main dashboard data"""
    state = load_risk_state()
    trades = state.get("trade_history", [])
    capital = state.get("current_capital", 0)

    # Live balance
    ex = get_exchange()
    balance = capital
    available = capital
    open_positions = []
    if ex:
        try:
            balance = ex.get_total_balance()
            available = ex.get_usdt_balance()
        except:
            pass
        try:
            positions = ex.get_positions()
            open_positions = [
                {
                    "symbol": p["symbol"],
                    "side": "LONG" if float(p.get("positionAmt", 0)) > 0 else "SHORT",
                    "size": abs(float(p.get("positionAmt", 0))),
                    "entry": float(p.get("entryPrice", 0)),
                    "mark": float(p.get("markPrice", 0)),
                    "pnl": float(p.get("unRealizedProfit", 0)),
                    "leverage": int(p.get("leverage", 5)),
                    "notional": abs(float(p.get("notional", 0))),
                }
                for p in positions
                if float(p.get("positionAmt", 0)) != 0
            ]
        except:
            pass

    analytics = compute_analytics(trades)
    regime = get_regime_state()

    # Today's trades — use local time since timestamps are stored in local time
    today_str = datetime.now().strftime("%Y-%m-%d")
    today_trades = [t for t in trades if t.get("closed_at", "").startswith(today_str)]
    today_pnl = sum(t.get("pnl", 0) for t in today_trades)

    # Last trade info (so user knows trading is happening even when no positions open)
    last_trade = None
    if trades:
        lt = trades[-1]
        last_trade = {
            "symbol": lt.get("symbol"),
            "side": lt.get("side"),
            "pnl": round(lt.get("pnl", 0), 4),
            "closed_at": lt.get("closed_at", ""),
        }

    # Settings info
    try:
        from config import settings
        bot_settings = {
            "strategy_version": "2.3.1",
            "leverage": 5,
            "sl_pct": settings.DEFAULT_STOP_LOSS_PCT,
            "tp_pct": settings.DEFAULT_TAKE_PROFIT_PCT,
            "risk_per_trade": settings.RISK_PER_TRADE,
            "max_positions": settings.MAX_OPEN_POSITIONS,
            "breakeven_pct": getattr(settings, "BREAKEVEN_ACTIVATION_PCT", 1.2),
            "cooldown_min": getattr(settings, "TRADE_COOLDOWN_MINUTES", 120),
            "min_signal": settings.MIN_SIGNAL_STRENGTH,
            "min_signal_volatile": settings.MIN_SIGNAL_STRENGTH_VOLATILE,
            "shorts_only": getattr(settings, "SHORTS_ONLY_MODE", False),
            "regime_enabled": getattr(settings, "REGIME_DETECTION_ENABLED", False),
            "regime_bull_action": getattr(settings, "REGIME_BULL_ACTION", "pause"),
        }
    except:
        bot_settings = {}

    return jsonify({
        "balance": round(balance, 2),
        "available": round(available, 2),
        "capital": round(capital, 2),
        "today_pnl": round(today_pnl, 3),
        "today_trades": len(today_trades),
        "total_trades": len(trades),
        "open_positions": open_positions,
        "last_trade": last_trade,
        "regime": regime,
        "analytics": analytics,
        "settings": bot_settings,
        "last_updated": state.get("last_updated"),
    })


@app.route("/api/trades")
def api_trades():
    """Full trade history (most recent first)"""
    state = load_risk_state()
    trades = state.get("trade_history", [])
    return jsonify(list(reversed(trades)))


@app.route("/api/regime")
def api_regime():
    return jsonify(get_regime_state())


@app.route("/api/activity")
def api_activity():
    """Bot activity log and current status"""
    try:
        from utils.activity_logger import get_activity
        activity = get_activity()
        return jsonify(activity)
    except Exception as e:
        return jsonify({
            "status": {"state": "UNKNOWN", "message": str(e)},
            "events": [],
            "updated_at": None,
        })


@app.route("/api/hourly")
def api_hourly():
    """Hourly performance snapshots"""
    try:
        from utils.hourly_report import get_hourly_reporter
        reporter = get_hourly_reporter()
        limit = request.args.get("limit", 48, type=int)
        return jsonify({
            "reports": reporter.get_reports(limit),
            "summary": reporter.get_summary(),
        })
    except Exception as e:
        return jsonify({"reports": [], "summary": {}, "error": str(e)})


@app.route("/api/hourly/capture")
def api_hourly_capture():
    """Force an immediate hourly snapshot"""
    try:
        from utils.hourly_report import get_hourly_reporter
        reporter = get_hourly_reporter()
        snap = reporter.capture()
        return jsonify({"ok": True, "snapshot": snap})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/ai")
def api_ai():
    """AI Ensemble Strategy stats and health"""
    try:
        from ai.ai_strategy import AIEnsembleStrategy
        import os, json
        models_dir = os.path.join(os.path.dirname(__file__), "data", "ai_models")

        ai_stats = {
            'enabled': True,
            'ml_ready': False,
            'rl_total_outcomes': 0,
            'rl_exploration_rate': 0.3,
            'ga_best_fitness': None,
            'sentiment': None,
            'signals_analyzed': 0,
            'signals_modified': 0,
            'signals_vetoed': 0,
            'signals_boosted': 0,
            'ml_predictions': 0,
            'rl_decisions': 0,
            'ml_models': [],
            'ml_weights': {},
            'rl_report': {},
            # New: module availability
            'modules': {},
        }

        # ── Module availability scan ──
        module_checks = {
            'AIEnsembleStrategy': 'ai.ai_strategy',
            'MetaController': 'ai.meta_controller',
            'DQNAgent': 'ai.deep_rl',
            'PPOAgent': 'ai.deep_rl',
            'LSTMPredictor': 'ai.neural',
            'CNNPredictor': 'ai.neural',
            'MTFEnsemble': 'ai.neural',
            'GridScalper': 'ai.scalping_strategies',
            'MarketMaker': 'ai.scalping_strategies',
            'MomentumScalper': 'ai.scalping_strategies',
            'MeanReversionScalper': 'ai.scalping_strategies',
            'FeatureEngine': 'ai.feature_engine',
            'MLPredictor': 'ai.ml_predictor',
            'AdaptiveAgent': 'ai.adaptive_agent',
            'GeneticOptimizer': 'ai.genetic_optimizer',
            'SentimentAnalyzer': 'ai.sentiment',
        }
        for name, mod in module_checks.items():
            try:
                __import__(mod)
                ai_stats['modules'][name] = True
            except Exception:
                ai_stats['modules'][name] = False

        # ── Deep RL status ──
        deep_rl_info = {'dqn': {'available': False}, 'ppo': {'available': False}}
        try:
            from ai.deep_rl import DQNAgent, PPOAgent
            deep_rl_info['dqn']['available'] = True
            deep_rl_info['ppo']['available'] = True
            dqn_file = os.path.join(models_dir, "dqn_model.pt")
            ppo_file = os.path.join(models_dir, "ppo_model.pt")
            deep_rl_info['dqn']['trained'] = os.path.exists(dqn_file)
            deep_rl_info['ppo']['trained'] = os.path.exists(ppo_file)
        except Exception:
            pass
        ai_stats['deep_rl'] = deep_rl_info

        # ── Neural network status ──
        neural_info = {'lstm': False, 'cnn': False, 'mtf_ensemble': False}
        try:
            from ai.neural import LSTMPricePredictor, CNNPatternPredictor, MultiTimeframeNeuralEnsemble
            neural_info['lstm'] = True
            neural_info['cnn'] = True
            neural_info['mtf_ensemble'] = True
        except Exception:
            pass
        ai_stats['neural'] = neural_info

        # ── Scalping strategies ──
        scalping_info = {'available': [], 'count': 0}
        try:
            from ai.scalping_strategies import GridScalper, MarketMaker, MomentumScalper, MeanReversionScalper
            scalping_info['available'] = ['Grid', 'MarketMaker', 'Momentum', 'MeanReversion']
            scalping_info['count'] = 4
        except Exception:
            pass
        ai_stats['scalping'] = scalping_info

        # ── Meta-Controller ──
        meta_info = {'available': False}
        try:
            from ai.meta_controller import MetaController
            meta_info['available'] = True
        except Exception:
            pass
        ai_stats['meta_controller'] = meta_info

        # ── Read saved state files ──
        rl_file = os.path.join(models_dir, "rl_agent_state.json")
        if os.path.exists(rl_file):
            with open(rl_file) as f:
                rl = json.load(f)
                ai_stats['rl_total_outcomes'] = rl.get('total_outcomes', 0)
                ai_stats['rl_exploration_rate'] = round(rl.get('exploration_rate', 0.3), 3)

        ga_file = os.path.join(models_dir, "ga_optimizer_state.json")
        if os.path.exists(ga_file):
            with open(ga_file) as f:
                ga = json.load(f)
                if ga.get('best_individual'):
                    ai_stats['ga_best_fitness'] = round(ga['best_individual'].get('fitness', 0), 3)

        sent_file = os.path.join(models_dir, "sentiment_cache.json")
        if os.path.exists(sent_file):
            with open(sent_file) as f:
                ai_stats['sentiment'] = json.load(f)

        if os.path.exists(models_dir):
            model_files = [f for f in os.listdir(models_dir) if f.endswith('.joblib')]
            ai_stats['ml_ready'] = len(model_files) > 0
            ai_stats['ml_models'] = [f.replace('.joblib', '') for f in model_files]

        if not ai_stats['sentiment']:
            try:
                from ai.sentiment import SentimentAnalyzer
                sa = SentimentAnalyzer()
                ai_stats['sentiment'] = sa.get_sentiment()
            except Exception:
                pass

        return jsonify(ai_stats)
    except ImportError:
        return jsonify({'enabled': False, 'error': 'AI modules not installed'})
    except Exception as e:
        return jsonify({'enabled': False, 'error': str(e)})


@app.route("/api/coingecko")
def api_coingecko():
    """CoinGecko market intelligence data"""
    try:
        from fundamentals.coingecko import get_coingecko
        cg = get_coingecko()

        data = {
            'global_market': cg.get_global_market(),
            'trending_coins': cg.get_trending_coins(),
            'trending_categories': cg.get_trending_categories(),
        }
        # Top movers (cached, won't hit rate limit)
        movers = cg.get_top_movers(15)
        data['top_gainers'] = movers.get('gainers', [])[:10]
        data['top_losers'] = movers.get('losers', [])[:10]
        return jsonify(data)
    except Exception as e:
        return jsonify({'error': str(e)})


@app.route("/api/coingecko/score/<symbol>")
def api_coingecko_score(symbol):
    """Score a specific coin via CoinGecko"""
    try:
        from fundamentals.coingecko import get_coingecko
        cg = get_coingecko()
        binance_sym = symbol.upper() if symbol.upper().endswith('USDT') else f"{symbol.upper()}USDT"
        cg_id = cg.binance_to_cg_id(binance_sym)
        if not cg_id:
            return jsonify({'error': f'No CoinGecko ID for {symbol}'})
        details = cg.get_coin_details(cg_id)
        if not details:
            return jsonify({'error': f'Could not fetch details for {cg_id}'})
        score_data = {
            'change_24h': details.get('change_24h', 0),
            'change_7d': details.get('change_7d', 0),
            'vol_to_mcap': details['total_volume'] / details['market_cap'] if details.get('market_cap', 0) > 0 else 0,
            'market_cap_rank': details.get('market_cap_rank', 9999),
            'twitter_followers': details.get('twitter_followers', 0),
            'reddit_subscribers': details.get('reddit_subscribers', 0),
            'github_commits_4w': details.get('github_commits_4w', 0),
        }
        details['score'] = cg.score_coin(score_data)
        return jsonify(details)
    except Exception as e:
        return jsonify({'error': str(e)})


# ─── HTML Dashboard ──────────────────────────────────────────────────────────

DASHBOARD_HTML = '''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Trading Bot Pro v4.0</title>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<style>
*{margin:0;padding:0;box-sizing:border-box}
:root{
  --bg:#0a0e17;--bg2:#111827;--bg3:#1a2235;--bg4:#243049;
  --border:#2d3748;--border2:#374151;
  --text:#f0f4f8;--text2:#94a3b8;--text3:#64748b;
  --green:#10b981;--green2:#059669;--green-bg:rgba(16,185,129,.12);
  --red:#ef4444;--red2:#dc2626;--red-bg:rgba(239,68,68,.12);
  --blue:#3b82f6;--blue2:#2563eb;--blue-bg:rgba(59,130,246,.12);
  --yellow:#f59e0b;--yellow-bg:rgba(245,158,11,.12);
  --purple:#8b5cf6;--purple-bg:rgba(139,92,246,.12);
  --cyan:#06b6d4;--cyan-bg:rgba(6,182,212,.12);
  --orange:#f97316;--orange-bg:rgba(249,115,22,.12);
  --radius:12px;--radius-sm:8px;--radius-xs:6px;
}
body{font-family:'Inter',sans-serif;background:var(--bg);color:var(--text);min-height:100vh;overflow-x:hidden}
.container{max-width:1440px;margin:0 auto;padding:0 20px}

/* Header */
.header{background:linear-gradient(180deg,#111827 0%,#0a0e17 100%);border-bottom:1px solid var(--border);padding:16px 0;position:sticky;top:0;z-index:100;backdrop-filter:blur(20px)}
.header-inner{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px}
.logo{display:flex;align-items:center;gap:12px}
.logo-icon{width:40px;height:40px;background:linear-gradient(135deg,#3b82f6,#8b5cf6);border-radius:10px;display:flex;align-items:center;justify-content:center;font-size:20px}
.logo h1{font-size:18px;font-weight:700;letter-spacing:-0.5px}
.logo span{font-size:11px;color:var(--text3);font-weight:500}
.header-right{display:flex;align-items:center;gap:16px}
.regime-badge{display:flex;align-items:center;gap:8px;padding:8px 14px;border-radius:20px;font-size:12px;font-weight:600;border:1px solid}
.regime-BEAR{background:var(--red-bg);border-color:rgba(239,68,68,.3);color:var(--red)}
.regime-BULL{background:var(--green-bg);border-color:rgba(16,185,129,.3);color:var(--green)}
.regime-SIDEWAYS{background:var(--yellow-bg);border-color:rgba(245,158,11,.3);color:var(--yellow)}
.regime-VOLATILE{background:var(--purple-bg);border-color:rgba(139,92,246,.3);color:var(--purple)}
.regime-DISABLED,.regime-ERROR,.regime-UNKNOWN{background:var(--bg3);border-color:var(--border);color:var(--text3)}
.live-dot{width:8px;height:8px;border-radius:50%;background:var(--green);animation:pulse 2s infinite}
@keyframes pulse{0%,100%{opacity:1;box-shadow:0 0 0 0 rgba(16,185,129,.5)}50%{opacity:.7;box-shadow:0 0 0 6px rgba(16,185,129,0)}}
.clock{font-family:'JetBrains Mono';font-size:12px;color:var(--text3)}

/* Tabs */
.tabs{display:flex;gap:4px;padding:16px 0 0;border-bottom:1px solid var(--border);margin-bottom:20px;overflow-x:auto}
.tab{padding:10px 18px;background:transparent;border:none;color:var(--text3);font-size:13px;font-weight:500;cursor:pointer;border-bottom:2px solid transparent;transition:.2s;white-space:nowrap;font-family:inherit}
.tab:hover{color:var(--text2)}
.tab.active{color:var(--blue);border-bottom-color:var(--blue)}
.tab-content{display:none}.tab-content.active{display:block}

/* Cards */
.card{background:var(--bg2);border:1px solid var(--border);border-radius:var(--radius);overflow:hidden;margin-bottom:16px}
.card-header{padding:14px 18px;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center}
.card-title{font-size:13px;font-weight:600;display:flex;align-items:center;gap:8px}
.card-body{padding:18px}

/* Stat Cards */
.stat-grid{display:grid;grid-template-columns:repeat(6,1fr);gap:12px;margin-bottom:20px}
.stat{background:var(--bg2);border:1px solid var(--border);border-radius:var(--radius);padding:16px 18px}
.stat-label{font-size:11px;font-weight:500;color:var(--text3);text-transform:uppercase;letter-spacing:0.5px;margin-bottom:8px}
.stat-value{font-size:22px;font-weight:700;font-family:'JetBrains Mono';letter-spacing:-0.5px}
.stat-sub{font-size:11px;color:var(--text3);margin-top:4px;font-family:'JetBrains Mono'}
.green{color:var(--green)}.red{color:var(--red)}.blue{color:var(--blue)}.yellow{color:var(--yellow)}.purple{color:var(--purple)}

/* Grids */
.grid-2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.grid-3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:16px}
.grid-23{display:grid;grid-template-columns:2fr 1fr;gap:16px}

/* Tables */
table{width:100%;border-collapse:collapse}
th{text-align:left;padding:10px 14px;font-size:11px;font-weight:600;color:var(--text3);text-transform:uppercase;letter-spacing:0.5px;border-bottom:1px solid var(--border)}
td{padding:10px 14px;font-size:13px;border-bottom:1px solid rgba(45,55,72,.5)}
tr:hover{background:rgba(59,130,246,.04)}
.mono{font-family:'JetBrains Mono';font-size:12px}

/* Badge */
.badge{display:inline-flex;padding:3px 8px;border-radius:4px;font-size:11px;font-weight:600}
.badge-green{background:var(--green-bg);color:var(--green)}
.badge-red{background:var(--red-bg);color:var(--red)}
.badge-blue{background:var(--blue-bg);color:var(--blue)}
.badge-yellow{background:var(--yellow-bg);color:var(--yellow)}
.badge-purple{background:var(--purple-bg);color:var(--purple)}
.badge-gray{background:rgba(100,116,139,.15);color:var(--text3)}

/* Position Cards */
.pos-card{background:var(--bg);border:1px solid var(--border);border-radius:var(--radius-sm);padding:14px;margin-bottom:10px}
.pos-header{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px}
.pos-symbol{font-weight:700;font-size:14px;display:flex;align-items:center;gap:8px}
.pos-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}
.pos-item{font-size:11px;color:var(--text3)}
.pos-item span{display:block;font-size:13px;font-family:'JetBrains Mono';color:var(--text);margin-top:2px}

/* Chart */
.chart-wrap{position:relative;height:280px}

/* Settings Grid */
.setting-row{display:flex;justify-content:space-between;align-items:center;padding:10px 0;border-bottom:1px solid rgba(45,55,72,.4)}
.setting-row:last-child{border:none}
.setting-label{font-size:13px;color:var(--text2)}
.setting-value{font-family:'JetBrains Mono';font-size:13px;font-weight:500}

/* Regime Panel */
.regime-panel{background:var(--bg);border:1px solid var(--border);border-radius:var(--radius-sm);padding:16px}
.regime-title{font-size:28px;font-weight:800;text-align:center;margin-bottom:4px}
.regime-sub{text-align:center;font-size:12px;color:var(--text3);margin-bottom:14px}
.regime-stats{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.regime-stat{background:var(--bg2);border-radius:var(--radius-xs);padding:10px;text-align:center}
.regime-stat-label{font-size:10px;color:var(--text3);text-transform:uppercase}
.regime-stat-value{font-family:'JetBrains Mono';font-size:14px;font-weight:600;margin-top:2px}

/* Heatmap */
.heat-row{display:flex;gap:3px;margin-bottom:6px;align-items:center}
.heat-label{width:30px;font-size:10px;color:var(--text3);text-align:right;margin-right:4px;font-family:'JetBrains Mono'}
.heat-cell{flex:1;height:28px;border-radius:3px;display:flex;align-items:center;justify-content:center;font-size:9px;font-family:'JetBrains Mono';font-weight:500;cursor:default;transition:.2s}
.heat-cell:hover{transform:scale(1.1);z-index:2}

/* Responsive */
@media(max-width:1200px){.stat-grid{grid-template-columns:repeat(3,1fr)}.grid-2,.grid-23{grid-template-columns:1fr}.grid-3{grid-template-columns:1fr 1fr}}
@media(max-width:768px){.stat-grid{grid-template-columns:repeat(2,1fr)}.grid-3{grid-template-columns:1fr}.header-right{display:none}}

/* Scrollbar */
::-webkit-scrollbar{width:6px;height:6px}
::-webkit-scrollbar-track{background:var(--bg)}
::-webkit-scrollbar-thumb{background:var(--border);border-radius:3px}

/* Activity Feed */
.activity-status{display:flex;align-items:center;gap:12px;padding:16px;background:var(--bg);border:1px solid var(--border);border-radius:var(--radius);margin-bottom:16px}
.status-indicator{width:12px;height:12px;border-radius:50%;flex-shrink:0}
.status-indicator.online{background:var(--green);box-shadow:0 0 8px rgba(16,185,129,.5)}
.status-indicator.scanning{background:var(--blue);box-shadow:0 0 8px rgba(59,130,246,.5);animation:pulse 1s infinite}
.status-indicator.paused{background:var(--yellow);box-shadow:0 0 8px rgba(245,158,11,.5)}
.status-indicator.offline{background:var(--red);box-shadow:0 0 4px rgba(239,68,68,.3)}
.status-indicator.trading{background:var(--green);box-shadow:0 0 12px rgba(16,185,129,.6);animation:pulse .8s infinite}
.status-text{flex:1}
.status-state{font-weight:700;font-size:15px}
.status-msg{font-size:12px;color:var(--text2);margin-top:2px}
.status-meta{font-size:11px;color:var(--text3);font-family:'JetBrains Mono'}
.event-feed{max-height:500px;overflow-y:auto}
.event-item{display:flex;gap:10px;padding:10px 14px;border-bottom:1px solid rgba(45,55,72,.4);font-size:13px;transition:background .2s}
.event-item:hover{background:rgba(59,130,246,.04)}
.event-time{font-family:'JetBrains Mono';font-size:11px;color:var(--text3);white-space:nowrap;min-width:56px}
.event-icon{width:22px;height:22px;border-radius:6px;display:flex;align-items:center;justify-content:center;font-size:11px;flex-shrink:0}
.event-icon.scan{background:var(--blue-bg);color:var(--blue)}
.event-icon.signal{background:var(--purple-bg);color:var(--purple)}
.event-icon.trade{background:var(--green-bg);color:var(--green)}
.event-icon.risk{background:var(--yellow-bg);color:var(--yellow)}
.event-icon.regime{background:var(--orange-bg);color:var(--orange)}
.event-icon.filter{background:var(--red-bg);color:var(--red)}
.event-icon.error{background:var(--red-bg);color:var(--red)}
.event-icon.system{background:var(--cyan-bg);color:var(--cyan)}
.event-msg{flex:1;line-height:1.4}
.event-level{display:inline-block;width:6px;height:6px;border-radius:50%;margin-right:6px}
.event-level.blocked{background:var(--red)}
.event-level.warning{background:var(--yellow)}
.event-level.success{background:var(--green)}
.event-level.info{background:var(--blue)}
.event-level.error{background:var(--red)}
.filter-chip{display:inline-flex;align-items:center;gap:6px;padding:6px 12px;background:var(--bg);border:1px solid var(--border);border-radius:20px;font-size:12px;color:var(--text2);margin:4px}
.filter-chip .dot{width:6px;height:6px;border-radius:50%;background:var(--yellow)}
.no-events{text-align:center;padding:40px;color:var(--text3);font-size:13px}

/* Loading */
.loading{text-align:center;padding:40px;color:var(--text3)}
.spinner{display:inline-block;width:24px;height:24px;border:3px solid var(--border);border-top-color:var(--blue);border-radius:50%;animation:spin .8s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}

/* Symbol bar */
.sym-bar{display:flex;gap:2px;height:6px;border-radius:3px;overflow:hidden;margin-top:8px}
.sym-bar-seg{transition:width .5s ease}

/* Tooltip */
[data-tip]{position:relative;cursor:help}
[data-tip]:hover::after{content:attr(data-tip);position:absolute;bottom:100%;left:50%;transform:translateX(-50%);background:var(--bg3);border:1px solid var(--border);padding:6px 10px;border-radius:6px;font-size:11px;white-space:nowrap;z-index:99;color:var(--text)}
</style>
</head>
<body>

<!-- Header -->
<div class="header">
<div class="container">
<div class="header-inner">
  <div class="logo">
    <div class="logo-icon">⚡</div>
    <div><h1>Trading Bot Pro</h1><span>v4.0 • Binance Futures • Live</span></div>
  </div>
  <div class="header-right">
    <div id="regimeBadge" class="regime-badge regime-UNKNOWN"><span>⏳</span> Loading...</div>
    <div style="display:flex;align-items:center;gap:8px"><div class="live-dot"></div><span style="font-size:12px;color:var(--green)">Live</span></div>
    <div class="clock" id="clock">--:--:--</div>
  </div>
</div>
</div>
</div>

<div class="container" style="padding-top:8px;padding-bottom:40px">

<!-- Tabs -->
<div class="tabs">
  <button class="tab active" data-tab="overview">📊 Overview</button>
  <button class="tab" data-tab="hourly">⏰ Hourly Reports</button>
  <button class="tab" data-tab="activity">🤖 Bot Activity</button>
  <button class="tab" data-tab="trades">📋 Trades</button>
  <button class="tab" data-tab="analytics">📈 Analytics</button>
  <button class="tab" data-tab="regime">🌐 Regime</button>
  <button class="tab" data-tab="ai">🧠 AI Engine</button>
  <button class="tab" data-tab="coingecko">🦎 CoinGecko</button>
  <button class="tab" data-tab="config">⚙️ Config</button>
</div>

<!-- TAB: Overview -->
<div class="tab-content active" id="tab-overview">
  <!-- Stat Cards -->
  <div class="stat-grid" id="statGrid">
    <div class="stat"><div class="stat-label">Balance</div><div class="stat-value" id="sBalance">--</div><div class="stat-sub" id="sAvailable">--</div></div>
    <div class="stat"><div class="stat-label">Today P&L</div><div class="stat-value" id="sTodayPnl">--</div><div class="stat-sub" id="sTodayTrades">--</div></div>
    <div class="stat"><div class="stat-label">Total P&L</div><div class="stat-value" id="sTotalPnl">--</div><div class="stat-sub" id="sTotalFees">--</div></div>
    <div class="stat"><div class="stat-label">Win Rate</div><div class="stat-value" id="sWinRate">--</div><div class="stat-sub" id="sWL">--</div></div>
    <div class="stat"><div class="stat-label">Profit Factor</div><div class="stat-value" id="sPF">--</div><div class="stat-sub" id="sExpectancy">--</div></div>
    <div class="stat"><div class="stat-label">Positions</div><div class="stat-value" id="sPositions">0</div><div class="stat-sub" id="sMaxPos">Max: 3</div></div>
  </div>

  <div class="grid-23">
    <!-- Equity Curve -->
    <div class="card">
      <div class="card-header"><div class="card-title">📈 Equity Curve</div><div id="eqBadge" class="badge badge-gray">--</div></div>
      <div class="card-body"><div class="chart-wrap"><canvas id="equityChart"></canvas></div></div>
    </div>
    <!-- Open Positions -->
    <div class="card">
      <div class="card-header"><div class="card-title">🟢 Open Positions</div></div>
      <div class="card-body" id="positionsBody"><div class="loading"><div class="spinner"></div></div></div>
    </div>
  </div>

  <!-- Recent Trades -->
  <div class="card">
    <div class="card-header"><div class="card-title">🕐 Recent Trades</div><div class="badge badge-blue" id="tradeCountBadge">--</div></div>
    <div class="card-body" style="padding:0;overflow-x:auto">
      <table>
        <thead><tr><th>Time</th><th>Symbol</th><th>Side</th><th>Entry</th><th>Exit</th><th>PnL $</th><th>PnL %</th><th>Hold</th></tr></thead>
        <tbody id="recentTrades"><tr><td colspan="8" style="text-align:center;color:var(--text3);padding:30px">Loading...</td></tr></tbody>
      </table>
    </div>
  </div>
</div>

<!-- TAB: Hourly Reports -->
<div class="tab-content" id="tab-hourly">
  <!-- Summary Cards -->
  <div class="stat-grid" id="hourlySummaryGrid">
    <div class="stat"><div class="stat-label">Snapshots</div><div class="stat-value" id="hrCount">--</div><div class="stat-sub" id="hrRange">--</div></div>
    <div class="stat"><div class="stat-label">Latest Balance</div><div class="stat-value" id="hrBalance">--</div><div class="stat-sub" id="hrMinMax">--</div></div>
    <div class="stat"><div class="stat-label">Hourly Trades</div><div class="stat-value" id="hrTotalTrades">--</div><div class="stat-sub" id="hrTotalPnl">--</div></div>
    <div class="stat"><div class="stat-label">Total Scans</div><div class="stat-value" id="hrScans">--</div><div class="stat-sub">Across all hours</div></div>
  </div>

  <!-- Balance Timeline Chart -->
  <div class="card">
    <div class="card-header">
      <div class="card-title">📈 Balance Timeline (Hourly)</div>
      <button onclick="captureNow()" style="background:var(--blue);color:#fff;border:none;padding:5px 14px;border-radius:6px;cursor:pointer;font-size:12px;font-weight:600">📸 Capture Now</button>
    </div>
    <div class="card-body"><div class="chart-wrap"><canvas id="hourlyBalanceChart"></canvas></div></div>
  </div>

  <div class="grid-2">
    <!-- Hourly PnL Bars -->
    <div class="card">
      <div class="card-header"><div class="card-title">💰 Hourly P&L</div></div>
      <div class="card-body"><div class="chart-wrap"><canvas id="hourlyPnlChart"></canvas></div></div>
    </div>
    <!-- Hourly Trades -->
    <div class="card">
      <div class="card-header"><div class="card-title">📊 Trades Per Hour</div></div>
      <div class="card-body"><div class="chart-wrap"><canvas id="hourlyTradesChart"></canvas></div></div>
    </div>
  </div>

  <!-- Hourly Table -->
  <div class="card">
    <div class="card-header"><div class="card-title">📋 Hourly Snapshot History</div><div class="badge badge-blue" id="hrTableCount">--</div></div>
    <div class="card-body" style="padding:0;overflow-x:auto">
      <table>
        <thead><tr><th>Hour (UTC)</th><th>Balance</th><th>Daily PnL</th><th>Hr Trades</th><th>Hr PnL</th><th>Positions</th><th>Unrealised</th><th>Regime</th><th>Scans</th></tr></thead>
        <tbody id="hourlyTableBody"><tr><td colspan="9" style="text-align:center;color:var(--text3);padding:30px">Loading...</td></tr></tbody>
      </table>
    </div>
  </div>
</div>

<!-- TAB: Bot Activity -->
<div class="tab-content" id="tab-activity">
  <!-- Bot Status -->
  <div class="activity-status" id="botStatus">
    <div class="status-indicator offline" id="statusDot"></div>
    <div class="status-text">
      <div class="status-state" id="statusState">OFFLINE</div>
      <div class="status-msg" id="statusMsg">Loading...</div>
    </div>
    <div class="status-meta" id="statusMeta">--</div>
  </div>

  <div class="grid-2">
    <!-- Active Filters -->
    <div class="card">
      <div class="card-header"><div class="card-title">🛡️ Active Filters & Rules</div><div class="badge badge-yellow" id="filterCount">--</div></div>
      <div class="card-body" id="filtersBody"><div class="loading">Loading...</div></div>
    </div>
    <!-- Scan Stats -->
    <div class="card">
      <div class="card-header"><div class="card-title">📡 Scan Statistics</div></div>
      <div class="card-body" id="scanStatsBody"><div class="loading">Loading...</div></div>
    </div>
  </div>

  <!-- Why Not Trading -->
  <div class="card">
    <div class="card-header">
      <div class="card-title">🚫 Why Not Trading — Recent Skips & Blocks</div>
      <div style="display:flex;gap:8px">
        <select id="eventFilter" style="background:var(--bg);color:var(--text);border:1px solid var(--border);padding:4px 8px;border-radius:6px;font-size:12px">
          <option value="all">All Events</option>
          <option value="blocked">Blocked Only</option>
          <option value="filter">Filter Skips</option>
          <option value="risk">Risk Blocks</option>
          <option value="signal">Signal Events</option>
          <option value="regime">Regime Blocks</option>
          <option value="trade">Trades</option>
          <option value="scan">Scans</option>
          <option value="system">System</option>
        </select>
      </div>
    </div>
    <div class="card-body" style="padding:0">
      <div class="event-feed" id="eventFeed"><div class="no-events">Loading activity...</div></div>
    </div>
  </div>
</div>

<!-- TAB: Trades -->
<div class="tab-content" id="tab-trades">
  <div class="card">
    <div class="card-header"><div class="card-title">📋 Full Trade History</div><div id="fullTradeCount" class="badge badge-blue">--</div></div>
    <div class="card-body" style="padding:0;overflow-x:auto">
      <table>
        <thead><tr><th>#</th><th>Opened</th><th>Closed</th><th>Symbol</th><th>Side</th><th>Entry</th><th>Exit</th><th>PnL $</th><th>PnL %</th><th>Fees</th><th>Hold</th></tr></thead>
        <tbody id="fullTrades"><tr><td colspan="11" style="text-align:center;color:var(--text3);padding:30px">Loading...</td></tr></tbody>
      </table>
    </div>
  </div>
</div>

<!-- TAB: Analytics -->
<div class="tab-content" id="tab-analytics">
  <div class="grid-2">
    <!-- Daily P&L -->
    <div class="card">
      <div class="card-header"><div class="card-title">📊 Daily P&L</div></div>
      <div class="card-body"><div class="chart-wrap"><canvas id="dailyChart"></canvas></div></div>
    </div>
    <!-- Win/Loss Distribution -->
    <div class="card">
      <div class="card-header"><div class="card-title">🎯 Win/Loss Distribution</div></div>
      <div class="card-body"><div class="chart-wrap"><canvas id="distChart"></canvas></div></div>
    </div>
  </div>
  <div class="grid-2">
    <!-- Symbol Performance -->
    <div class="card">
      <div class="card-header"><div class="card-title">🏆 Symbol Performance</div></div>
      <div class="card-body" style="padding:0;overflow-x:auto">
        <table>
          <thead><tr><th>Symbol</th><th>Trades</th><th>Win Rate</th><th>PnL</th></tr></thead>
          <tbody id="symbolTable"><tr><td colspan="4" style="text-align:center;color:var(--text3);padding:20px">Loading...</td></tr></tbody>
        </table>
      </div>
    </div>
    <!-- Hourly Heatmap -->
    <div class="card">
      <div class="card-header"><div class="card-title">🕐 Hourly P&L Heatmap (UTC)</div></div>
      <div class="card-body" id="heatmapBody"><div class="loading">Loading...</div></div>
    </div>
  </div>
  <!-- Key Metrics -->
  <div class="card">
    <div class="card-header"><div class="card-title">📐 Key Metrics</div></div>
    <div class="card-body">
      <div class="grid-3" id="metricsGrid"></div>
    </div>
  </div>
</div>

<!-- TAB: Regime -->
<div class="tab-content" id="tab-regime">
  <div class="grid-2">
    <div class="card">
      <div class="card-header"><div class="card-title">🌐 Market Regime (BTC Daily)</div></div>
      <div class="card-body" id="regimeBody"><div class="loading"><div class="spinner"></div></div></div>
    </div>
    <div class="card">
      <div class="card-header"><div class="card-title">📖 Regime Rules</div></div>
      <div class="card-body">
        <table>
          <thead><tr><th>Regime</th><th>Direction</th><th>Size</th><th>Description</th></tr></thead>
          <tbody>
            <tr><td><span class="badge badge-red">BEAR</span></td><td>Shorts ✅</td><td>100%</td><td>EMA50 < EMA200, price below EMA200</td></tr>
            <tr><td><span class="badge badge-green">BULL</span></td><td>Paused ⏸️</td><td>0%</td><td>EMA50 > EMA200, price above EMA200</td></tr>
            <tr><td><span class="badge badge-yellow">SIDEWAYS</span></td><td>Shorts ✅</td><td>70%</td><td>EMAs close, low ADX, mixed signals</td></tr>
            <tr><td><span class="badge badge-purple">VOLATILE</span></td><td>Shorts ✅</td><td>50%</td><td>High ATR ratio >1.8x, ADX >30</td></tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</div>

<!-- TAB: CoinGecko Market Intel -->
<div class="tab-content" id="tab-coingecko">
  <div class="grid-2">
    <div class="card">
      <div class="card-header"><div class="card-title">🌍 Global Market</div><div class="badge badge-blue" id="cgMarketBadge">--</div></div>
      <div class="card-body" id="cgGlobalBody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
    <div class="card">
      <div class="card-header"><div class="card-title">🔥 Trending Categories</div></div>
      <div class="card-body" id="cgCategoriesBody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
  </div>
  <div class="card" style="margin-top:16px">
    <div class="card-header"><div class="card-title">⭐ Trending Coins (Most Searched 24h)</div></div>
    <div class="card-body" id="cgTrendingBody">
      <div class="loading"><div class="spinner"></div></div>
    </div>
  </div>
  <div class="grid-2" style="margin-top:16px">
    <div class="card">
      <div class="card-header"><div class="card-title">🚀 Top Gainers</div></div>
      <div class="card-body" id="cgGainersBody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
    <div class="card">
      <div class="card-header"><div class="card-title">🔻 Top Losers</div></div>
      <div class="card-body" id="cgLosersBody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
  </div>
  <div class="card" style="margin-top:16px">
    <div class="card-header"><div class="card-title">🔍 Coin Research</div></div>
    <div class="card-body">
      <div style="display:flex;gap:8px;margin-bottom:12px">
        <input type="text" id="cgSearchInput" placeholder="Enter coin symbol (e.g. HYPE)" style="flex:1;padding:8px 12px;background:var(--bg2);border:1px solid var(--border);border-radius:6px;color:var(--text);font-family:inherit">
        <button onclick="cgScoreCoin()" style="padding:8px 16px;background:var(--blue);color:#fff;border:none;border-radius:6px;cursor:pointer;font-weight:600">Research</button>
      </div>
      <div id="cgScoreResult"></div>
    </div>
  </div>
</div>

<!-- TAB: Config -->
<div class="tab-content" id="tab-config">

<!-- TAB: AI Engine -->
<div class="tab-content" id="tab-ai">
  <!-- Row 1: Module Health + Ensemble Status -->
  <div class="grid-2">
    <div class="card">
      <div class="card-header"><div class="card-title">🔌 AI Module Health</div></div>
      <div class="card-body" id="aiModulesBody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
    <div class="card">
      <div class="card-header"><div class="card-title">🧠 AI Ensemble Status</div></div>
      <div class="card-body" id="aiStatusBody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
  </div>
  <!-- Row 2: Deep RL + Neural Networks -->
  <div class="grid-2">
    <div class="card">
      <div class="card-header"><div class="card-title">🤖 Deep Reinforcement Learning</div></div>
      <div class="card-body" id="aiDeepRLBody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
    <div class="card">
      <div class="card-header"><div class="card-title">🧪 Neural Networks</div></div>
      <div class="card-body" id="aiNeuralBody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
  </div>
  <!-- Row 3: Scalping + Meta-Controller -->
  <div class="grid-2">
    <div class="card">
      <div class="card-header"><div class="card-title">⚡ Scalping Strategies</div></div>
      <div class="card-body" id="aiScalpingBody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
    <div class="card">
      <div class="card-header"><div class="card-title">🎛️ Meta-Controller</div></div>
      <div class="card-body" id="aiMetaBody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
  </div>
  <!-- Row 4: Sentiment + ML Predictor -->
  <div class="grid-2">
    <div class="card">
      <div class="card-header"><div class="card-title">😱 Market Sentiment</div></div>
      <div class="card-body" id="aiSentimentBody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
    <div class="card">
      <div class="card-header"><div class="card-title">📊 ML Predictor</div></div>
      <div class="card-body" id="aiMLBody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
  </div>
  <!-- Row 5: RL Agent + GA -->
  <div class="grid-2">
    <div class="card">
      <div class="card-header"><div class="card-title">🎯 RL Adaptive Agent</div></div>
      <div class="card-body" id="aiRLBody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
    <div class="card">
      <div class="card-header"><div class="card-title">🧬 Genetic Optimizer</div></div>
      <div class="card-body" id="aiGABody">
        <div class="loading"><div class="spinner"></div></div>
      </div>
    </div>
  </div>
  <!-- Row 6: Signal Impact -->
  <div class="card">
    <div class="card-header"><div class="card-title">📈 AI Signal Impact</div></div>
    <div class="card-body" id="aiSignalBody">
      <div class="loading"><div class="spinner"></div></div>
    </div>
  </div>
</div>
  <div class="grid-2">
    <div class="card">
      <div class="card-header"><div class="card-title">⚙️ Bot Settings</div></div>
      <div class="card-body" id="settingsBody"><div class="loading">Loading...</div></div>
    </div>
    <div class="card">
      <div class="card-header"><div class="card-title">🛡️ Risk Parameters</div></div>
      <div class="card-body" id="riskBody"><div class="loading">Loading...</div></div>
    </div>
  </div>
</div>

</div>

<script>
// ── State ──
let data = null;
let equityChart = null, dailyChart = null, distChart = null;

// ── Clock ──
setInterval(() => {
  const now = new Date();
  document.getElementById('clock').textContent = now.toLocaleTimeString('en-US', {hour12:false, timeZone:'UTC'}) + ' UTC';
}, 1000);

// ── Tabs ──
document.querySelectorAll('.tab').forEach(t => t.addEventListener('click', () => {
  document.querySelectorAll('.tab').forEach(x => x.classList.remove('active'));
  document.querySelectorAll('.tab-content').forEach(x => x.classList.remove('active'));
  t.classList.add('active');
  document.getElementById('tab-' + t.dataset.tab).classList.add('active');
}));

// ── Helpers ──
const $ = id => document.getElementById(id);
const fmt = (n, d=2) => n != null ? n.toFixed(d) : '--';
const fmtPnl = (n, d=2) => n >= 0 ? '+$' + n.toFixed(d) : '-$' + Math.abs(n).toFixed(d);
const clr = n => n >= 0 ? 'green' : 'red';
const holdTime = (o, c) => {
  try { const ms = new Date(c) - new Date(o); const m = Math.floor(ms/60000); return m < 60 ? m+'m' : Math.floor(m/60)+'h '+m%60+'m'; } catch(e) { return '--'; }
};
const timeAgo = (ts) => {
  try {
    const ms = Date.now() - new Date(ts).getTime();
    const m = Math.floor(ms/60000);
    if (m < 1) return 'just now';
    if (m < 60) return m + 'm ago';
    const h = Math.floor(m/60);
    if (h < 24) return h + 'h ' + (m%60) + 'm ago';
    return Math.floor(h/24) + 'd ago';
  } catch(e) { return ''; }
};

// ── Chart Defaults ──
Chart.defaults.color = '#94a3b8';
Chart.defaults.borderColor = '#2d3748';
Chart.defaults.font.family = "'Inter', sans-serif";

// ── Equity Chart ──
function initEquityChart(eq) {
  const ctx = $('equityChart').getContext('2d');
  if (equityChart) equityChart.destroy();
  const labels = eq.map((_,i) => '#'+(i+1));
  const gradient = ctx.createLinearGradient(0, 0, 0, 280);
  const last = eq[eq.length-1] || 0;
  if (last >= 0) { gradient.addColorStop(0, 'rgba(16,185,129,.2)'); gradient.addColorStop(1, 'rgba(16,185,129,0)'); }
  else { gradient.addColorStop(0, 'rgba(239,68,68,.2)'); gradient.addColorStop(1, 'rgba(239,68,68,0)'); }
  equityChart = new Chart(ctx, {
    type: 'line',
    data: { labels, datasets: [{ data: eq, borderColor: last >= 0 ? '#10b981' : '#ef4444', backgroundColor: gradient, fill: true, tension: 0.3, pointRadius: 0, pointHoverRadius: 4, borderWidth: 2 }] },
    options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => '$' + c.parsed.y.toFixed(3) } } }, scales: { x: { display: false }, y: { grid: { color: '#1a2235' } } } }
  });
}

// ── Daily P&L Chart ──
function initDailyChart(daily) {
  const ctx = $('dailyChart').getContext('2d');
  if (dailyChart) dailyChart.destroy();
  dailyChart = new Chart(ctx, {
    type: 'bar',
    data: { labels: daily.map(d => d.date.slice(5)), datasets: [{ data: daily.map(d => d.pnl), backgroundColor: daily.map(d => d.pnl >= 0 ? 'rgba(16,185,129,.7)' : 'rgba(239,68,68,.7)'), borderRadius: 4, barPercentage: 0.7 }] },
    options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => '$' + c.parsed.y.toFixed(3) } } }, scales: { x: { grid: { display: false } }, y: { grid: { color: '#1a2235' } } } }
  });
}

// ── Distribution Chart ──
function initDistChart(trades) {
  const ctx = $('distChart').getContext('2d');
  if (distChart) distChart.destroy();
  const bins = {};
  for (let i = -15; i <= 25; i += 2.5) bins[i] = 0;
  trades.forEach(t => {
    const p = t.pnl_pct || 0;
    for (let b = -15; b <= 25; b += 2.5) { if (p >= b && p < b + 2.5) { bins[b]++; break; } }
  });
  const labels = Object.keys(bins).map(b => parseFloat(b).toFixed(1) + '%');
  const values = Object.values(bins);
  const colors = Object.keys(bins).map(b => parseFloat(b) >= 0 ? 'rgba(16,185,129,.6)' : 'rgba(239,68,68,.6)');
  distChart = new Chart(ctx, {
    type: 'bar',
    data: { labels, datasets: [{ data: values, backgroundColor: colors, borderRadius: 3, barPercentage: 0.9 }] },
    options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { x: { grid: { display: false }, ticks: { font: { size: 10 } } }, y: { grid: { color: '#1a2235' } } } }
  });
}

// ── Heatmap ──
function renderHeatmap(hourly) {
  const maxAbs = Math.max(0.001, ...hourly.map(h => Math.abs(h.pnl)));
  const rows = [hourly.slice(0,12), hourly.slice(12,24)];
  let html = '';
  rows.forEach((row, ri) => {
    html += '<div class="heat-row">';
    html += '<div class="heat-label">' + (ri === 0 ? '00-11' : '12-23') + '</div>';
    row.forEach(h => {
      const intensity = Math.min(1, Math.abs(h.pnl) / maxAbs);
      let bg, fg;
      if (h.pnl > 0) { bg = `rgba(16,185,129,${0.1 + intensity * 0.6})`; fg = intensity > 0.4 ? '#fff' : 'var(--green)'; }
      else if (h.pnl < 0) { bg = `rgba(239,68,68,${0.1 + intensity * 0.6})`; fg = intensity > 0.4 ? '#fff' : 'var(--red)'; }
      else { bg = 'var(--bg)'; fg = 'var(--text3)'; }
      html += `<div class="heat-cell" style="background:${bg};color:${fg}" title="${h.hour}:00 UTC | $${h.pnl.toFixed(3)} | ${h.count} trades">${h.hour}h</div>`;
    });
    html += '</div>';
  });
  $('heatmapBody').innerHTML = html;
}

// ── Main Update ──
async function update() {
  try {
    const r = await fetch('/api/overview');
    data = await r.json();
    const a = data.analytics || {};
    const s = data.settings || {};

    // Stats
    $('sBalance').textContent = '$' + fmt(data.balance);
    $('sAvailable').textContent = 'Available: $' + fmt(data.available);
    $('sTodayPnl').innerHTML = `<span class="${clr(data.today_pnl)}">${fmtPnl(data.today_pnl, 3)}</span>`;
    $('sTodayTrades').textContent = data.today_trades + ' trades today';
    $('sTotalPnl').innerHTML = `<span class="${clr(a.total_pnl||0)}">${fmtPnl(a.total_pnl||0, 3)}</span>`;
    $('sTotalFees').textContent = 'Fees: $' + fmt(a.total_fees||0, 3);
    $('sWinRate').innerHTML = `<span class="${(a.win_rate||0)>=50?'green':'yellow'}">${fmt(a.win_rate||0,1)}%</span>`;
    $('sWL').textContent = (a.wins||0) + 'W / ' + (a.losses||0) + 'L';
    $('sPF').textContent = fmt(a.profit_factor||0, 2);
    $('sExpectancy').textContent = 'Exp: $' + fmt(a.expectancy||0, 4);
    $('sPositions').textContent = (data.open_positions||[]).length;
    $('sMaxPos').textContent = 'Max: ' + (s.max_positions || 3);

    // Regime badge
    const rg = data.regime || {};
    const rb = $('regimeBadge');
    const icons = {BEAR:'🐻',BULL:'🐂',SIDEWAYS:'↔️',VOLATILE:'⚡',DISABLED:'⏸️',ERROR:'⚠️',UNKNOWN:'⏳'};
    rb.className = 'regime-badge regime-' + (rg.regime||'UNKNOWN');
    rb.innerHTML = `<span>${icons[rg.regime]||'?'}</span> ${rg.regime||'?'} ${rg.btc_price ? '• BTC $'+rg.btc_price.toLocaleString() : ''}`;

    // Equity chart
    if (a.equity_curve && a.equity_curve.length > 0) {
      initEquityChart(a.equity_curve);
      const last = a.equity_curve[a.equity_curve.length-1];
      $('eqBadge').className = 'badge ' + (last >= 0 ? 'badge-green' : 'badge-red');
      $('eqBadge').textContent = fmtPnl(last, 3);
    }

    // Open positions
    const positions = data.open_positions || [];
    if (positions.length === 0) {
      let emptyMsg = '<div style="text-align:center;padding:20px;color:var(--text3)"><div style="font-size:28px;margin-bottom:6px;opacity:.4">📭</div>No open positions';
      const lt = data.last_trade;
      if (lt) {
        const ago = lt.closed_at ? timeAgo(lt.closed_at) : '';
        emptyMsg += `<div style="margin-top:10px;font-size:12px;color:var(--text3)">Last trade: <span style="font-weight:600;color:var(--text2)">${lt.symbol} ${lt.side}</span> <span class="${clr(lt.pnl)}">${fmtPnl(lt.pnl,4)}</span>${ago ? ' • '+ago : ''}</div>`;
      }
      emptyMsg += `<div style="margin-top:6px;font-size:11px;color:var(--text3)">${data.total_trades||0} total trades | ${data.today_trades||0} today</div></div>`;
      $('positionsBody').innerHTML = emptyMsg;
    } else {
      $('positionsBody').innerHTML = positions.map(p => {
        const pnlPct = p.entry > 0 ? ((p.mark - p.entry) / p.entry * 100 * (p.side==='LONG'?1:-1)) : 0;
        return `<div class="pos-card">
          <div class="pos-header">
            <div class="pos-symbol"><span class="badge ${p.side==='LONG'?'badge-green':'badge-red'}">${p.side}</span> ${p.symbol}</div>
            <span class="mono ${clr(p.pnl)}" style="font-size:15px;font-weight:600">${fmtPnl(p.pnl,3)} (${pnlPct>=0?'+':''}${pnlPct.toFixed(2)}%)</span>
          </div>
          <div class="pos-grid">
            <div class="pos-item">Entry<span>${p.entry.toFixed(4)}</span></div>
            <div class="pos-item">Mark<span>${p.mark.toFixed(4)}</span></div>
            <div class="pos-item">Size<span>${p.size}</span></div>
            <div class="pos-item">Leverage<span>${p.leverage}x</span></div>
          </div>
        </div>`;
      }).join('');
    }

    // Recent trades (last 10)
    const tr = await fetch('/api/trades');
    const trades = await tr.json();
    $('tradeCountBadge').textContent = trades.length + ' total';
    $('fullTradeCount').textContent = trades.length + ' trades';

    const recent = trades.slice(0, 10);
    $('recentTrades').innerHTML = recent.length === 0
      ? '<tr><td colspan="8" style="text-align:center;color:var(--text3);padding:30px">No trades yet</td></tr>'
      : recent.map(t => `<tr>
          <td class="mono" style="font-size:11px">${(t.closed_at||'').slice(5,16).replace('T',' ')}</td>
          <td style="font-weight:600">${t.symbol}</td>
          <td><span class="badge ${t.side==='SHORT'?'badge-red':'badge-green'}">${t.side}</span></td>
          <td class="mono">${(t.entry_price||0).toFixed(4)}</td>
          <td class="mono">${(t.exit_price||0).toFixed(4)}</td>
          <td class="mono ${clr(t.pnl||0)}" style="font-weight:600">${fmtPnl(t.pnl||0,3)}</td>
          <td class="mono ${clr(t.pnl_pct||0)}">${(t.pnl_pct||0)>=0?'+':''}${(t.pnl_pct||0).toFixed(1)}%</td>
          <td class="mono">${holdTime(t.opened_at, t.closed_at)}</td>
        </tr>`).join('');

    // Full trades table
    $('fullTrades').innerHTML = trades.length === 0
      ? '<tr><td colspan="11" style="text-align:center;color:var(--text3);padding:30px">No trades yet</td></tr>'
      : trades.map((t, i) => `<tr>
          <td class="mono" style="color:var(--text3)">${trades.length - i}</td>
          <td class="mono" style="font-size:11px">${(t.opened_at||'').slice(0,16).replace('T',' ')}</td>
          <td class="mono" style="font-size:11px">${(t.closed_at||'').slice(0,16).replace('T',' ')}</td>
          <td style="font-weight:600">${t.symbol}</td>
          <td><span class="badge ${t.side==='SHORT'?'badge-red':'badge-green'}">${t.side}</span></td>
          <td class="mono">${(t.entry_price||0).toFixed(4)}</td>
          <td class="mono">${(t.exit_price||0).toFixed(4)}</td>
          <td class="mono ${clr(t.pnl||0)}" style="font-weight:600">${fmtPnl(t.pnl||0,3)}</td>
          <td class="mono ${clr(t.pnl_pct||0)}">${(t.pnl_pct||0)>=0?'+':''}${(t.pnl_pct||0).toFixed(1)}%</td>
          <td class="mono" style="color:var(--text3)">${(t.fees||0).toFixed(4)}</td>
          <td class="mono">${holdTime(t.opened_at, t.closed_at)}</td>
        </tr>`).join('');

    // Analytics tab
    if (a.daily_pnl && a.daily_pnl.length > 0) initDailyChart(a.daily_pnl);
    if (trades.length > 0) initDistChart(trades);
    if (a.hourly) renderHeatmap(a.hourly);

    // Symbol table
    if (a.symbol_stats) {
      $('symbolTable').innerHTML = a.symbol_stats.map(s => `<tr>
        <td style="font-weight:600">${s.symbol}</td>
        <td class="mono">${s.trades}</td>
        <td class="mono ${s.win_rate>=50?'green':'red'}">${s.win_rate}%</td>
        <td class="mono ${clr(s.pnl)}" style="font-weight:600">${fmtPnl(s.pnl,3)}</td>
      </tr>`).join('');
    }

    // Key metrics
    $('metricsGrid').innerHTML = [
      ['Max Drawdown', '$'+fmt(a.max_drawdown||0,3), 'red'],
      ['Avg Hold Time', fmt(a.avg_hold_min||0,1)+' min', 'blue'],
      ['Max Consec Wins', a.max_consec_wins||0, 'green'],
      ['Max Consec Losses', a.max_consec_losses||0, 'red'],
      ['Breakeven Exits', (a.tiny_wins||0)+' ($'+fmt(a.tiny_wins_pnl||0,3)+')', 'yellow'],
      ['Full TP Exits', a.full_wins||0, 'green'],
      ['Gross Profit', '$'+fmt(a.gross_profit||0,3), 'green'],
      ['Gross Loss', '$'+fmt(a.gross_loss||0,3), 'red'],
      ['Avg Win', '$'+fmt(a.avg_win||0,4), 'green'],
      ['Avg Loss', '$'+fmt(a.avg_loss||0,4), 'red'],
      ['Total Fees', '$'+fmt(a.total_fees||0,3), 'yellow'],
      ['Total Trades', a.total_trades||0, 'blue'],
    ].map(([label, val, c]) => `<div class="stat" style="padding:12px">
      <div class="stat-label">${label}</div>
      <div class="stat-value ${c}" style="font-size:16px">${val}</div>
    </div>`).join('');

    // Regime tab
    const rgd = data.regime || {};
    $('regimeBody').innerHTML = `
      <div class="regime-panel">
        <div class="regime-title ${clr(rgd.trend_strength||0)}">${rgd.regime||'--'}</div>
        <div class="regime-sub">Confidence: ${rgd.confidence||0}% • Updated: ${rgd.last_updated ? new Date(rgd.last_updated).toLocaleTimeString() : '--'}</div>
        <div class="regime-stats">
          <div class="regime-stat"><div class="regime-stat-label">BTC Price</div><div class="regime-stat-value">$${(rgd.btc_price||0).toLocaleString()}</div></div>
          <div class="regime-stat"><div class="regime-stat-label">Trend</div><div class="regime-stat-value ${clr(rgd.trend_strength||0)}">${fmt(rgd.trend_strength||0,2)}</div></div>
          <div class="regime-stat"><div class="regime-stat-label">EMA50</div><div class="regime-stat-value">$${(rgd.ema50||0).toLocaleString()}</div></div>
          <div class="regime-stat"><div class="regime-stat-label">EMA200</div><div class="regime-stat-value">$${(rgd.ema200||0).toLocaleString()}</div></div>
          <div class="regime-stat"><div class="regime-stat-label">ADX</div><div class="regime-stat-value">${fmt(rgd.adx||0,1)}</div></div>
          <div class="regime-stat"><div class="regime-stat-label">Size Mult</div><div class="regime-stat-value">${((rgd.size_mult||0)*100).toFixed(0)}%</div></div>
          <div class="regime-stat"><div class="regime-stat-label">Longs</div><div class="regime-stat-value ${rgd.allow_longs?'green':'red'}">${rgd.allow_longs?'✅ Allowed':'❌ Blocked'}</div></div>
          <div class="regime-stat"><div class="regime-stat-label">Shorts</div><div class="regime-stat-value ${rgd.allow_shorts?'green':'red'}">${rgd.allow_shorts?'✅ Allowed':'❌ Blocked'}</div></div>
        </div>
      </div>`;

    // Config tab
    $('settingsBody').innerHTML = [
      ['Strategy', 'Multi-Factor Momentum v' + (s.strategy_version||'?')],
      ['Leverage', (s.leverage||'?') + 'x'],
      ['Stop Loss', (s.sl_pct||'?') + '%'],
      ['Take Profit', (s.tp_pct||'?') + '%'],
      ['Breakeven At', (s.breakeven_pct||'?') + '%'],
      ['Min Signal', s.min_signal||'?'],
      ['Min Signal (Volatile)', s.min_signal_volatile||'?'],
      ['Cooldown', (s.cooldown_min||'?') + ' min'],
      ['Regime Enabled', s.regime_enabled ? '✅ Yes' : '❌ No'],
      ['Bull Action', s.regime_bull_action||'?'],
      ['Shorts Only', s.shorts_only ? '✅ Yes (legacy)' : '❌ No'],
    ].map(([l,v]) => `<div class="setting-row"><span class="setting-label">${l}</span><span class="setting-value">${v}</span></div>`).join('');

    $('riskBody').innerHTML = [
      ['Risk Per Trade', (s.risk_per_trade||'?') + '%'],
      ['Max Positions', s.max_positions||'?'],
      ['Daily Loss Limit', '5.0%'],
      ['Daily Profit Target', '5.0%'],
      ['Trailing Stop', 'Disabled'],
      ['Adaptive SL', 'Disabled'],
    ].map(([l,v]) => `<div class="setting-row"><span class="setting-label">${l}</span><span class="setting-value">${v}</span></div>`).join('');

  } catch(e) {
    console.error('Update error:', e);
  }
}

// ── Activity Feed ──
const eventIcons = {scan:'📡',signal:'📊',trade:'✅',risk:'🛡️',regime:'🌐',filter:'🚫',error:'⚠️',system:'⚙️'};
let activityFilter = 'all';

$('eventFilter').addEventListener('change', e => {
  activityFilter = e.target.value;
  updateActivity();
});

async function updateActivity() {
  try {
    const r = await fetch('/api/activity');
    const act = await r.json();
    const status = act.status || {};
    const events = act.events || [];

    // Status indicator
    const stateClass = (status.state||'OFFLINE').toLowerCase();
    $('statusDot').className = 'status-indicator ' + stateClass;
    $('statusState').textContent = status.state || 'OFFLINE';
    $('statusState').className = 'status-state ' + ({ONLINE:'green',SCANNING:'blue',TRADING:'green',PAUSED:'yellow',OFFLINE:'red'}[status.state] || 'red');
    $('statusMsg').textContent = status.message || 'No status available';

    const since = status.since ? new Date(status.since) : null;
    const scanCount = status.scan_count || 0;
    const lastScan = status.last_scan_time ? new Date(status.last_scan_time).toLocaleTimeString('en-US',{hour12:false,timeZone:'UTC'}) : '--';
    $('statusMeta').innerHTML = `Scans: ${scanCount} • Last scan: ${lastScan} UTC`;

    // Active filters
    const filters = status.active_filters || [];
    $('filterCount').textContent = filters.length + ' active';
    if (filters.length === 0) {
      $('filtersBody').innerHTML = '<div style="text-align:center;padding:20px;color:var(--text3)">No active filters reported yet.<br>Start the bot to see active rules.</div>';
    } else {
      $('filtersBody').innerHTML = filters.map(f => `<div class="filter-chip"><span class="dot"></span>${f}</div>`).join('');
    }

    // Scan stats
    $('scanStatsBody').innerHTML = [
      ['Bot State', status.state || 'OFFLINE'],
      ['Total Scans', scanCount],
      ['Pairs Scanned', status.pairs_scanned || 0],
      ['Last Scan', lastScan + ' UTC'],
      ['Status Since', since ? since.toLocaleTimeString('en-US',{hour12:false,timeZone:'UTC'})+' UTC' : '--'],
    ].map(([l,v]) => `<div class="setting-row"><span class="setting-label">${l}</span><span class="setting-value">${v}</span></div>`).join('');

    // Event feed
    let filtered = events;
    if (activityFilter === 'blocked') {
      filtered = events.filter(e => e.level === 'blocked');
    } else if (activityFilter !== 'all') {
      filtered = events.filter(e => e.category === activityFilter);
    }

    // Show most recent first, limit to 100
    filtered = filtered.slice().reverse().slice(0, 100);

    if (filtered.length === 0) {
      $('eventFeed').innerHTML = `<div class="no-events">
        <div style="font-size:28px;margin-bottom:8px;opacity:.4">📭</div>
        ${events.length === 0 ? 'No activity yet. Start the bot to see live updates.' : 'No events match the selected filter.'}
      </div>`;
    } else {
      $('eventFeed').innerHTML = filtered.map(ev => {
        const t = new Date(ev.timestamp);
        const timeStr = t.toLocaleTimeString('en-US',{hour12:false,timeZone:'UTC'}).slice(0,5);
        const icon = eventIcons[ev.category] || '•';
        return `<div class="event-item">
          <div class="event-time">${timeStr}</div>
          <div class="event-icon ${ev.category||'system'}">${icon}</div>
          <div class="event-msg"><span class="event-level ${ev.level||'info'}"></span>${ev.message}</div>
        </div>`;
      }).join('');
    }

  } catch(e) {
    console.error('Activity update error:', e);
  }
}

// ── Init ──
update();
updateActivity();
updateAI();
updateHourly();
setInterval(update, 10000);
setInterval(updateActivity, 5000);
setInterval(updateAI, 15000);
setInterval(updateHourly, 60000);

// ── Hourly Reports Tab ──
let hourlyBalChart = null, hourlyPnlBarChart = null, hourlyTradesBarChart = null;

async function captureNow() {
  try {
    const r = await fetch('/api/hourly/capture');
    const d = await r.json();
    if (d.ok) { updateHourly(); }
  } catch(e) { console.error('Capture error:', e); }
}

async function updateHourly() {
  try {
    const r = await fetch('/api/hourly?limit=48');
    const d = await r.json();
    const reports = d.reports || [];
    const summary = d.summary || {};

    // Summary cards
    $('hrCount').textContent = summary.count || 0;
    $('hrRange').textContent = summary.first && summary.last ? summary.first.slice(5) + ' - ' + summary.last.slice(5) : '--';
    $('hrBalance').textContent = '$' + fmt(summary.latest_balance || 0);
    $('hrMinMax').textContent = summary.min_balance ? 'Min: $' + fmt(summary.min_balance) + ' / Max: $' + fmt(summary.max_balance) : '--';
    $('hrTotalTrades').textContent = summary.total_hour_trades || 0;
    $('hrTotalPnl').innerHTML = '<span class="' + clr(summary.total_hour_pnl||0) + '">' + fmtPnl(summary.total_hour_pnl||0, 4) + '</span>';
    $('hrScans').textContent = summary.total_scans || 0;
    $('hrTableCount').textContent = reports.length + ' snapshots';

    if (reports.length === 0) {
      $('hourlyTableBody').innerHTML = '<tr><td colspan="9" style="text-align:center;color:var(--text3);padding:30px">No hourly snapshots yet. The bot captures a snapshot every hour.</td></tr>';
      return;
    }

    // Balance timeline chart
    const labels = reports.map(r => r.hour ? r.hour.slice(5,13) : '');
    const balData = reports.map(r => r.balance);
    const ctx1 = $('hourlyBalanceChart').getContext('2d');
    if (hourlyBalChart) hourlyBalChart.destroy();
    const gradient = ctx1.createLinearGradient(0,0,0,280);
    gradient.addColorStop(0,'rgba(59,130,246,.25)');
    gradient.addColorStop(1,'rgba(59,130,246,0)');
    hourlyBalChart = new Chart(ctx1, {
      type:'line',
      data:{labels, datasets:[{data:balData, borderColor:'#3b82f6', backgroundColor:gradient, fill:true, tension:0.3, pointRadius:3, pointBackgroundColor:'#3b82f6', pointHoverRadius:5, borderWidth:2}]},
      options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>'$'+c.parsed.y.toFixed(2)}}},scales:{x:{grid:{display:false},ticks:{maxRotation:45,font:{size:10}}},y:{grid:{color:'#1a2235'}}}}
    });

    // Hourly PnL bar chart
    const pnlData = reports.map(r => r.hour_pnl || 0);
    const ctx2 = $('hourlyPnlChart').getContext('2d');
    if (hourlyPnlBarChart) hourlyPnlBarChart.destroy();
    hourlyPnlBarChart = new Chart(ctx2, {
      type:'bar',
      data:{labels, datasets:[{data:pnlData, backgroundColor:pnlData.map(v=>v>=0?'rgba(16,185,129,.7)':'rgba(239,68,68,.7)'), borderRadius:3, barPercentage:0.8}]},
      options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>'$'+c.parsed.y.toFixed(4)}}},scales:{x:{grid:{display:false},ticks:{maxRotation:45,font:{size:10}}},y:{grid:{color:'#1a2235'}}}}
    });

    // Trades per hour bar chart
    const trData = reports.map(r => r.hour_trades || 0);
    const ctx3 = $('hourlyTradesChart').getContext('2d');
    if (hourlyTradesBarChart) hourlyTradesBarChart.destroy();
    hourlyTradesBarChart = new Chart(ctx3, {
      type:'bar',
      data:{labels, datasets:[{data:trData, backgroundColor:'rgba(139,92,246,.6)', borderRadius:3, barPercentage:0.8}]},
      options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false}},scales:{x:{grid:{display:false},ticks:{maxRotation:45,font:{size:10}}},y:{grid:{color:'#1a2235'},ticks:{stepSize:1}}}}
    });

    // Table (most recent first)
    const rev = reports.slice().reverse();
    $('hourlyTableBody').innerHTML = rev.map(r => {
      const dpnlCls = clr(r.daily_pnl||0);
      const hpnlCls = clr(r.hour_pnl||0);
      return '<tr>' +
        '<td class="mono" style="font-size:11px">' + (r.hour||'').slice(5) + '</td>' +
        '<td class="mono" style="font-weight:600">$' + fmt(r.balance) + '</td>' +
        '<td class="mono ' + dpnlCls + '">' + fmtPnl(r.daily_pnl||0,4) + '</td>' +
        '<td class="mono">' + (r.hour_trades||0) + '</td>' +
        '<td class="mono ' + hpnlCls + '">' + fmtPnl(r.hour_pnl||0,4) + '</td>' +
        '<td class="mono">' + (r.open_positions||0) + '</td>' +
        '<td class="mono ' + clr(r.unrealised_pnl||0) + '">' + fmtPnl(r.unrealised_pnl||0,4) + '</td>' +
        '<td><span class="badge badge-' + ({'BEAR':'red','BULL':'green','SIDEWAYS':'yellow','VOLATILE':'purple'}[r.regime]||'gray') + '">' + (r.regime||'--') + '</span></td>' +
        '<td class="mono">' + (r.scans||0) + '</td>' +
        '</tr>';
    }).join('');

  } catch(e) {
    console.error('Hourly update error:', e);
  }
}

// ── AI Engine Tab ──
async function updateAI() {
  try {
    const res = await fetch('/api/ai');
    const ai = await res.json();

    if (!ai.enabled) {
      $('aiModulesBody').innerHTML = '<div style="color:#ef4444;text-align:center;padding:20px;font-size:16px">AI modules not available<br><span style="font-size:12px;color:#94a3b8">Error: '+(ai.error||'unknown')+'</span></div>';
      ['aiStatusBody','aiDeepRLBody','aiNeuralBody','aiScalpingBody','aiMetaBody','aiSentimentBody','aiMLBody','aiRLBody','aiGABody','aiSignalBody'].forEach(id => {
        const el = $(id); if(el) el.innerHTML = '<div style="color:#475569;text-align:center;padding:12px">--</div>';
      });
      return;
    }

    // ── Module Health Grid ──
    const mods = ai.modules || {};
    const modGroups = [
      {label:'Core', items:[
        {name:'AIEnsembleStrategy', k:'AIEnsembleStrategy'},
        {name:'FeatureEngine', k:'FeatureEngine'},
        {name:'MLPredictor', k:'MLPredictor'},
        {name:'AdaptiveAgent', k:'AdaptiveAgent'},
      ]},
      {label:'Advanced', items:[
        {name:'GeneticOptimizer', k:'GeneticOptimizer'},
        {name:'SentimentAnalyzer', k:'SentimentAnalyzer'},
        {name:'MetaController', k:'MetaController'},
      ]},
      {label:'Deep RL', items:[
        {name:'DQN Agent', k:'DQNAgent'},
        {name:'PPO Agent', k:'PPOAgent'},
      ]},
      {label:'Neural Nets', items:[
        {name:'LSTM Predictor', k:'LSTMPredictor'},
        {name:'CNN Patterns', k:'CNNPredictor'},
        {name:'MTF Ensemble', k:'MTFEnsemble'},
      ]},
      {label:'Scalping', items:[
        {name:'Grid Scalper', k:'GridScalper'},
        {name:'Market Maker', k:'MarketMaker'},
        {name:'Momentum', k:'MomentumScalper'},
        {name:'Mean Reversion', k:'MeanReversionScalper'},
      ]},
    ];
    const totalMods = Object.keys(mods).length;
    const loadedMods = Object.values(mods).filter(v=>v).length;
    let modHtml = '<div style="margin-bottom:8px;display:flex;justify-content:space-between;align-items:center"><span style="color:#f0f0f0;font-weight:600">'+loadedMods+'/'+totalMods+' Loaded</span><span class="badge badge-'+(loadedMods===totalMods?'green':loadedMods>totalMods*0.6?'yellow':'red')+'">'+(loadedMods===totalMods?'ALL OK':loadedMods+' active')+'</span></div>';
    modHtml += '<div style="display:flex;gap:3px;height:8px;border-radius:4px;overflow:hidden;margin-bottom:12px">';
    Object.entries(mods).forEach(([k,v]) => { modHtml += '<div style="flex:1;background:'+(v?'#22c55e':'#ef4444')+'" title="'+k+': '+(v?'OK':'FAIL')+'"></div>'; });
    modHtml += '</div>';
    modGroups.forEach(g => {
      modHtml += '<div style="margin-bottom:6px"><div style="color:#64748b;font-size:10px;font-weight:600;text-transform:uppercase;margin-bottom:3px">'+g.label+'</div>';
      modHtml += '<div style="display:flex;flex-wrap:wrap;gap:4px">';
      g.items.forEach(i => {
        const ok = mods[i.k];
        modHtml += '<span style="font-size:11px;padding:2px 8px;border-radius:4px;background:'+(ok?'rgba(34,197,94,.15)':'rgba(239,68,68,.15)')+';color:'+(ok?'#22c55e':'#ef4444')+'">'+( ok?'\\u2713':'\\u2717')+' '+i.name+'</span>';
      });
      modHtml += '</div></div>';
    });
    $('aiModulesBody').innerHTML = modHtml;

    // ── Ensemble Status ──
    $('aiStatusBody').innerHTML = `
      <table>
        <tr><td style="color:#94a3b8">ML Predictor</td><td>${ai.ml_ready ? '<span class="badge badge-green">READY</span>' : '<span class="badge badge-yellow">TRAINING</span>'}</td></tr>
        <tr><td style="color:#94a3b8">RL Agent Outcomes</td><td style="color:#f0f0f0">${ai.rl_total_outcomes || 0}</td></tr>
        <tr><td style="color:#94a3b8">RL Exploration Rate</td><td style="color:#f0f0f0">${((ai.rl_exploration_rate||0)*100).toFixed(1)}%</td></tr>
        <tr><td style="color:#94a3b8">GA Best Fitness</td><td style="color:#f0f0f0">${ai.ga_best_fitness != null ? ai.ga_best_fitness : 'Not yet optimized'}</td></tr>
        <tr><td style="color:#94a3b8">Signals Analyzed</td><td style="color:#f0f0f0">${ai.signals_analyzed || 0}</td></tr>
      </table>
      <div style="margin-top:12px;padding:8px;background:#1a2235;border-radius:6px;font-size:11px;color:#94a3b8">
        <b style="color:#f0f0f0">How it works:</b> Rule-based signals (55%) are blended with ML predictions (25%), sentiment (10%), and RL agent approval (10%). AI can boost, reduce, or veto signals.
      </div>`;

    // ── Deep RL ──
    const drl = ai.deep_rl || {};
    const dqn = drl.dqn || {};
    const ppo = drl.ppo || {};
    $('aiDeepRLBody').innerHTML = `
      <table>
        <tr><td style="color:#94a3b8">DQN Agent</td><td>${dqn.available ? '<span class="badge badge-green">Available</span>' : '<span class="badge badge-red">Not Loaded</span>'}</td></tr>
        <tr><td style="color:#94a3b8">DQN Trained</td><td>${dqn.trained ? '<span class="badge badge-green">Yes</span>' : '<span class="badge badge-yellow">No</span>'}</td></tr>
        <tr><td style="color:#94a3b8">PPO Agent</td><td>${ppo.available ? '<span class="badge badge-green">Available</span>' : '<span class="badge badge-red">Not Loaded</span>'}</td></tr>
        <tr><td style="color:#94a3b8">PPO Trained</td><td>${ppo.trained ? '<span class="badge badge-green">Yes</span>' : '<span class="badge badge-yellow">No</span>'}</td></tr>
      </table>
      <div style="margin-top:12px;padding:8px;background:#1a2235;border-radius:6px;font-size:11px;color:#94a3b8">
        <b style="color:#f0f0f0">Deep RL:</b> DQN uses experience replay for discrete actions. PPO uses actor-critic with clipped objectives for continuous position sizing.
      </div>`;

    // ── Neural Networks ──
    const nn = ai.neural || {};
    $('aiNeuralBody').innerHTML = `
      <table>
        <tr><td style="color:#94a3b8">LSTM Price Predictor</td><td>${nn.lstm ? '<span class="badge badge-green">Available</span>' : '<span class="badge badge-red">Not Loaded</span>'}</td></tr>
        <tr><td style="color:#94a3b8">CNN Pattern Detector</td><td>${nn.cnn ? '<span class="badge badge-green">Available</span>' : '<span class="badge badge-red">Not Loaded</span>'}</td></tr>
        <tr><td style="color:#94a3b8">MTF Ensemble</td><td>${nn.mtf_ensemble ? '<span class="badge badge-green">Available</span>' : '<span class="badge badge-red">Not Loaded</span>'}</td></tr>
      </table>
      <div style="margin-top:12px;padding:8px;background:#1a2235;border-radius:6px;font-size:11px;color:#94a3b8">
        <b style="color:#f0f0f0">Neural Networks:</b> LSTM captures temporal dependencies, CNN detects chart patterns, MTF ensemble combines multi-timeframe predictions with attention weighting.
      </div>`;

    // ── Scalping Strategies ──
    const sc = ai.scalping || {};
    $('aiScalpingBody').innerHTML = `
      <div style="margin-bottom:8px;display:flex;justify-content:space-between"><span style="color:#94a3b8">Active Strategies</span><span style="color:#f0f0f0;font-weight:600">${sc.count||0}</span></div>
      <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px">
        ${(sc.available||[]).map(s => '<span style="padding:4px 10px;border-radius:6px;background:#1a2235;color:#a78bfa;font-size:12px;font-weight:500">' + s + '</span>').join('')}
        ${(sc.available||[]).length===0 ? '<span style="color:#475569;font-size:12px">None loaded</span>':''}
      </div>
      <div style="padding:8px;background:#1a2235;border-radius:6px;font-size:11px;color:#94a3b8">
        <b style="color:#f0f0f0">Scalping:</b> Grid places laddered orders, MarketMaker captures spread, Momentum rides short bursts, MeanReversion fades extremes.
      </div>`;

    // ── Meta-Controller ──
    const mc = ai.meta_controller || {};
    $('aiMetaBody').innerHTML = `
      <table>
        <tr><td style="color:#94a3b8">Status</td><td>${mc.available ? '<span class="badge badge-green">Active</span>' : '<span class="badge badge-red">Not Loaded</span>'}</td></tr>
        <tr><td style="color:#94a3b8">Role</td><td style="color:#f0f0f0">Regime-Aware Orchestrator</td></tr>
      </table>
      <div style="margin-top:12px;padding:8px;background:#1a2235;border-radius:6px;font-size:11px;color:#94a3b8">
        <b style="color:#f0f0f0">Meta-Controller:</b> Dynamically selects and weights sub-strategies based on detected market regime (trend/range/volatile). Allocates capital across strategy ensemble.
      </div>`;

    // ── Sentiment ──
    if (ai.sentiment) {
      const s = ai.sentiment;
      const fg = s.fear_greed_index || 50;
      const barColor = fg < 25 ? '#ef4444' : fg < 45 ? '#f59e0b' : fg < 55 ? '#94a3b8' : fg < 75 ? '#22c55e' : '#10b981';
      $('aiSentimentBody').innerHTML = `
        <div style="text-align:center;margin-bottom:12px">
          <div style="font-size:36px;font-weight:700;color:${barColor}">${fg}</div>
          <div style="color:#94a3b8">${s.label || 'Unknown'}</div>
        </div>
        <div style="background:#1a2235;border-radius:8px;height:10px;margin-bottom:12px;overflow:hidden">
          <div style="width:${fg}%;height:10px;background:${barColor};border-radius:8px;transition:width 0.5s"></div>
        </div>
        <table>
          <tr><td style="color:#94a3b8">Score</td><td style="color:#f0f0f0">${(s.score||0).toFixed(3)}</td></tr>
          <tr><td style="color:#94a3b8">Long/Short Ratio</td><td style="color:#f0f0f0">${(s.long_short_ratio||1).toFixed(2)}</td></tr>
          ${Object.entries(s.signals||{}).map(([k,v]) => '<tr><td style="color:#94a3b8">'+k+'</td><td><span class="badge badge-'+(v==='bullish'?'green':v==='bearish'?'red':'yellow')+'">'+v+'</span></td></tr>').join('')}
        </table>`;
    } else {
      $('aiSentimentBody').innerHTML = '<div style="color:#94a3b8;text-align:center;padding:16px">No sentiment data yet<br><span style="font-size:11px;color:#475569">Will populate on first trading cycle</span></div>';
    }

    // ── ML Predictor ──
    $('aiMLBody').innerHTML = ai.ml_ready ? `
      <table>
        <tr><td style="color:#94a3b8">Status</td><td><span class="badge badge-green">Active</span></td></tr>
        <tr><td style="color:#94a3b8">Models</td><td style="color:#f0f0f0">${(ai.ml_models||[]).join(', ') || 'N/A'}</td></tr>
        ${Object.entries(ai.ml_weights||{}).map(([k,v]) => '<tr><td style="color:#94a3b8">'+k+' weight</td><td style="color:#f0f0f0">'+v+'</td></tr>').join('')}
        <tr><td style="color:#94a3b8">Predictions Made</td><td style="color:#f0f0f0">${ai.ml_predictions||0}</td></tr>
      </table>` : `
      <div style="text-align:center;padding:16px">
        <div style="color:#f59e0b;font-size:18px;margin-bottom:8px">Awaiting Data</div>
        <div style="color:#94a3b8;font-size:12px">ML models (XGBoost + LightGBM + MLP) will auto-train<br>when 200+ candles of data are available</div>
      </div>`;

    // ── RL Agent ──
    const rl = ai.rl_report || {};
    const contexts = Object.entries(rl);
    $('aiRLBody').innerHTML = `
      <table>
        <tr><td style="color:#94a3b8">Total Outcomes</td><td style="color:#f0f0f0">${ai.rl_total_outcomes||0}</td></tr>
        <tr><td style="color:#94a3b8">Exploration</td><td style="color:#f0f0f0">${((ai.rl_exploration_rate||0.3)*100).toFixed(1)}%</td></tr>
        <tr><td style="color:#94a3b8">RL Decisions</td><td style="color:#f0f0f0">${ai.rl_decisions||0}</td></tr>
      </table>
      ${contexts.length > 0 ? `
        <div style="margin-top:12px;color:#94a3b8;font-weight:600;font-size:12px">Context Performance (Top 5)</div>
        <table style="margin-top:4px">
          <thead><tr><th style="text-align:left">Context</th><th>Win Rate</th><th>Obs</th></tr></thead>
          <tbody>
            ${contexts.slice(0,5).map(([ctx, info]) => `
              <tr>
                <td style="color:#94a3b8;font-size:11px">${ctx.length>24?ctx.substring(0,24)+'...':ctx}</td>
                <td style="color:#f0f0f0">${typeof info==='object'&&info.win_rate!=null?(info.win_rate*100).toFixed(0)+'%':'--'}</td>
                <td style="color:#f0f0f0">${typeof info==='object'?info.observations||'--':'--'}</td>
              </tr>`).join('')}
          </tbody>
        </table>` : '<div style="margin-top:8px;color:#94a3b8;font-size:12px">No context data yet -- trades needed to build RL memory</div>'}`;

    // ── GA Optimizer ──
    $('aiGABody').innerHTML = `
      <table>
        <tr><td style="color:#94a3b8">Best Fitness</td><td style="color:#f0f0f0">${ai.ga_best_fitness != null ? ai.ga_best_fitness : 'N/A'}</td></tr>
        <tr><td style="color:#94a3b8">Status</td><td>${ai.ga_best_fitness != null ? '<span class="badge badge-green">Optimized</span>' : '<span class="badge badge-yellow">Pending</span>'}</td></tr>
      </table>
      <div style="margin-top:12px;padding:8px;background:#1a2235;border-radius:6px;font-size:11px;color:#94a3b8">
        GA evolves strategy parameters (signal threshold, RSI levels, SL/TP %, EMA periods) every 6 hours using historical data with rolling window validation.
      </div>`;

    // ── Signal Impact ──
    $('aiSignalBody').innerHTML = `
      <table>
        <tr><td style="color:#94a3b8">Signals Analyzed</td><td style="color:#f0f0f0">${ai.signals_analyzed||0}</td></tr>
        <tr><td style="color:#94a3b8">Modified by AI</td><td style="color:#f59e0b">${ai.signals_modified||0}</td></tr>
        <tr><td style="color:#94a3b8">Boosted</td><td style="color:#22c55e">${ai.signals_boosted||0}</td></tr>
        <tr><td style="color:#94a3b8">Vetoed</td><td style="color:#ef4444">${ai.signals_vetoed||0}</td></tr>
      </table>
      ${ai.signals_analyzed > 0 ? `
        <div style="margin-top:12px">
          <div style="display:flex;gap:4px;height:24px;border-radius:6px;overflow:hidden">
            <div style="flex:${Math.max(ai.signals_boosted||0,1)};background:#22c55e" title="Boosted"></div>
            <div style="flex:${Math.max((ai.signals_analyzed||0)-(ai.signals_modified||0)-(ai.signals_vetoed||0),1)};background:#334155" title="Unchanged"></div>
            <div style="flex:${Math.max(ai.signals_vetoed||0,1)};background:#ef4444" title="Vetoed"></div>
          </div>
          <div style="display:flex;justify-content:space-between;margin-top:4px;font-size:10px;color:#94a3b8">
            <span>Boosted</span><span>Unchanged</span><span>Vetoed</span>
          </div>
        </div>` : '<div style="margin-top:8px;color:#475569;font-size:12px;text-align:center">No signals processed yet -- waiting for first trade cycle</div>'}`
  ;
  } catch(e) {
    console.error('AI update error:', e);
  }
}

// ── CoinGecko Tab ──
let cgLoaded = false;
async function updateCoinGecko() {
  try {
    const r = await fetch('/api/coingecko');
    const d = await r.json();
    if (d.error) { $('cgGlobalBody').innerHTML = '<div style="color:#ef4444;padding:12px">'+d.error+'</div>'; return; }

    // Global Market
    const g = d.global_market || {};
    const mc = (g.total_market_cap_usd||0)/1e12;
    const mcCh = g.market_cap_change_24h||0;
    const sentiment = mcCh > 2 ? 'BULLISH' : mcCh < -2 ? 'BEARISH' : 'NEUTRAL';
    const sentClr = mcCh > 2 ? 'green' : mcCh < -2 ? 'red' : 'yellow';
    $('cgMarketBadge').className = 'badge badge-'+sentClr;
    $('cgMarketBadge').textContent = sentiment;
    $('cgGlobalBody').innerHTML = `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
        <div class="info-row"><span class="info-label">Market Cap</span><span class="info-value mono">$${mc.toFixed(3)}T</span></div>
        <div class="info-row"><span class="info-label">24h Change</span><span class="info-value mono ${clr(mcCh)}">${mcCh>=0?'+':''}${mcCh.toFixed(2)}%</span></div>
        <div class="info-row"><span class="info-label">24h Volume</span><span class="info-value mono">$${((g.total_volume_usd||0)/1e9).toFixed(1)}B</span></div>
        <div class="info-row"><span class="info-label">BTC Dominance</span><span class="info-value mono">${(g.btc_dominance||0).toFixed(1)}%</span></div>
        <div class="info-row"><span class="info-label">ETH Dominance</span><span class="info-value mono">${(g.eth_dominance||0).toFixed(1)}%</span></div>
        <div class="info-row"><span class="info-label">Active Coins</span><span class="info-value mono">${(g.active_cryptocurrencies||0).toLocaleString()}</span></div>
      </div>`;

    // Categories
    const cats = d.trending_categories || [];
    $('cgCategoriesBody').innerHTML = cats.length ? cats.map(c => `
      <div style="display:flex;justify-content:space-between;align-items:center;padding:6px 0;border-bottom:1px solid var(--border)">
        <span style="font-weight:500">${c.name||''}</span>
        <div style="text-align:right">
          <span class="mono ${clr(c.market_cap_change_24h||0)}" style="font-weight:600">${(c.market_cap_change_24h||0)>=0?'+':''}${(c.market_cap_change_24h||0).toFixed(1)}%</span>
          <span style="color:var(--text3);font-size:11px;margin-left:8px">${c.coins_count||0} coins</span>
        </div>
      </div>`).join('') : '<div style="color:#475569;text-align:center;padding:12px">No data</div>';

    // Trending coins
    const trending = d.trending_coins || [];
    $('cgTrendingBody').innerHTML = trending.length ? `
      <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px">
      ${trending.map((c,i) => `
        <div style="background:var(--bg2);border:1px solid var(--border);border-radius:8px;padding:10px">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">
            <span style="font-weight:700;font-size:14px">#${i+1} ${c.symbol||''}</span>
            <span class="mono ${clr(c.price_change_24h||0)}" style="font-size:13px;font-weight:600">${(c.price_change_24h||0)>=0?'+':''}${(c.price_change_24h||0).toFixed(1)}%</span>
          </div>
          <div style="font-size:11px;color:var(--text2)">${c.name||''}</div>
          <div style="font-size:11px;color:var(--text3);margin-top:2px">Rank #${c.market_cap_rank||'?'} &bull; MCap: ${c.market_cap||'N/A'}</div>
        </div>`).join('')}
      </div>` : '<div style="color:#475569;text-align:center;padding:12px">No trending data</div>';

    // Gainers
    const gainers = d.top_gainers || [];
    $('cgGainersBody').innerHTML = gainers.length ? `<table class="table"><thead><tr><th>#</th><th>Symbol</th><th>Price</th><th>24h</th><th>7d</th><th>Vol</th></tr></thead><tbody>
      ${gainers.map((c,i) => `<tr>
        <td>${i+1}</td>
        <td style="font-weight:600">${c.symbol||''}</td>
        <td class="mono">$${c.price<1?(c.price||0).toFixed(4):(c.price||0).toFixed(2)}</td>
        <td class="mono ${clr(c.change_24h||0)}">${(c.change_24h||0)>=0?'+':''}${(c.change_24h||0).toFixed(1)}%</td>
        <td class="mono ${clr(c.change_7d||0)}">${(c.change_7d||0)>=0?'+':''}${(c.change_7d||0).toFixed(1)}%</td>
        <td class="mono">$${((c.volume_24h||0)/1e6).toFixed(0)}M</td>
      </tr>`).join('')}</tbody></table>` : '';

    // Losers
    const losers = d.top_losers || [];
    $('cgLosersBody').innerHTML = losers.length ? `<table class="table"><thead><tr><th>#</th><th>Symbol</th><th>Price</th><th>24h</th><th>7d</th><th>Vol</th></tr></thead><tbody>
      ${losers.map((c,i) => `<tr>
        <td>${i+1}</td>
        <td style="font-weight:600">${c.symbol||''}</td>
        <td class="mono">$${c.price<1?(c.price||0).toFixed(4):(c.price||0).toFixed(2)}</td>
        <td class="mono ${clr(c.change_24h||0)}">${(c.change_24h||0)>=0?'+':''}${(c.change_24h||0).toFixed(1)}%</td>
        <td class="mono ${clr(c.change_7d||0)}">${(c.change_7d||0)>=0?'+':''}${(c.change_7d||0).toFixed(1)}%</td>
        <td class="mono">$${((c.volume_24h||0)/1e6).toFixed(0)}M</td>
      </tr>`).join('')}</tbody></table>` : '';

    cgLoaded = true;
  } catch(e) { console.error('CoinGecko error:', e); }
}

async function cgScoreCoin() {
  const input = $('cgSearchInput');
  const sym = (input.value||'').trim().toUpperCase();
  if (!sym) return;
  $('cgScoreResult').innerHTML = '<div class="loading"><div class="spinner"></div></div>';
  try {
    const r = await fetch('/api/coingecko/score/'+sym);
    const d = await r.json();
    if (d.error) { $('cgScoreResult').innerHTML = '<div style="color:#ef4444;padding:8px">'+d.error+'</div>'; return; }
    const scClr = d.score >= 70 ? 'green' : d.score >= 50 ? 'yellow' : 'red';
    const verdict = d.score >= 70 ? 'STRONG BUY' : d.score >= 55 ? 'MODERATE' : d.score >= 40 ? 'WEAK' : 'AVOID';
    $('cgScoreResult').innerHTML = `
      <div style="background:var(--bg2);border:1px solid var(--border);border-radius:8px;padding:16px;margin-top:8px">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">
          <div><span style="font-size:20px;font-weight:800">${d.symbol||sym}</span> <span style="color:var(--text2)">${d.name||''}</span></div>
          <div style="text-align:right">
            <div style="font-size:28px;font-weight:800;color:var(--${scClr})">${(d.score||0).toFixed(0)}<span style="font-size:14px;color:var(--text3)">/100</span></div>
            <span class="badge badge-${scClr}">${verdict}</span>
          </div>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;font-size:12px">
          <div class="info-row"><span class="info-label">Price</span><span class="info-value mono">$${(d.price_usd||0).toFixed(d.price_usd<1?6:2)}</span></div>
          <div class="info-row"><span class="info-label">Market Cap</span><span class="info-value mono">$${((d.market_cap||0)/1e6).toFixed(1)}M</span></div>
          <div class="info-row"><span class="info-label">Rank</span><span class="info-value mono">#${d.market_cap_rank||'?'}</span></div>
          <div class="info-row"><span class="info-label">24h</span><span class="info-value mono ${clr(d.change_24h||0)}">${(d.change_24h||0)>=0?'+':''}${(d.change_24h||0).toFixed(2)}%</span></div>
          <div class="info-row"><span class="info-label">7d</span><span class="info-value mono ${clr(d.change_7d||0)}">${(d.change_7d||0)>=0?'+':''}${(d.change_7d||0).toFixed(2)}%</span></div>
          <div class="info-row"><span class="info-label">30d</span><span class="info-value mono ${clr(d.change_30d||0)}">${(d.change_30d||0)>=0?'+':''}${(d.change_30d||0).toFixed(2)}%</span></div>
          <div class="info-row"><span class="info-label">24h Volume</span><span class="info-value mono">$${((d.total_volume||0)/1e6).toFixed(1)}M</span></div>
          <div class="info-row"><span class="info-label">ATH</span><span class="info-value mono">$${(d.ath||0).toFixed(d.ath<1?6:2)}</span></div>
          <div class="info-row"><span class="info-label">From ATH</span><span class="info-value mono text-red">${(d.ath_change_pct||0).toFixed(1)}%</span></div>
          <div class="info-row"><span class="info-label">Twitter</span><span class="info-value mono">${(d.twitter_followers||0).toLocaleString()}</span></div>
          <div class="info-row"><span class="info-label">Reddit</span><span class="info-value mono">${(d.reddit_subscribers||0).toLocaleString()}</span></div>
          <div class="info-row"><span class="info-label">GitHub Commits/4w</span><span class="info-value mono">${d.github_commits_4w||0}</span></div>
        </div>
        ${d.categories ? '<div style="margin-top:8px;font-size:11px;color:var(--text3)">Categories: '+d.categories.slice(0,5).join(', ')+'</div>' : ''}
        ${d.description ? '<div style="margin-top:8px;font-size:11px;color:var(--text3);max-height:60px;overflow:hidden">'+d.description.substring(0,300)+'...</div>' : ''}
      </div>`;
  } catch(e) { $('cgScoreResult').innerHTML = '<div style="color:#ef4444;padding:8px">Error: '+e+'</div>'; }
}

// Load CoinGecko data when tab is clicked
document.querySelectorAll('.tab').forEach(btn => {
  btn.addEventListener('click', () => {
    if (btn.dataset.tab === 'coingecko' && !cgLoaded) updateCoinGecko();
  });
});
// Also refresh CoinGecko every 5 minutes if tab is active
setInterval(() => {
  const cgTab = document.getElementById('tab-coingecko');
  if (cgTab && cgTab.classList.contains('active')) updateCoinGecko();
}, 300000);
</script>
</body>
</html>'''


@app.route("/")
def index():
    return Response(DASHBOARD_HTML, content_type="text/html")


# ─── Run ─────────────────────────────────────────────────────────────────────

def run_dashboard(host="0.0.0.0", port=8080, debug=False):
    print("\n" + "=" * 55)
    print("  ⚡ Trading Bot Dashboard Pro v4.0")
    print("=" * 55)
    print(f"  🌐  http://localhost:{port}")
    print(f"  📊  Overview • Trades • Analytics • Regime • Config")
    print(f"  🔄  Auto-refresh every 10s")
    print("=" * 55 + "\n")
    app.run(host=host, port=port, debug=debug, threaded=True)


if __name__ == "__main__":
    run_dashboard(debug=True)
