#!/usr/bin/env python3
"""
Unified Trading Dashboard v6.0 — Multi-Agent Command Centre
=============================================================
Single-file dashboard combining backend data infrastructure with a
professional dark-terminal UI.  Serves the agent-driven trading bot.

Features:
  - SSE (Server-Sent Events) live push at 1 Hz
  - WebSocket-backed exchange cache (zero REST polling after seed)
  - Multi-Agent System status & auditor learning panel
  - BTC-Led regime, capital flow, strategy router display
  - 8-layer pipeline per-coin decision visualisation
  - Risk engine gauges, liquidation proximity monitor
  - Live positions with mark prices + funding rates
  - Trading controls (pause / resume / close / strategy switch)
  - CoinGecko market intelligence
  - Single route: http://localhost:8080/

Run:   python dashboard.py
Open:  http://localhost:8080/
"""
import os
import sys
import json
import math
import time
import threading
from datetime import datetime, timezone, timedelta
from collections import defaultdict
from queue import Queue, Empty

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from flask import Flask, jsonify, request, Response, stream_with_context
from config import settings
from utils.logger import get_logger

app = Flask(__name__)
logger = get_logger("dashboard")

# =============================================================================
# AUTHENTICATION
# =============================================================================

DASHBOARD_TOKEN = os.getenv("DASHBOARD_TOKEN", "")


def _check_auth():
    if not DASHBOARD_TOKEN:
        return True
    token = request.headers.get("X-Dashboard-Token") or request.args.get("token")
    return token == DASHBOARD_TOKEN


def require_auth(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if not _check_auth():
            return jsonify({"error": "Unauthorized"}), 401
        return f(*args, **kwargs)
    return decorated


# =============================================================================
# NUMERIC HELPERS
# =============================================================================

def _to_float(val, default=0.0):
    try:
        return float(val) if val is not None else default
    except Exception:
        return default


def _to_int(val, default=0):
    try:
        return int(float(val)) if val is not None else default
    except Exception:
        return default


# =============================================================================
# FILE PATHS
# =============================================================================

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
STATE_FILE = os.path.join(DATA_DIR, "risk_state.json")
EXCHANGE_SNAPSHOT_FILE = os.path.join(DATA_DIR, "exchange_live_snapshot.json")
APPROVED_HISTORY_FILE = os.path.join(DATA_DIR, "approved_trade_history.json")


# =============================================================================
# DATA LOADING
# =============================================================================

def _load_json(path: str, default=None):
    """Safely load a JSON file from data/ directory."""
    try:
        full = os.path.join(DATA_DIR, path) if not os.path.isabs(path) else path
        if os.path.exists(full):
            with open(full, encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return default if default is not None else {}


def load_risk_state() -> dict:
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"current_capital": 0, "trade_history": [], "last_updated": None}


def load_approved_history(limit: int = 200) -> list:
    try:
        if not os.path.exists(APPROVED_HISTORY_FILE):
            return []
        with open(APPROVED_HISTORY_FILE, "r", encoding="utf-8") as f:
            payload = json.load(f)
        entries = payload.get("entries", []) if isinstance(payload, dict) else []
        return entries[-limit:] if limit > 0 else entries
    except Exception:
        return []


def normalize_position(pos: dict) -> dict:
    raw_amt = pos.get("positionAmt")
    side = str(pos.get("side", "")).upper()
    if raw_amt is None:
        signed_size = _to_float(pos.get("size", 0.0))
        if side == "SHORT":
            signed_size = -abs(signed_size)
        elif side == "LONG":
            signed_size = abs(signed_size)
    else:
        signed_size = _to_float(raw_amt)
    resolved_side = "LONG" if signed_size > 0 else "SHORT"
    size = abs(signed_size)
    entry = _to_float(pos.get("entryPrice", pos.get("entry_price", 0.0)))
    mark = _to_float(pos.get("markPrice", pos.get("mark_price", 0.0)))
    pnl = _to_float(pos.get("unRealizedProfit", pos.get("unrealized_pnl", 0.0)))
    leverage = _to_int(pos.get("leverage", 5), 5)
    notional = _to_float(pos.get("notional", size * mark), size * mark)
    initial_margin = _to_float(pos.get("positionInitialMargin", pos.get("initialMargin", 0.0)))
    if initial_margin <= 0:
        if leverage > 0 and entry > 0 and size > 0:
            initial_margin = (size * entry) / leverage
        elif leverage > 0 and notional > 0:
            initial_margin = abs(notional) / leverage
    roi_pct = (pnl / initial_margin * 100.0) if initial_margin > 0 else 0.0
    return {
        "symbol": pos.get("symbol", "?"), "side": resolved_side, "size": size,
        "entry": entry, "mark": mark, "pnl": pnl, "leverage": leverage,
        "notional": abs(notional), "initial_margin": initial_margin,
        "roi_pct": roi_pct,
        "margin_type": pos.get("margin_type", pos.get("marginType", "ISOLATED")),
    }


def normalize_order(order: dict) -> dict:
    order_type = str(order.get("type", order.get("orderType", "UNKNOWN")))
    status = str(order.get("status", order.get("algoStatus", "UNKNOWN")))
    stop_price = _to_float(order.get("stopPrice", order.get("triggerPrice", 0.0)))
    price = _to_float(order.get("price", 0.0))
    qty = _to_float(order.get("origQty", order.get("quantity", 0.0)))
    is_algo = bool(order.get("isAlgoOrder", False) or order.get("algoId") is not None)
    reduce_only = bool(order.get("reduceOnly", False) or order.get("closePosition", False))
    return {
        "order_id": str(order.get("orderId", order.get("algoId", ""))),
        "symbol": order.get("symbol", "?"), "type": order_type,
        "side": str(order.get("side", "")).upper(), "status": status,
        "quantity": qty, "price": price, "stop_price": stop_price,
        "is_conditional": ("STOP" in order_type.upper()) or ("TAKE_PROFIT" in order_type.upper()) or is_algo,
        "is_algo": is_algo, "reduce_only": reduce_only,
        "working_type": order.get("workingType", ""),
        "time_in_force": order.get("timeInForce", ""),
    }


def persist_exchange_snapshot(snapshot: dict):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(EXCHANGE_SNAPSHOT_FILE, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def load_exchange_snapshot() -> dict:
    try:
        if os.path.exists(EXCHANGE_SNAPSHOT_FILE):
            with open(EXCHANGE_SNAPSHOT_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def compute_analytics(trades):
    if not trades:
        return {}
    wins = [t for t in trades if t.get("pnl", 0) > 0]
    losses = [t for t in trades if t.get("pnl", 0) <= 0]
    total_pnl = sum(t.get("pnl", 0) for t in trades)
    gross_profit = sum(t["pnl"] for t in wins) if wins else 0
    gross_loss = sum(t["pnl"] for t in losses) if losses else 0
    win_rate = (len(wins) / len(trades) * 100) if trades else 0
    avg_win = (gross_profit / len(wins)) if wins else 0
    avg_loss = (gross_loss / len(losses)) if losses else 0
    profit_factor = abs(gross_profit / gross_loss) if gross_loss else float("inf")
    expectancy = total_pnl / len(trades) if trades else 0
    max_consec_w = max_consec_l = curr_w = curr_l = 0
    for t in trades:
        if t.get("pnl", 0) > 0:
            curr_w += 1; curr_l = 0; max_consec_w = max(max_consec_w, curr_w)
        else:
            curr_l += 1; curr_w = 0; max_consec_l = max(max_consec_l, curr_l)
    equity = []
    running = 0
    for t in trades:
        running += t.get("pnl", 0); equity.append(round(running, 3))
    peak = max_dd = 0
    for v in equity:
        peak = max(peak, v); max_dd = max(max_dd, peak - v)
    by_symbol = defaultdict(lambda: {"trades": 0, "wins": 0, "pnl": 0.0})
    for t in trades:
        s = t.get("symbol", "?"); by_symbol[s]["trades"] += 1; by_symbol[s]["pnl"] += t.get("pnl", 0)
        if t.get("pnl", 0) > 0: by_symbol[s]["wins"] += 1
    symbol_stats = [{"symbol": sym, "trades": d["trades"], "pnl": round(d["pnl"], 3),
                     "win_rate": round((d["wins"] / d["trades"] * 100) if d["trades"] else 0, 1)}
                    for sym, d in sorted(by_symbol.items(), key=lambda x: x[1]["pnl"], reverse=True)]
    return {
        "total_trades": len(trades), "wins": len(wins), "losses": len(losses),
        "win_rate": round(win_rate, 1), "total_pnl": round(total_pnl, 3),
        "gross_profit": round(gross_profit, 3), "gross_loss": round(gross_loss, 3),
        "avg_win": round(avg_win, 4), "avg_loss": round(avg_loss, 4),
        "profit_factor": round(profit_factor, 2) if profit_factor != float("inf") else 999,
        "expectancy": round(expectancy, 4),
        "max_consec_wins": max_consec_w, "max_consec_losses": max_consec_l,
        "max_drawdown": round(max_dd, 3), "equity_curve": equity,
        "symbol_stats": symbol_stats,
    }


# =============================================================================
# EXCHANGE INSTANCE (lazy singleton)
# =============================================================================

def get_exchange():
    if not hasattr(get_exchange, "_inst"):
        try:
            from core.exchange import BinanceExchange
            get_exchange._inst = BinanceExchange()
        except Exception as e:
            logger.warning(f"Exchange init failed: {e}")
            get_exchange._inst = None
    return get_exchange._inst


# =============================================================================
# WEBSOCKET EXCHANGE CACHE  (zero REST after initial seed)
# =============================================================================

_ws_cache = {
    "balance": 0.0, "available": 0.0,
    "positions": {}, "open_orders": {}, "mark_prices": {},
    "last_update": 0, "ws_connected": False, "seed_done": False, "error": None,
}
_ws_cache_lock = threading.Lock()


def _unwrap_ws(msg):
    if isinstance(msg, dict) and "data" in msg:
        return msg["data"]
    return msg


def _on_user_data(msg):
    try:
        data = _unwrap_ws(msg)
        if not isinstance(data, dict):
            return
        event = data.get("e", "")
        if event == "ACCOUNT_UPDATE":
            a = data.get("a", {})
            with _ws_cache_lock:
                for b in a.get("B", []):
                    if b.get("a") == "USDT":
                        _ws_cache["balance"] = float(b.get("wb", 0))
                        _ws_cache["available"] = float(b.get("cw", 0))
                for p in a.get("P", []):
                    sym = p.get("s", "")
                    amt = float(p.get("pa", 0))
                    if abs(amt) > 0:
                        entry = float(p.get("ep", 0))
                        pnl_val = float(p.get("up", 0))
                        mark = _ws_cache["mark_prices"].get(sym, entry)
                        old = _ws_cache["positions"].get(sym, {})
                        lev = old.get("leverage", 5)
                        notional = abs(amt) * mark if mark > 0 else abs(amt) * entry
                        init_margin = notional / lev if lev > 0 else notional
                        roi = (pnl_val / init_margin * 100) if init_margin > 0 else 0
                        _ws_cache["positions"][sym] = {
                            "symbol": sym, "side": "LONG" if amt > 0 else "SHORT",
                            "size": abs(amt), "entry": entry, "mark": mark,
                            "pnl": pnl_val, "leverage": lev, "notional": abs(notional),
                            "initial_margin": init_margin, "roi_pct": roi,
                            "margin_type": p.get("mt", "ISOLATED"),
                        }
                    else:
                        _ws_cache["positions"].pop(sym, None)
                _ws_cache["last_update"] = time.time()
        elif event == "ORDER_TRADE_UPDATE":
            o = data.get("o", {})
            oid = str(o.get("i", ""))
            order_status = o.get("X", "")
            current_status = o.get("x", "")
            with _ws_cache_lock:
                if order_status == "NEW":
                    sp = float(o.get("sp", 0))
                    _ws_cache["open_orders"][oid] = {
                        "order_id": oid, "symbol": o.get("s", ""),
                        "type": o.get("o", ""), "side": o.get("S", ""),
                        "price": float(o.get("p", 0)), "stop_price": sp,
                        "qty": float(o.get("q", 0)), "status": current_status,
                        "reduce_only": o.get("R", False),
                        "is_conditional": sp > 0, "is_algo": False,
                    }
                elif current_status in ("FILLED", "CANCELED", "CANCELLED", "EXPIRED"):
                    _ws_cache["open_orders"].pop(oid, None)
                _ws_cache["last_update"] = time.time()
        elif event == "listenKeyExpired":
            with _ws_cache_lock:
                _ws_cache["ws_connected"] = False
    except Exception:
        pass


def _on_mark_price(msg):
    try:
        data = _unwrap_ws(msg)
        items = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
        with _ws_cache_lock:
            for item in items:
                if not isinstance(item, dict):
                    continue
                sym = item.get("s", "")
                price = float(item.get("p", 0))
                if not sym or price <= 0:
                    continue
                _ws_cache["mark_prices"][sym] = price
                pos = _ws_cache["positions"].get(sym)
                if pos:
                    pos["mark"] = price
                    entry = pos.get("entry", 0)
                    size = pos.get("size", 0)
                    if entry > 0 and size > 0:
                        pos["pnl"] = (price - entry) * size if pos.get("side") == "LONG" else (entry - price) * size
                        lev = pos.get("leverage", 5)
                        notional = size * price
                        pos["notional"] = notional
                        init_margin = notional / lev if lev > 0 else notional
                        pos["initial_margin"] = init_margin
                        pos["roi_pct"] = (pos["pnl"] / init_margin * 100) if init_margin > 0 else 0
    except Exception:
        pass


def _start_dashboard_websocket():
    time.sleep(4)
    try:
        ex = get_exchange()
        if not ex:
            time.sleep(30)
            ex = get_exchange()
            if not ex:
                return
        from binance import ThreadedWebsocketManager
        # ONE-TIME REST seed
        try:
            bal = ex.get_total_balance()
            avail = ex.get_usdt_balance()
            with _ws_cache_lock:
                _ws_cache["balance"] = bal; _ws_cache["available"] = avail
        except Exception:
            pass
        try:
            positions = ex.get_positions()
            with _ws_cache_lock:
                for p in positions:
                    np = normalize_position(p)
                    if np.get("size", 0) > 0:
                        _ws_cache["positions"][np["symbol"]] = np
        except Exception:
            pass
        try:
            raw_orders = ex.get_open_orders(include_algo=True)
            with _ws_cache_lock:
                for o in raw_orders:
                    no = normalize_order(o)
                    st = str(no.get("status", "")).upper()
                    if st not in ("FILLED", "CANCELED", "CANCELLED", "EXPIRED", "REJECTED"):
                        _ws_cache["open_orders"][no["order_id"]] = no
        except Exception:
            pass
        with _ws_cache_lock:
            _ws_cache["seed_done"] = True
        twm = ThreadedWebsocketManager(api_key=ex.api_key, api_secret=ex.api_secret)
        twm.start(); time.sleep(1)
        twm.start_futures_user_socket(callback=_on_user_data)
        twm.start_all_mark_price_socket(callback=_on_mark_price, fast=False)
        with _ws_cache_lock:
            _ws_cache["ws_connected"] = True
        logger.info("Dashboard WS operational - zero REST polling")
        while True:
            time.sleep(45)
            try:
                with _ws_cache_lock:
                    snap = {
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "source": "binance_futures_ws",
                        "balance": round(_ws_cache["balance"], 8),
                        "available": round(_ws_cache["available"], 8),
                        "open_positions": list(_ws_cache["positions"].values()),
                        "open_orders": list(_ws_cache["open_orders"].values()),
                        "counts": {
                            "open_positions": len(_ws_cache["positions"]),
                            "open_orders": len(_ws_cache["open_orders"]),
                        },
                    }
                persist_exchange_snapshot(snap)
            except Exception:
                pass
    except Exception as e:
        with _ws_cache_lock:
            _ws_cache["error"] = str(e)
        logger.error(f"Dashboard WS fatal: {e}")


_ws_thread = threading.Thread(target=_start_dashboard_websocket, daemon=True)
_ws_thread.start()


def _get_exchange_cache() -> dict:
    with _ws_cache_lock:
        return {
            "balance": _ws_cache["balance"], "available": _ws_cache["available"],
            "open_positions": list(_ws_cache["positions"].values()),
            "open_orders": sorted(_ws_cache["open_orders"].values(),
                                  key=lambda x: (not x.get("is_conditional", False), x.get("symbol", ""))),
            "last_refresh": _ws_cache["last_update"],
            "ws_connected": _ws_cache["ws_connected"], "error": _ws_cache["error"],
        }


def _get_ws_health() -> dict:
    with _ws_cache_lock:
        connected = _ws_cache.get("ws_connected", False)
        last = _ws_cache.get("last_update", 0)
        age = time.time() - last if last > 0 else -1
        return {
            "connected": connected, "stream_count": 2 if connected else 0,
            "last_update_age_s": round(age, 1),
            "cached_positions": len(_ws_cache.get("positions", {})),
            "cached_prices": len(_ws_cache.get("mark_prices", {})),
        }


# =============================================================================
# SSE BROADCASTER (1 Hz push)
# =============================================================================

class SSEBroadcaster:
    def __init__(self, max_clients: int = 50):
        self._clients: list = []
        self._lock = threading.Lock()
        self._max_clients = max_clients

    def register(self) -> Queue:
        q = Queue(maxsize=100)
        with self._lock:
            while len(self._clients) >= self._max_clients:
                old = self._clients.pop(0)
                try: old.put_nowait(None)
                except Exception: pass
            self._clients.append(q)
        return q

    def unregister(self, q: Queue):
        with self._lock:
            try: self._clients.remove(q)
            except ValueError: pass

    def broadcast(self, event: str, data: dict):
        msg = f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"
        with self._lock:
            dead = []
            for q in self._clients:
                try: q.put_nowait(msg)
                except Exception: dead.append(q)
            for q in dead:
                try: self._clients.remove(q)
                except Exception: pass

    @property
    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)


sse = SSEBroadcaster()


def _start_sse_publisher():
    def _run():
        while True:
            try:
                if sse.client_count == 0:
                    time.sleep(2); continue
                data = {}
                with _ws_cache_lock:
                    data["prices"] = {s: round(p, 6) for s, p in _ws_cache.get("mark_prices", {}).items() if p > 0}
                data["ws_health"] = _get_ws_health()
                data["risk"] = _load_json("risk_state.json")
                data["strategy"] = _load_json("strategy_orchestrator_state.json")
                data["btc_regime"] = _load_json("btc_regime_state.json")
                data["capital_flow"] = _load_json("capital_flow_state.json")
                data["strategy_router"] = _load_json("strategy_router_state.json")
                engine = _load_json("engine_status.json")
                if engine:
                    data["engine"] = engine
                activity = _load_json("bot_activity.json")
                if activity:
                    data["activity"] = activity.get("events", [])[-30:]
                    data["bot_status"] = activity.get("status", {})
                data["server_time"] = datetime.now(timezone.utc).isoformat()
                sse.broadcast("update", data)
                time.sleep(1)
            except Exception as e:
                logger.error(f"SSE publisher error: {e}")
                time.sleep(5)
    threading.Thread(target=_run, daemon=True, name="sse-pub").start()
    logger.info("SSE publisher started")


# =============================================================================
# API ROUTES
# =============================================================================

@app.route("/api/stream")
def api_stream():
    def generate():
        q = sse.register()
        try:
            yield f"event: connected\ndata: {json.dumps({'time': datetime.now(timezone.utc).isoformat()})}\n\n"
            while True:
                try:
                    msg = q.get(timeout=30)
                    if msg is None: break
                    yield msg
                except Empty:
                    yield f"event: heartbeat\ndata: {json.dumps({'time': datetime.now(timezone.utc).isoformat()})}\n\n"
        finally:
            sse.unregister(q)
    return Response(stream_with_context(generate()), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})


@app.route("/api/overview")
def api_overview():
    state = load_risk_state()
    trades = state.get("trade_history", [])
    capital = state.get("current_capital", 0)
    cache = _get_exchange_cache()
    balance = cache.get("balance") or capital
    analytics = compute_analytics(trades)
    today_str = datetime.now().strftime("%Y-%m-%d")
    today_trades = [t for t in trades if t.get("closed_at", "").startswith(today_str)]
    today_pnl = sum(t.get("pnl", 0) for t in today_trades)
    return jsonify({
        "balance": round(balance, 2), "capital": round(capital, 2),
        "today_pnl": round(today_pnl, 3), "today_trades": len(today_trades),
        "total_trades": len(trades),
        "open_positions": cache.get("open_positions", []),
        "open_orders": cache.get("open_orders", []),
        "analytics": analytics,
        "ws_connected": cache.get("ws_connected", False),
    })


@app.route("/api/positions")
def api_positions():
    try:
        exchange = get_exchange()
        if not exchange:
            return jsonify([])
        positions = exchange.get_positions()
        for pos in positions:
            try:
                from risk.futures_risk_engine import FuturesRiskEngine
                liq = FuturesRiskEngine.calculate_liquidation_price(
                    entry_price=pos["entry_price"], side=pos["side"],
                    leverage=pos["leverage"],
                    margin_type=pos.get("margin_type", "ISOLATED"),
                )
                mp = pos["mark_price"]
                if pos["side"] == "LONG":
                    dist = ((mp - liq) / mp * 100) if mp > 0 else 0
                else:
                    dist = ((liq - mp) / mp * 100) if mp > 0 else 0
                pos["liquidation_price"] = round(liq, 6)
                pos["distance_to_liquidation_pct"] = round(dist, 2)
                pos["risk_level"] = "CRITICAL" if dist < 3 else ("WARNING" if dist < 8 else "SAFE")
            except Exception:
                pos["liquidation_price"] = 0
                pos["distance_to_liquidation_pct"] = 0
                pos["risk_level"] = "UNKNOWN"
        return jsonify(positions)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/trades")
def api_trades():
    state = load_risk_state()
    return jsonify(list(reversed(state.get("trade_history", []))))


@app.route("/api/risk_summary")
def api_risk_summary():
    data = _load_json("futures_risk_state.json")
    return jsonify(data if data else load_risk_state())


@app.route("/api/engine_scans")
def api_engine_scans():
    data = _load_json("engine_status.json")
    return jsonify(data.get("coin_scans", {}) if data else {})


@app.route("/api/system_health")
def api_system_health():
    health = {"api": "unknown", "websocket": "unknown", "risk_engine": "unknown",
              "strategy_orchestrator": "unknown", "bot_status": "unknown"}
    try:
        health["api"] = "healthy" if get_exchange() else "unavailable"
    except Exception:
        health["api"] = "error"
    ws_h = _get_ws_health()
    health["websocket"] = "healthy" if ws_h.get("connected") else "disconnected"
    health["ws_streams"] = ws_h.get("stream_count", 0)
    health["ws_cached_prices"] = ws_h.get("cached_prices", 0)
    rf = os.path.join(DATA_DIR, "risk_state.json")
    if os.path.exists(rf):
        health["risk_engine"] = "healthy" if (time.time() - os.path.getmtime(rf)) < 300 else "stale"
    sf = os.path.join(DATA_DIR, "strategy_orchestrator_state.json")
    health["strategy_orchestrator"] = "active" if os.path.exists(sf) else "not_initialized"
    # BTC-Led
    btc_f = os.path.join(DATA_DIR, "btc_regime_state.json")
    if os.path.exists(btc_f):
        health["btc_led_strategy"] = "active" if (time.time() - os.path.getmtime(btc_f)) < 600 else "stale"
        bd = _load_json("btc_regime_state.json")
        health["btc_regime"] = bd.get("regime", "UNKNOWN") if bd else "UNKNOWN"
        rd = _load_json("strategy_router_state.json")
        health["btc_led_route"] = rd.get("strategy_name", "none") if rd else "none"
    else:
        health["btc_led_strategy"] = "not_initialized"
    # Agent System
    sup_f = os.path.join(DATA_DIR, "supervisor_state.json")
    if os.path.exists(sup_f):
        health["agent_system"] = "active" if (time.time() - os.path.getmtime(sup_f)) < 120 else "stale"
        sd = _load_json("supervisor_state.json")
        health["agent_action"] = sd.get("action", "UNKNOWN") if sd else "UNKNOWN"
        health["agent_strategy"] = sd.get("strategy", "") if sd else ""
    else:
        health["agent_system"] = "not_initialized"
    activity = _load_json("bot_activity.json")
    if activity:
        status = activity.get("status", {})
        health["bot_status"] = status.get("state", "unknown")
    return jsonify(health)


@app.route("/api/agent_status")
def api_agent_status():
    result = {"enabled": False, "supervisor": None, "auditor": None, "last_decision": None}
    sup_file = os.path.join(DATA_DIR, "supervisor_state.json")
    if os.path.exists(sup_file):
        result["enabled"] = True
        sd = _load_json("supervisor_state.json") or {}
        result["supervisor"] = {
            "last_action": sd.get("action", "UNKNOWN"), "last_symbol": sd.get("symbol", ""),
            "confidence": sd.get("confidence", 0), "strategy": sd.get("strategy", ""),
            "timestamp": sd.get("timestamp", ""), "vetoed_by": sd.get("vetoed_by", ""),
            "reasons": sd.get("reasons", [])[:4],
        }
        result["last_decision"] = sd
    stats_file = os.path.join(DATA_DIR, "auditor_stats.json")
    if os.path.exists(stats_file):
        st = _load_json("auditor_stats.json") or {}
        result["auditor"] = {
            "total_trades": st.get("total_trades", 0), "total_wins": st.get("total_wins", 0),
            "total_losses": st.get("total_losses", 0), "win_rate": st.get("win_rate", 0),
            "total_pnl": st.get("total_pnl", 0), "best_strategy": st.get("best_strategy", "N/A"),
            "best_regime": st.get("best_regime", "N/A"),
            "by_strategy": st.get("by_strategy", {}), "by_regime": st.get("by_regime", {}),
            "last_updated": st.get("last_updated", ""),
        }
    # Also embed journal count
    jf = os.path.join(DATA_DIR, "trade_journal.json")
    if os.path.exists(jf):
        try:
            with open(jf, "r", encoding="utf-8") as f:
                journal = json.load(f)
            result["journal_entries"] = len(journal) if isinstance(journal, list) else 0
        except Exception:
            result["journal_entries"] = 0
    return jsonify(result)


@app.route("/api/activity")
def api_activity():
    try:
        from utils.activity_logger import get_activity
        return jsonify(get_activity())
    except Exception as e:
        return jsonify({"events": [], "status": {}, "error": str(e)})


@app.route("/api/hourly")
def api_hourly():
    try:
        from utils.hourly_report import get_hourly_reporter
        reporter = get_hourly_reporter()
        limit = request.args.get("limit", 48, type=int)
        return jsonify({"reports": reporter.get_reports(limit), "summary": reporter.get_summary()})
    except Exception as e:
        return jsonify({"reports": [], "summary": {}, "error": str(e)})


@app.route("/api/coingecko")
def api_coingecko():
    try:
        from fundamentals.coingecko import get_coingecko
        cg = get_coingecko()
        movers = cg.get_top_movers(15)
        return jsonify({
            "global_market": cg.get_global_market(),
            "trending_coins": cg.get_trending_coins(),
            "trending_categories": cg.get_trending_categories(),
            "top_gainers": movers.get("gainers", [])[:10],
            "top_losers": movers.get("losers", [])[:10],
        })
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/api/ws/health")
def api_ws_health():
    try:
        from core.websocket_handler import get_ws_data_store
        return jsonify(get_ws_data_store().get_health())
    except Exception as e:
        return jsonify({"connected": False, "error": str(e)})


@app.route("/api/ws/prices")
def api_ws_prices():
    try:
        from core.websocket_handler import get_ws_data_store
        prices = get_ws_data_store().get_all_prices()
        syms = request.args.get("symbols", "")
        if syms:
            sl = [s.strip().upper() for s in syms.split(",")]
            prices = {s: prices[s] for s in sl if s in prices}
        return jsonify({"count": len(prices), "prices": prices, "source": "websocket"})
    except Exception as e:
        return jsonify({"count": 0, "prices": {}, "error": str(e)})


@app.route("/api/ws/funding")
def api_ws_funding():
    try:
        from core.websocket_handler import get_ws_data_store
        store = get_ws_data_store()
        from config.pairs import TRADING_PAIRS
        funding = {}
        for sym in TRADING_PAIRS:
            rate = store.get_funding_rate(sym)
            if rate is not None:
                funding[sym] = {"rate": rate, "rate_pct": round(rate * 100, 4)}
        return jsonify({"count": len(funding), "funding": funding})
    except Exception as e:
        return jsonify({"count": 0, "funding": {}, "error": str(e)})


# =============================================================================
# TRADING CONTROLS
# =============================================================================

@app.route("/api/controls/pause", methods=["POST"])
@require_auth
def control_pause():
    try:
        from strategies.strategy_orchestrator import get_strategy_orchestrator
        get_strategy_orchestrator().set_manual_override("disabled")
        return jsonify({"status": "ok", "message": "Trading paused"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/controls/resume", methods=["POST"])
@require_auth
def control_resume():
    try:
        from strategies.strategy_orchestrator import get_strategy_orchestrator
        get_strategy_orchestrator().clear_manual_override()
        return jsonify({"status": "ok", "message": "Trading resumed"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/controls/strategy", methods=["POST"])
@require_auth
def control_strategy():
    d = request.get_json() or {}
    mode = d.get("mode", "")
    dur = d.get("duration_minutes", 60)
    try:
        from strategies.strategy_orchestrator import get_strategy_orchestrator
        orch = get_strategy_orchestrator()
        if orch.set_manual_override(mode, int(dur)):
            return jsonify({"status": "ok", "message": f"Strategy -> {mode} for {dur} min"})
        return jsonify({"error": f"Invalid mode: {mode}"}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/controls/close_position", methods=["POST"])
@require_auth
def control_close_position():
    d = request.get_json() or {}
    sym = d.get("symbol", "")
    if not sym:
        return jsonify({"error": "symbol required"}), 400
    try:
        ex = get_exchange()
        if not ex:
            return jsonify({"error": "Exchange unavailable"}), 500
        pos = ex.get_position(sym)
        if not pos:
            return jsonify({"error": f"No position for {sym}"}), 404
        ex.cancel_all_orders(sym)
        close_side = "SELL" if pos["side"] == "LONG" else "BUY"
        order = ex.place_market_order(sym, close_side, pos["size"], reduce_only=True)
        return jsonify({"status": "ok", "message": f"{sym} closed", "order": order})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/controls/close_all", methods=["POST"])
@require_auth
def control_close_all():
    try:
        ex = get_exchange()
        if not ex:
            return jsonify({"error": "Exchange unavailable"}), 500
        results = []
        for pos in ex.get_positions():
            try:
                ex.cancel_all_orders(pos["symbol"])
                cs = "SELL" if pos["side"] == "LONG" else "BUY"
                ex.place_market_order(pos["symbol"], cs, pos["size"], reduce_only=True)
                results.append({"symbol": pos["symbol"], "status": "closed"})
            except Exception as e:
                results.append({"symbol": pos["symbol"], "status": "error", "error": str(e)})
        return jsonify({"status": "ok", "results": results})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# =============================================================================
# UNIFIED DASHBOARD UI
# =============================================================================

@app.route("/")
def index():
    return Response(DASHBOARD_HTML, mimetype="text/html")


DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Multi-Agent Trading Terminal</title>
<style>
:root{
  --bg0:#080b0f;--bg1:#0d1117;--bg2:#151b23;--bg3:#1c2333;--bg4:#262f3d;
  --tx0:#e6edf3;--tx1:#b1bac4;--tx2:#7d8590;--tx3:#484f58;
  --green:#3fb950;--red:#f85149;--yellow:#d29922;--blue:#58a6ff;--purple:#bc8cff;--orange:#f0883e;--cyan:#39d2c0;
  --border:#21262d;--mono:'Consolas','SF Mono','JetBrains Mono',monospace;--sans:system-ui,-apple-system,'Segoe UI',sans-serif;
}
*{margin:0;padding:0;box-sizing:border-box}
body{background:var(--bg0);color:var(--tx0);font-family:var(--sans);font-size:13px}
::-webkit-scrollbar{width:5px;height:5px}::-webkit-scrollbar-track{background:var(--bg1)}::-webkit-scrollbar-thumb{background:var(--bg4);border-radius:3px}

/* HEADER */
.hd{display:flex;align-items:center;justify-content:space-between;padding:8px 16px;background:var(--bg1);border-bottom:1px solid var(--border);position:sticky;top:0;z-index:200}
.hd .tt{font-size:14px;font-weight:800;background:linear-gradient(135deg,var(--blue),var(--purple));-webkit-background-clip:text;-webkit-text-fill-color:transparent}
.hd .tt small{font-weight:400;font-size:10px;-webkit-text-fill-color:var(--tx3);margin-left:6px}
.hd-r{display:flex;align-items:center;gap:10px}
.badge{font-size:9px;padding:3px 8px;border-radius:10px;font-weight:700;text-transform:uppercase;letter-spacing:.5px}
.badge.on{background:rgba(63,185,80,.12);color:var(--green);border:1px solid rgba(63,185,80,.3)}
.badge.off{background:rgba(248,81,73,.1);color:var(--red);border:1px solid rgba(248,81,73,.25)}
.badge.warn{background:rgba(210,153,34,.1);color:var(--yellow);border:1px solid rgba(210,153,34,.25)}
.clk{font-family:var(--mono);font-size:10px;color:var(--tx3)}

/* TABS */
.tabs{display:flex;gap:0;background:var(--bg1);border-bottom:1px solid var(--border);padding:0 10px;overflow-x:auto}
.tb{padding:7px 14px;font-size:11px;font-weight:600;color:var(--tx2);cursor:pointer;border-bottom:2px solid transparent;transition:.15s;white-space:nowrap}
.tb:hover{color:var(--tx0)}.tb.a{color:var(--blue);border-bottom-color:var(--blue)}

/* GRID */
.g{display:grid;gap:6px;padding:6px}.g4{grid-template-columns:repeat(4,1fr)}.g3{grid-template-columns:repeat(3,1fr)}.g2{grid-template-columns:1fr 1fr}
.s2{grid-column:span 2}.s3{grid-column:span 3}.s4{grid-column:span 4}

/* CARDS */
.c{background:var(--bg1);border:1px solid var(--border);border-radius:6px;padding:10px 12px}
.ch{display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;padding-bottom:5px;border-bottom:1px solid var(--border)}
.ch h3{font-size:9px;text-transform:uppercase;letter-spacing:1.2px;color:var(--tx3);font-weight:700}
.ch .sub{font-size:9px;color:var(--tx3);font-family:var(--mono)}
.mr{display:flex;gap:12px;flex-wrap:wrap}
.m{display:flex;flex-direction:column;gap:1px}
.m .l{font-size:9px;color:var(--tx3);text-transform:uppercase;letter-spacing:.5px}
.m .v{font-size:15px;font-weight:700;font-family:var(--mono)}
.m .v.sm{font-size:12px}.m .v.xs{font-size:11px}
.gn{color:var(--green)}.rd{color:var(--red)}.yl{color:var(--yellow)}.bl{color:var(--blue)}.pr{color:var(--purple)}.or{color:var(--orange)}.cy{color:var(--cyan)}

/* METER */
.meter{height:4px;background:var(--bg3);border-radius:2px;overflow:hidden;margin-top:4px}
.meter .fill{height:100%;border-radius:2px;transition:width .5s,background .5s}

/* TABLES */
table{width:100%;border-collapse:collapse;font-size:11px}
th{text-align:left;padding:4px 6px;color:var(--tx3);font-weight:600;border-bottom:1px solid var(--border);text-transform:uppercase;font-size:9px;letter-spacing:.5px}
td{padding:3px 6px;border-bottom:1px solid rgba(33,38,45,.5);font-family:var(--mono);font-size:10px}
tr:hover{background:rgba(255,255,255,.01)}

/* PIPELINE */
.pipe{display:flex;gap:1px;align-items:center}
.ps{width:20px;height:16px;border-radius:2px;display:flex;align-items:center;justify-content:center;font-size:7px;font-weight:700;font-family:var(--mono)}
.ps.ok{background:rgba(63,185,80,.15);color:var(--green)}.ps.no{background:rgba(248,81,73,.12);color:var(--red)}.ps.sk{background:var(--bg3);color:var(--tx3)}

/* BUTTONS */
.btn{padding:4px 12px;border-radius:4px;border:none;cursor:pointer;font-size:10px;font-weight:600;transition:.15s;font-family:var(--sans)}
.btn:hover{opacity:.85}
.btn-g{background:var(--green);color:#000}.btn-r{background:var(--red);color:#fff}.btn-y{background:var(--yellow);color:#000}.btn-b{background:var(--blue);color:#fff}
.btn-sm{padding:2px 6px;font-size:9px}
select,input[type=text]{background:var(--bg3);color:var(--tx0);border:1px solid var(--border);padding:3px 8px;border-radius:4px;font-size:11px}

/* LOG */
.log{max-height:350px;overflow-y:auto;font-family:var(--mono);font-size:10px}
.le{padding:2px 0;display:flex;gap:6px;border-bottom:1px solid rgba(33,38,45,.4)}
.le .ts{color:var(--tx3);min-width:62px;flex-shrink:0;font-size:9px}
.le .ct{min-width:48px;flex-shrink:0;font-weight:700;font-size:8px;text-transform:uppercase}
.le.info .ct{color:var(--tx2)}.le.success .ct{color:var(--green)}.le.warning .ct{color:var(--yellow)}.le.error .ct{color:var(--red)}.le.blocked .ct{color:var(--orange)}
.le .mg{color:var(--tx1);word-break:break-all;font-size:10px}

/* AGENT CHAIN */
.ac{display:flex;gap:4px;align-items:center;flex-wrap:wrap;margin:4px 0}
.an{font-size:9px;padding:2px 6px;border-radius:3px;font-weight:600;border:1px solid}
.an.pass{background:rgba(63,185,80,.1);color:var(--green);border-color:rgba(63,185,80,.25)}
.an.veto{background:rgba(248,81,73,.1);color:var(--red);border-color:rgba(248,81,73,.25)}
.an.idle{background:var(--bg3);color:var(--tx3);border-color:var(--border)}
.arrow{color:var(--tx3);font-size:10px}

/* SECTIONS */
.sec{display:none}.sec.vis{display:block}
@media(max-width:900px){.g4{grid-template-columns:repeat(2,1fr)}.s3,.s4{grid-column:span 2}}
@media(max-width:600px){.g4,.g3,.g2{grid-template-columns:1fr}.s2,.s3,.s4{grid-column:span 1}}
</style>
</head>
<body>

<div class="hd">
  <div class="tt">MULTI-AGENT TERMINAL<small>v6.0</small></div>
  <div class="hd-r">
    <span class="badge off" id="botB">OFFLINE</span>
    <span class="badge off" id="conB">--</span>
    <span class="clk" id="clk">--:--:--</span>
  </div>
</div>

<div class="tabs">
  <div class="tb a" onclick="stab('ov')">Overview</div>
  <div class="tb" onclick="stab('ag')">Agents</div>
  <div class="tb" onclick="stab('dec')">Decisions</div>
  <div class="tb" onclick="stab('pos')">Positions</div>
  <div class="tb" onclick="stab('risk')">Risk</div>
  <div class="tb" onclick="stab('log')">Activity</div>
  <div class="tb" onclick="stab('ctrl')">Controls</div>
</div>

<!-- ═══ OVERVIEW ═══ -->
<div class="sec vis" id="s-ov">
 <div class="g g4">
  <div class="c s2">
   <div class="ch"><h3>Account</h3><span class="sub" id="oTime">--</span></div>
   <div class="mr">
    <div class="m"><span class="l">Balance</span><span class="v" id="oBal">$--</span></div>
    <div class="m"><span class="l">Daily P&amp;L</span><span class="v" id="oPnl">--</span></div>
    <div class="m"><span class="l">Unrealised</span><span class="v" id="oUr">--</span></div>
    <div class="m"><span class="l">Drawdown</span><span class="v" id="oDD">--%</span></div>
    <div class="m"><span class="l">Win Rate</span><span class="v" id="oWR">--%</span></div>
    <div class="m"><span class="l">Trades</span><span class="v" id="oTr">--</span></div>
   </div>
   <div class="meter"><div class="fill" id="oDDF" style="width:3%;background:var(--green)"></div></div>
  </div>
  <div class="c">
   <div class="ch"><h3>BTC Regime</h3><span class="sub bl" id="btcBdg">--</span></div>
   <div class="mr">
    <div class="m"><span class="l">Regime</span><span class="v sm bl" id="btcR">--</span></div>
    <div class="m"><span class="l">Strategy</span><span class="v xs" id="btcStr">--</span></div>
    <div class="m"><span class="l">Sides</span><span class="v xs" id="btcSi">--</span></div>
    <div class="m"><span class="l">Leverage</span><span class="v xs" id="btcLv">--</span></div>
    <div class="m"><span class="l">Size</span><span class="v xs" id="btcSz">--</span></div>
    <div class="m"><span class="l">Alts</span><span class="v xs" id="btcAlt">--</span></div>
    <div class="m"><span class="l">Cap Flow</span><span class="v xs" id="btcCF">--</span></div>
    <div class="m"><span class="l">BTC.D</span><span class="v xs" id="btcD">--</span></div>
   </div>
  </div>
  <div class="c">
   <div class="ch"><h3>Agent System</h3><span class="sub pr" id="agBdg">--</span></div>
   <div class="mr">
    <div class="m"><span class="l">Action</span><span class="v sm bl" id="agAct">--</span></div>
    <div class="m"><span class="l">Strategy</span><span class="v xs" id="agStr">--</span></div>
    <div class="m"><span class="l">Confidence</span><span class="v xs" id="agCon">--</span></div>
    <div class="m"><span class="l">Trades</span><span class="v xs" id="agTr">0</span></div>
    <div class="m"><span class="l">Win Rate</span><span class="v xs" id="agWR">--</span></div>
    <div class="m"><span class="l">PnL</span><span class="v xs" id="agPnl">--</span></div>
    <div class="m"><span class="l">Journal</span><span class="v xs" id="agJrn">0</span></div>
    <div class="m"><span class="l">Learning</span><span class="v xs" id="agLrn">--</span></div>
   </div>
  </div>
  <div class="c s4">
   <div class="ch"><h3>Live Positions</h3><span class="sub" id="posC">0</span></div>
   <table><thead><tr><th>Symbol</th><th>Side</th><th>Size</th><th>Entry</th><th>Mark</th><th>PnL</th><th>ROI%</th><th>Lev</th><th>Liq</th><th>Dist%</th><th></th></tr></thead>
   <tbody id="posT"><tr><td colspan="11" style="text-align:center;color:var(--tx3)">No positions</td></tr></tbody></table>
  </div>
  <div class="c s4">
   <div class="ch"><h3>Latest Scan Pipeline</h3><span class="sub" id="scanC">0 coins</span></div>
   <div id="scanD" style="max-height:200px;overflow-y:auto"><span style="color:var(--tx3);font-size:10px">Waiting for scan data...</span></div>
  </div>
 </div>
</div>

<!-- ═══ AGENTS ═══ -->
<div class="sec" id="s-ag">
 <div class="g g4">
  <div class="c s4">
   <div class="ch"><h3>Agent Decision Chain</h3><span class="sub" id="chainT">--</span></div>
   <div class="ac" id="chainD">
    <span class="an idle">BTC Regime</span><span class="arrow">&rarr;</span>
    <span class="an idle">Capital Flow</span><span class="arrow">&rarr;</span>
    <span class="an idle">Risk</span><span class="arrow">&rarr;</span>
    <span class="an idle">Strategy</span><span class="arrow">&rarr;</span>
    <span class="an idle">Execution</span><span class="arrow">&rarr;</span>
    <span class="an idle">Auditor</span>
   </div>
   <div id="chainR" style="font-size:10px;color:var(--tx2);margin-top:6px">--</div>
  </div>
  <div class="c s2">
   <div class="ch"><h3>Supervisor Verdicts</h3></div>
   <div id="verdD" style="font-family:var(--mono);font-size:10px;color:var(--tx1)">Loading...</div>
  </div>
  <div class="c s2">
   <div class="ch"><h3>Auditor Learning</h3></div>
   <div class="mr" id="audD">
    <div class="m"><span class="l">Total Decisions</span><span class="v xs" id="auDec">0</span></div>
    <div class="m"><span class="l">Trades Closed</span><span class="v xs" id="auTr">0</span></div>
    <div class="m"><span class="l">Wins</span><span class="v xs gn" id="auW">0</span></div>
    <div class="m"><span class="l">Losses</span><span class="v xs rd" id="auL">0</span></div>
    <div class="m"><span class="l">Win Rate</span><span class="v xs" id="auWR">--%</span></div>
    <div class="m"><span class="l">Total PnL</span><span class="v xs" id="auPnl">$0</span></div>
    <div class="m"><span class="l">Best Strategy</span><span class="v xs bl" id="auBS">--</span></div>
    <div class="m"><span class="l">Best Regime</span><span class="v xs pr" id="auBR">--</span></div>
   </div>
  </div>
 </div>
</div>

<!-- ═══ DECISIONS ═══ -->
<div class="sec" id="s-dec">
 <div class="g g4">
  <div class="c s4">
   <div class="ch"><h3>8-Layer Pipeline Per Coin</h3><span class="sub">Regime &rarr; Quality &rarr; MTF &rarr; Signal &rarr; AI/ML &rarr; VolRisk &rarr; IntRisk &rarr; SetupGate</span></div>
   <div id="decG" style="max-height:600px;overflow-y:auto"><span style="color:var(--tx3);font-size:10px">Waiting for engine data...</span></div>
  </div>
  <div class="c s2">
   <div class="ch"><h3>Pipeline Stats</h3></div>
   <div class="mr">
    <div class="m"><span class="l">Analysed</span><span class="v xs" id="psA">0</span></div>
    <div class="m"><span class="l">Signals</span><span class="v xs" id="psS">0</span></div>
    <div class="m"><span class="l">Approved</span><span class="v xs gn" id="psP">0</span></div>
    <div class="m"><span class="l">Rate</span><span class="v xs" id="psR">0%</span></div>
   </div>
  </div>
  <div class="c s2">
   <div class="ch"><h3>ML Status</h3></div>
   <div class="mr">
    <div class="m"><span class="l">Type</span><span class="v xs" id="mlT">--</span></div>
    <div class="m"><span class="l">Ready</span><span class="v xs" id="mlR">--</span></div>
    <div class="m"><span class="l">Drift</span><span class="v xs" id="mlD">--</span></div>
    <div class="m"><span class="l">Samples</span><span class="v xs" id="mlS">--</span></div>
   </div>
  </div>
 </div>
</div>

<!-- ═══ POSITIONS ═══ -->
<div class="sec" id="s-pos">
 <div class="g g4">
  <div class="c s4">
   <div class="ch"><h3>Open Positions</h3><span class="sub" id="pPC">0</span></div>
   <table><thead><tr><th>Symbol</th><th>Side</th><th>Size</th><th>Entry</th><th>Mark</th><th>PnL</th><th>ROI%</th><th>Lev</th><th>Liq Price</th><th>Dist%</th><th>Margin</th><th></th></tr></thead>
   <tbody id="pPB"><tr><td colspan="12" style="text-align:center;color:var(--tx3)">No positions</td></tr></tbody></table>
  </div>
  <div class="c s4">
   <div class="ch"><h3>Liquidation Proximity</h3></div>
   <div id="liqM" style="font-family:var(--mono);font-size:10px"><span style="color:var(--tx3)">No positions</span></div>
  </div>
 </div>
</div>

<!-- ═══ RISK ═══ -->
<div class="sec" id="s-risk">
 <div class="g g4">
  <div class="c">
   <div class="ch"><h3>Drawdown</h3></div>
   <div class="m"><span class="l">Current</span><span class="v" id="rDD">0%</span></div>
   <div class="meter" style="margin-top:6px"><div class="fill" id="rDDF" style="width:0%;background:var(--green)"></div></div>
   <div style="font-size:9px;color:var(--tx3);margin-top:4px">Kill at <span id="rDDM">10%</span></div>
  </div>
  <div class="c">
   <div class="ch"><h3>Daily Loss</h3></div>
   <div class="m"><span class="l">Today</span><span class="v" id="rDL">$0</span></div>
   <div class="meter" style="margin-top:6px"><div class="fill" id="rDLF" style="width:0%;background:var(--green)"></div></div>
  </div>
  <div class="c">
   <div class="ch"><h3>Consecutive Losses</h3></div>
   <div class="m"><span class="l">Streak</span><span class="v" id="rCL">0</span></div>
   <div style="font-size:9px;color:var(--tx3);margin-top:4px">Cooldown at <span id="rCM">3</span></div>
  </div>
  <div class="c">
   <div class="ch"><h3>Circuit Breaker</h3></div>
   <div class="m"><span class="l">API Failures</span><span class="v" id="rAF">0</span></div>
   <div class="m" style="margin-top:4px"><span class="l">Status</span><span class="v xs gn" id="rCB">OK</span></div>
  </div>
  <div class="c s4">
   <div class="ch"><h3>Risk Parameters</h3></div>
   <div class="mr">
    <div class="m"><span class="l">Max Risk/Trade</span><span class="v xs" id="rpR">--%</span></div>
    <div class="m"><span class="l">Max Position</span><span class="v xs" id="rpP">--%</span></div>
    <div class="m"><span class="l">Max Leverage</span><span class="v xs" id="rpL">--x</span></div>
    <div class="m"><span class="l">Max Positions</span><span class="v xs" id="rpM">--</span></div>
   </div>
  </div>
 </div>
</div>

<!-- ═══ LOG ═══ -->
<div class="sec" id="s-log">
 <div class="g g4">
  <div class="c s4">
   <div class="ch"><h3>Activity Feed</h3><span class="sub" id="logC">0</span></div>
   <div class="log" id="aLog" style="max-height:600px"><div class="le info"><span class="ts">--:--</span><span class="ct">system</span><span class="mg">Waiting...</span></div></div>
  </div>
 </div>
</div>

<!-- ═══ CONTROLS ═══ -->
<div class="sec" id="s-ctrl">
 <div class="g g4">
  <div class="c s2">
   <div class="ch"><h3>Trading Controls</h3></div>
   <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px">
    <button class="btn btn-g" onclick="cResume()">&#9654; Resume</button>
    <button class="btn btn-y" onclick="cPause()">&#9208; Pause</button>
    <button class="btn btn-r" onclick="if(confirm('CLOSE ALL?'))cCloseAll()">&#9888; CLOSE ALL</button>
   </div>
   <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
    <select id="cSS"><option value="trend_following">Trend</option><option value="scalping">Scalp</option><option value="mean_reversion">Mean Rev</option><option value="conservative">Conservative</option></select>
    <select id="cSD"><option value="30">30m</option><option value="60" selected>1h</option><option value="120">2h</option><option value="240">4h</option></select>
    <button class="btn btn-b" onclick="cSwitch()">Apply</button>
   </div>
  </div>
  <div class="c s2">
   <div class="ch"><h3>Close Position</h3></div>
   <div style="display:flex;gap:6px;align-items:center">
    <input type="text" id="cCS" placeholder="BTCUSDT" style="width:120px">
    <button class="btn btn-r" onclick="cCloseOne()">Close</button>
   </div>
   <div id="cRes" style="margin-top:6px;font-size:10px;color:var(--tx2)"></div>
  </div>
  <div class="c s4">
   <div class="ch"><h3>System Health</h3></div>
   <div id="hlth" style="font-family:var(--mono);font-size:10px;color:var(--tx1)">Loading...</div>
  </div>
 </div>
</div>

<script>
const LN=['Regime','Quality','MTF','Signal','AI/ML','VolRisk','IntRisk','Gate'];
let S={prices:{},risk:{},strategy:{},engine:{},activity:[],bot_status:{},ws_health:{},btc_regime:{},capital_flow:{},strategy_router:{}};
let es=null,rt=null;
const $=id=>document.getElementById(id);

function stab(n){
  document.querySelectorAll('.sec').forEach(s=>s.classList.remove('vis'));
  document.querySelectorAll('.tb').forEach(t=>t.classList.remove('a'));
  const el=$('s-'+n);if(el)el.classList.add('vis');
  document.querySelectorAll('.tb').forEach(t=>{if(t.textContent.toLowerCase().startsWith(n.slice(0,3))||
    (n==='ov'&&t.textContent==='Overview')||(n==='ag'&&t.textContent==='Agents')||
    (n==='dec'&&t.textContent==='Decisions')||(n==='pos'&&t.textContent==='Positions')||
    (n==='risk'&&t.textContent==='Risk')||(n==='log'&&t.textContent==='Activity')||
    (n==='ctrl'&&t.textContent==='Controls'))t.classList.add('a')});
}

function connectSSE(){
  if(es)es.close();
  es=new EventSource('/api/stream');
  es.addEventListener('connected',()=>{$('conB').className='badge on';$('conB').textContent='LIVE'});
  es.addEventListener('update',e=>{try{onUpdate(JSON.parse(e.data))}catch(err){console.error(err)}});
  es.addEventListener('heartbeat',e=>{try{uc(JSON.parse(e.data).time)}catch(err){}});
  es.onerror=()=>{$('conB').className='badge off';$('conB').textContent='RECONNECTING';es.close();clearTimeout(rt);rt=setTimeout(connectSSE,3000)};
}

function uc(t){const d=new Date(t||Date.now());$('clk').textContent=d.toLocaleTimeString()}

function onUpdate(d){
  if(d.server_time)uc(d.server_time);
  if(d.prices)S.prices=d.prices;if(d.risk)S.risk=d.risk;if(d.strategy)S.strategy=d.strategy;
  if(d.engine)S.engine=d.engine;if(d.activity)S.activity=d.activity;if(d.bot_status)S.bot_status=d.bot_status;
  if(d.ws_health)S.ws_health=d.ws_health;
  if(d.btc_regime)S.btc_regime=d.btc_regime;if(d.capital_flow)S.capital_flow=d.capital_flow;
  if(d.strategy_router)S.strategy_router=d.strategy_router;
  rAll();
}

function rAll(){rOV();rDec();rRisk();rLog()}

/* ═══ OVERVIEW ═══ */
function rOV(){
  const r=S.risk||{},s=S.strategy||{},e=S.engine||{},bs=S.bot_status||{};
  const bal=r.current_balance||r.current_capital||0;
  $('oBal').textContent='$'+bal.toFixed(2);
  const pnl=r.realized_pnl||0;
  $('oPnl').textContent=(pnl>=0?'+':'')+('$'+pnl.toFixed(4));$('oPnl').className='v '+(pnl>=0?'gn':'rd');
  const w=r.wins||0,lo=r.losses||0,wr=(w+lo>0)?(w/(w+lo)*100):0;
  $('oWR').textContent=wr.toFixed(0)+'%';$('oWR').className='v '+(wr>=50?'gn':(wr>0?'yl':''));
  $('oTr').textContent=r.trades_opened||r.total_trades_today||0;
  const dd=r.current_drawdown_pct||0;
  $('oDD').textContent=dd.toFixed(1)+'%';$('oDD').className='v '+(dd<3?'gn':(dd<7?'yl':'rd'));
  const rf=$('oDDF');rf.style.width=Math.max(3,Math.min(100,dd*10))+'%';rf.style.background=dd<3?'var(--green)':(dd<7?'var(--yellow)':'var(--red)');
  $('oTime').textContent=bs.last_scan_time?new Date(bs.last_scan_time).toLocaleTimeString():'--';
  const bst=bs.state||'OFFLINE';const bb=$('botB');bb.textContent=bst;
  bb.className='badge '+((bst==='SCANNING'||bst==='ONLINE')?'on':(bst==='PAUSED'?'warn':'off'));
  rBtc();rAgOV();rScans();
}

function rBtc(){
  const br=S.btc_regime||{},cf=S.capital_flow||{},rt=S.strategy_router||{};
  const reg=br.regime||'UNKNOWN';
  $('btcR').textContent=reg.replace('BTC_','');
  $('btcR').className='v sm '+(reg.includes('UP')?'gn':(reg.includes('DOWN')?'rd':(reg.includes('VOLATILE')?'yl':'bl')));
  $('btcBdg').textContent=reg.replace('BTC_','');
  $('btcStr').textContent=(rt.strategy_name||'--').replace(/_/g,' ').toUpperCase();
  $('btcSi').textContent=(rt.allowed_sides||[]).join('/')||'--';
  $('btcLv').textContent=(rt.max_leverage||'--')+'x';
  const sz=rt.size_mult;$('btcSz').textContent=sz!=null?(sz*100).toFixed(0)+'%':'--';
  const alt=rt.alt_allowed;$('btcAlt').textContent=alt!=null?(alt?'YES':'NO'):'--';$('btcAlt').className='v xs '+(alt?'gn':'rd');
  $('btcCF').textContent=(cf.regime||'--').replace(/_/g,' ');
  const dom=cf.btc_dominance;$('btcD').textContent=dom?dom.toFixed(1)+'%':'--';
}

function rAgOV(){
  fetch('/api/agent_status').then(r=>r.json()).then(d=>{
    if(!d.enabled){$('agBdg').textContent='OFF';$('agAct').textContent='N/A';return}
    $('agBdg').textContent='ACTIVE';$('agBdg').style.color='var(--green)';
    const s=d.supervisor||{};
    const act=s.last_action||'--';$('agAct').textContent=act;
    $('agAct').className='v sm '+(act==='SCAN'?'gn':(act==='EXIT'?'rd':'yl'));
    $('agStr').textContent=(s.strategy||'--').replace(/_/g,' ');
    $('agCon').textContent=s.confidence?s.confidence.toFixed(2):'--';
    $('agJrn').textContent=d.journal_entries||0;
    const a=d.auditor;
    if(a){
      $('agTr').textContent=a.total_trades||0;
      const wr=a.win_rate||0;$('agWR').textContent=wr.toFixed(0)+'%';$('agWR').className='v xs '+(wr>=50?'gn':(wr>0?'yl':''));
      const p=a.total_pnl||0;$('agPnl').textContent=(p>=0?'+':'')+p.toFixed(4);$('agPnl').className='v xs '+(p>=0?'gn':'rd');
      $('agLrn').textContent=(a.best_strategy||'N/A');
      // Agents tab
      $('auDec').textContent=d.journal_entries||0;$('auTr').textContent=a.total_trades||0;
      $('auW').textContent=a.total_wins||0;$('auL').textContent=a.total_losses||0;
      $('auWR').textContent=wr.toFixed(0)+'%';$('auPnl').textContent='$'+(a.total_pnl||0).toFixed(4);
      $('auBS').textContent=a.best_strategy||'N/A';$('auBR').textContent=a.best_regime||'N/A';
    }
    // Chain + verdicts
    const ld=d.last_decision||{};
    const v=ld.verdicts||{};
    const names=['btc_regime','capital_flow','risk','strategy'];
    let ch='';
    for(let i=0;i<names.length;i++){
      const ag=v[names[i]]||{};const ok=ag.allow_trade!==false&&!ag.veto;
      ch+=`<span class="an ${ok?'pass':'veto'}">${names[i].replace('_',' ')}</span>`;
      if(i<names.length-1)ch+='<span class="arrow">&rarr;</span>';
    }
    ch+='<span class="arrow">&rarr;</span><span class="an idle">Execution</span>';
    ch+='<span class="arrow">&rarr;</span><span class="an pass">Auditor</span>';
    $('chainD').innerHTML=ch;
    $('chainT').textContent=ld.action||'--';
    $('chainR').innerHTML=(ld.reasons||[]).map(r=>`<div style="padding:1px 0">${r}</div>`).join('');
    // Verdicts detail
    let vhtml='';
    for(const n of names){
      const ag=v[n]||{};const ok=ag.allow_trade!==false&&!ag.veto;
      vhtml+=`<div style="margin-bottom:6px;padding:4px 6px;border-left:3px solid ${ok?'var(--green)':'var(--red)'}">`;
      vhtml+=`<div style="font-weight:700;color:${ok?'var(--green)':'var(--red)'};">${n.replace('_',' ').toUpperCase()} - ${ag.signal||'--'} (${((ag.confidence||0)*100).toFixed(0)}%)</div>`;
      const reasons=ag.reasons||[];if(reasons.length)vhtml+=`<div style="color:var(--tx2);font-size:9px">${reasons.join(' | ')}</div>`;
      if(ag.veto)vhtml+=`<div style="color:var(--red);font-size:9px">VETO: ${ag.veto_reason||'blocked'}</div>`;
      vhtml+=`</div>`;
    }
    $('verdD').innerHTML=vhtml||'No verdict data';
  }).catch(()=>{$('agBdg').textContent='ERR'});
}

function rScans(){
  const sc=S.engine?.coin_scans||{};const ks=Object.keys(sc);$('scanC').textContent=ks.length+' coins';
  if(!ks.length)return;
  const so=ks.sort((a,b)=>{const sa=sc[a],sb=sc[b];if(sa.result==='approved'&&sb.result!=='approved')return-1;if(sb.result==='approved'&&sa.result!=='approved')return 1;return(sb.layers_passed||0)-(sa.layers_passed||0)});
  let h='';
  for(const sym of so.slice(0,30)){
    const s=sc[sym],p=s.layers_passed||0,ap=s.result==='approved';
    let pp='<div class="pipe">';for(let i=0;i<8;i++){pp+=`<div class="ps ${(i<p)?'ok':(i===p&&!ap?'no':'sk')}">${i+1}</div>`}pp+='</div>';
    const bg=ap?`<span style="color:var(--green);font-weight:700;font-size:10px">OK ${s.setup_grade||''}</span>`:`<span style="color:var(--tx3);font-size:10px">L${p}/8</span>`;
    h+=`<div style="display:flex;align-items:center;gap:8px;padding:2px 0;border-bottom:1px solid var(--border)"><span style="font-weight:700;min-width:70px;font-size:11px">${sym.replace('USDT','')}</span>${pp}${bg}</div>`;
  }
  $('scanD').innerHTML=h;
}

/* ═══ DECISIONS ═══ */
function rDec(){
  const sc=S.engine?.coin_scans||{};const ks=Object.keys(sc);const pp=S.engine?.pipeline||{};const ml=S.engine?.ml||{};
  $('psA').textContent=pp.total_analyzed||0;$('psS').textContent=pp.signals_generated||0;$('psP').textContent=pp.signals_approved||0;
  $('psR').textContent=pp.signals_generated>0?((pp.signals_approved/pp.signals_generated)*100).toFixed(1)+'%':'0%';
  $('mlT').textContent=ml.ml_type||'none';
  $('mlR').textContent=ml.ml_ready?'YES':'NO';$('mlR').className='v xs '+(ml.ml_ready?'gn':'rd');
  $('mlD').textContent=ml.drift_status||'--';$('mlS').textContent=ml.training_samples||'--';
  if(!ks.length)return;
  const so=ks.sort((a,b)=>{const sa=sc[a],sb=sc[b];if(sa.result==='approved'&&sb.result!=='approved')return-1;if(sb.result==='approved'&&sa.result!=='approved')return 1;return(sb.layers_passed||0)-(sa.layers_passed||0)});
  let h='<table><thead><tr><th>Symbol</th><th>Pipeline</th><th>Result</th><th>Signal</th><th>ML</th><th>Agree</th><th>R:R</th><th>Veto</th></tr></thead><tbody>';
  for(const sym of so){
    const s=sc[sym],p=s.layers_passed||0,ap=s.result==='approved';
    let pipe='';for(let i=0;i<8;i++){pipe+=`<div class="ps ${(i<p)?'ok':(i===p&&!ap?'no':'sk')}" title="${LN[i]}">${i+1}</div>`}
    const rc=ap?'var(--green)':'var(--tx3)';const res=ap?`OK ${s.setup_grade||''}`:`L${p}`;
    const vt=s.veto_layer?`${s.veto_layer}`:'';
    h+=`<tr><td style="font-weight:600">${sym.replace('USDT','')}</td><td><div class="pipe">${pipe}</div></td><td style="color:${rc};font-weight:600">${res}</td><td>${s.signal_type||'--'}</td><td>${s.ml_confidence?(s.ml_confidence*100).toFixed(0)+'%':'--'}</td><td>${s.agreement_score?s.agreement_score.toFixed(3):'--'}</td><td>${s.rr_ratio?s.rr_ratio.toFixed(1):'--'}</td><td style="color:var(--orange);font-size:9px">${vt}</td></tr>`;
  }
  h+='</tbody></table>';$('decG').innerHTML=h;
}

/* ═══ RISK ═══ */
function rRisk(){
  const r=S.risk||{};
  const dd=r.current_drawdown_pct||0;$('rDD').textContent=dd.toFixed(2)+'%';$('rDD').className='v '+(dd<3?'gn':(dd<7?'yl':'rd'));
  const ddM=r.max_drawdown_pct||10;$('rDDM').textContent=ddM+'%';
  const ddP=Math.min(100,(dd/ddM)*100);$('rDDF').style.width=ddP+'%';$('rDDF').style.background=dd<ddM*.3?'var(--green)':(dd<ddM*.7?'var(--yellow)':'var(--red)');
  const dl=Math.abs(r.daily_loss||0);$('rDL').textContent='$'+dl.toFixed(4);$('rDL').className='v '+(dl>0?'rd':'gn');
  const cl=r.consecutive_losses||0;$('rCL').textContent=cl;$('rCL').className='v '+(cl===0?'gn':(cl<3?'yl':'rd'));
  $('rCM').textContent=r.cooldown_threshold||3;
  $('rAF').textContent=r.api_failures||0;
  const cb=r.circuit_breaker||'OK';$('rCB').textContent=cb;$('rCB').className='v xs '+((cb==='OK'||cb==='CLOSED')?'gn':'rd');
  $('rpR').textContent=(r.max_risk_per_trade_pct||1.5)+'%';$('rpP').textContent=(r.max_position_size_pct||30)+'%';
  $('rpL').textContent=(r.max_leverage||5)+'x';$('rpM').textContent=r.max_open_positions||2;
}

/* ═══ LOG ═══ */
function rLog(){
  const ev=S.activity||[];$('logC').textContent=ev.length+' events';if(!ev.length)return;
  let h='';for(const e of[...ev].reverse()){const l=e.level||'info';const ts=e.timestamp?new Date(e.timestamp).toLocaleTimeString():(e.time||'--');h+=`<div class="le ${l}"><span class="ts">${ts}</span><span class="ct">${e.category||'sys'}</span><span class="mg">${e.message||''}</span></div>`}
  $('aLog').innerHTML=h;
}

/* ═══ POSITIONS ═══ */
async function rPos(){
  try{
    const r=await fetch('/api/positions');const pos=await r.json();if(pos.error)return;
    const n=pos.length;$('posC').textContent=n;$('pPC').textContent=n;
    const render=(tid,full)=>{
      const tb=$(tid);if(!n){tb.innerHTML=`<tr><td colspan="${full?12:11}" style="text-align:center;color:var(--tx3)">No positions</td></tr>`;return 0}
      let tp=0,h='';
      for(const p of pos){
        const pnl=p.unrealized_pnl||0;tp+=pnl;
        const pC=pnl>=0?'var(--green)':'var(--red)';const sC=p.side==='LONG'?'var(--green)':'var(--red)';
        const mg=(p.entry_price&&p.leverage)?((p.size*p.entry_price)/p.leverage):0;
        const roi=mg>0?(pnl/mg*100):0;const dist=p.distance_to_liquidation_pct||0;
        const dC=dist<3?'var(--red)':(dist<8?'var(--yellow)':'var(--green)');
        h+=`<tr><td style="font-weight:600">${p.symbol}</td><td style="color:${sC}">${p.side}</td><td>${p.size}</td><td>${p.entry_price?.toFixed(4)||'--'}</td><td>${p.mark_price?.toFixed(4)||'--'}</td><td style="color:${pC}">${pnl>=0?'+':''}$${pnl.toFixed(4)}</td><td style="color:${pC}">${roi>=0?'+':''}${roi.toFixed(1)}%</td><td>${p.leverage}x</td><td>${p.liquidation_price?.toFixed(4)||'--'}</td><td style="color:${dC}">${dist.toFixed(1)}%</td>${full?`<td>${p.margin_type||'ISO'}</td>`:''}<td><button class="btn btn-r btn-sm" onclick="cClose('${p.symbol}')">X</button></td></tr>`;
      }
      tb.innerHTML=h;return tp;
    };
    render('posT',false);const total=render('pPB',true);
    $('oUr').textContent=(total>=0?'+':'')+('$'+(total||0).toFixed(4));$('oUr').className='v '+(total>=0?'gn':'rd');
    if(n>0){let lh='';for(const p of pos){const d=p.distance_to_liquidation_pct||0;const dC=d<3?'var(--red)':(d<8?'var(--yellow)':'var(--green)');lh+=`<div style="margin-bottom:4px"><div style="display:flex;justify-content:space-between;font-size:10px"><span style="font-weight:600">${p.symbol} (${p.side})</span><span style="color:${dC}">${d.toFixed(1)}% to liq ($${p.liquidation_price?.toFixed(2)||'?'})</span></div><div class="meter"><div class="fill" style="width:${Math.max(3,Math.min(100,d*5))}%;background:${dC}"></div></div></div>`}$('liqM').innerHTML=lh}
  }catch(e){console.error(e)}
}

/* ═══ CONTROLS ═══ */
async function cPause(){showR(await(await fetch('/api/controls/pause',{method:'POST'})).json())}
async function cResume(){showR(await(await fetch('/api/controls/resume',{method:'POST'})).json())}
async function cSwitch(){const m=$('cSS').value,d=$('cSD').value;showR(await(await fetch('/api/controls/strategy',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode:m,duration_minutes:+d})})).json())}
async function cClose(s){if(!confirm('Close '+s+'?'))return;showR(await(await fetch('/api/controls/close_position',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:s})})).json());setTimeout(rPos,1500)}
async function cCloseOne(){const s=$('cCS').value.trim().toUpperCase();if(s)cClose(s)}
async function cCloseAll(){showR(await(await fetch('/api/controls/close_all',{method:'POST'})).json());setTimeout(rPos,2000)}
function showR(d){$('cRes').textContent=d.message||d.error||JSON.stringify(d);$('cRes').style.color=d.error?'var(--red)':'var(--green)';setTimeout(()=>{$('cRes').textContent=''},5000)}

async function hlth(){
  try{const d=await(await fetch('/api/system_health')).json();
  const f=[];for(const[k,v]of Object.entries(d)){if(typeof v==='string'||typeof v==='number')f.push(`<span style="margin-right:12px">${k}: <b style="color:${v==='healthy'||v==='active'||v==='SCANNING'?'var(--green)':(v==='stale'||v==='disconnected'?'var(--red)':'var(--tx1)')}">${v}</b></span>`)}
  $('hlth').innerHTML=f.join('')}catch(e){}
}

connectSSE();rPos();setInterval(rPos,5000);setInterval(hlth,30000);hlth();
</script>
</body>
</html>
"""


# =============================================================================
# MAIN
# =============================================================================

if __name__ == "__main__":
    _start_sse_publisher()
    port = int(os.getenv("DASHBOARD_PORT", 8080))
    logger.info(f"Multi-Agent Dashboard v6.0 starting on port {port}")
    logger.info(f"Open: http://localhost:{port}/")
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
