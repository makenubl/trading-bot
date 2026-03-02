"""
Bot Activity Logger — Shared module for real-time bot status tracking.

Writes a JSON file that the dashboard reads to show live bot status,
current activity, and reasons for not trading.
"""
import os
import json
import threading
import re
from datetime import datetime, timezone
from collections import deque

ACTIVITY_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "bot_activity.json")
_lock = threading.Lock()

# Keep last N events in memory for speed
_events = deque(maxlen=200)
_current_status = {
    "state": "OFFLINE",           # ONLINE, SCANNING, TRADING, PAUSED, OFFLINE
    "message": "Bot not started",
    "since": None,
    "scan_count": 0,
    "pairs_scanned": 0,
    "last_scan_time": None,
    "active_filters": [],         # List of active filters blocking trades
}


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _save():
    """Persist to disk (debounced by caller)"""
    try:
        payload = {
            "status": dict(_current_status),
            "events": list(_events),
            "updated_at": _now_iso(),
        }
        os.makedirs(os.path.dirname(ACTIVITY_FILE), exist_ok=True)
        with open(ACTIVITY_FILE, "w") as f:
            json.dump(payload, f, indent=2)
    except Exception:
        pass


def set_status(state: str, message: str, **extra):
    """Update the bot's current status"""
    with _lock:
        _current_status["state"] = state
        _current_status["message"] = message
        _current_status["since"] = _now_iso()
        _current_status.update(extra)
        _save()


def log_event(category: str, message: str, level: str = "info", **extra):
    """
    Log a bot activity event.
    
    Categories: scan, signal, trade, risk, regime, filter, error, system
    Levels: info, warning, blocked, success, error
    """
    event = {
        "timestamp": _now_iso(),
        "category": category,
        "level": level,
        "message": message,
    }
    event.update(extra)
    with _lock:
        _events.append(event)
        _save()


def log_trade_skip(symbol: str, reason: str, category: str = "filter"):
    """Log why a trade was skipped"""
    log_event(category, f"{symbol}: {reason}", level="blocked", symbol=symbol, reason=reason)


def log_scan_result(pairs_count: int, signals_found: int, trades_executed: int):
    """Log a scan cycle result"""
    with _lock:
        _current_status["scan_count"] = _current_status.get("scan_count", 0) + 1
        _current_status["pairs_scanned"] = pairs_count
        _current_status["last_scan_time"] = _now_iso()
    log_event("scan", 
              f"Scanned {pairs_count} pairs → {signals_found} signals → {trades_executed} trades",
              level="info",
              pairs=pairs_count, signals=signals_found, trades=trades_executed)


def log_trading_paused(reason: str):
    """Log when trading is paused with reason"""
    reason_text = str(reason or "")
    # Compatibility: migrate old percent-based daily loss pause messages to current USD policy.
    if "daily loss limit reached" in reason_text.lower() and "%" in reason_text:
        try:
            from config import settings
            pct_limit = float(getattr(settings, "DAILY_LOSS_LIMIT_PCT", 0.0) or 0.0)
            usd_limit = float(getattr(settings, "DAILY_LOSS_LIMIT_USD", 0.0) or 0.0)
            if pct_limit <= 0 and usd_limit > 0:
                match = re.search(r"\((-?\d+(?:\.\d+)?)%\)", reason_text)
                if match:
                    legacy_pct = float(match.group(1))
                    reason_text = f"Legacy daily-loss pause ({legacy_pct:.2f}%) ignored; active policy is USD-only (limit ${usd_limit:.2f})"
        except Exception:
            pass
    set_status("PAUSED", reason_text)
    log_event("risk", f"Trading paused: {reason_text}", level="blocked", reason=reason_text)


def log_active_filters(filters: list):
    """Update the list of currently active filters"""
    with _lock:
        _current_status["active_filters"] = filters
        _save()


def get_activity():
    """Read the current activity state (for dashboard)"""
    try:
        with open(ACTIVITY_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return {
            "status": dict(_current_status),
            "events": list(_events),
            "updated_at": _now_iso(),
        }
