"""
Hourly Report Engine — collects snapshots every hour and persists them.

Each snapshot records:
  - timestamp (UTC)
  - account balance + available margin
  - open position count & unrealised PnL
  - trades executed in the last hour (with PnL)
  - cumulative daily PnL at that hour
  - regime at that moment
  - number of scans / signals / skips

The report history is stored as a JSON file and served via dashboard API.
"""
import os
import json
import threading
import time
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional

from utils.logger import get_logger

logger = get_logger(__name__)

REPORT_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "hourly_reports.json")
MAX_REPORTS = 168  # Keep up to 7 days of hourly data


def _load_reports() -> List[Dict]:
    try:
        if os.path.exists(REPORT_FILE):
            with open(REPORT_FILE, "r") as f:
                return json.load(f)
    except Exception:
        pass
    return []


def _save_reports(reports: List[Dict]):
    try:
        os.makedirs(os.path.dirname(REPORT_FILE), exist_ok=True)
        with open(REPORT_FILE, "w") as f:
            json.dump(reports[-MAX_REPORTS:], f, indent=1, default=str)
    except Exception as e:
        logger.warning(f"[HourlyReport] save error: {e}")


class HourlyReporter:
    """
    Generates and stores hourly performance snapshots.

    Call `capture()` every hour (or on-demand) to record the current state.
    The dashboard reads the stored reports via `get_reports()`.
    """

    def __init__(self):
        self._reports: List[Dict] = _load_reports()
        self._exchange = None
        self._risk_manager = None
        self._regime_detector = None
        self._lock = threading.Lock()

        # Counters reset each hour
        self._scans = 0
        self._signals = 0
        self._skips = 0
        self._trades_this_hour: List[Dict] = []

    def set_components(self, exchange=None, risk_manager=None, regime_detector=None):
        self._exchange = exchange
        self._risk_manager = risk_manager
        self._regime_detector = regime_detector

    # ── Increment counters (called from main.py) ─────────────────────────

    def record_scan(self, pairs_count: int = 0):
        self._scans += 1

    def record_signal(self):
        self._signals += 1

    def record_skip(self):
        self._skips += 1

    def record_trade(self, trade_info: Dict):
        self._trades_this_hour.append(trade_info)

    # ── Capture snapshot ─────────────────────────────────────────────────

    def capture(self) -> Dict:
        """Take one hourly snapshot and persist it."""
        now = datetime.now(timezone.utc)

        # Account data
        balance = 0.0
        available = 0.0
        open_positions = 0
        unrealised_pnl = 0.0
        if self._exchange:
            try:
                balance = self._exchange.get_total_balance()
                available = self._exchange.get_usdt_balance()
                positions = self._exchange.get_positions()
                for p in positions:
                    if float(p.get("positionAmt", 0)) != 0:
                        open_positions += 1
                        unrealised_pnl += float(p.get("unRealizedProfit", 0))
            except Exception:
                pass

        # Daily PnL from risk manager
        daily_pnl = 0.0
        daily_trades = 0
        daily_wins = 0
        daily_losses = 0
        win_rate = 0.0
        if self._risk_manager:
            try:
                rpt = self._risk_manager.get_daily_report()
                daily_pnl = rpt.get("pnl", 0)
                daily_trades = rpt.get("trades", 0)
                daily_wins = rpt.get("wins", 0)
                daily_losses = rpt.get("losses", 0)
                win_rate = rpt.get("win_rate", 0)
            except Exception:
                pass

        # Regime
        regime = "N/A"
        if self._regime_detector:
            try:
                from config import settings as _s
                if getattr(_s, "REGIME_DETECTION_ENABLED", False):
                    rs = self._regime_detector.get_regime()
                    regime = rs.regime.value
            except Exception:
                pass

        # Trades in the last hour
        hour_trades = list(self._trades_this_hour)
        hour_pnl = sum(t.get("pnl", 0) for t in hour_trades)

        snapshot = {
            "timestamp": now.isoformat(),
            "hour": now.strftime("%Y-%m-%d %H:00 UTC"),
            "balance": round(balance, 2),
            "available": round(available, 2),
            "open_positions": open_positions,
            "unrealised_pnl": round(unrealised_pnl, 4),
            "daily_pnl": round(daily_pnl, 4),
            "daily_trades": daily_trades,
            "daily_wins": daily_wins,
            "daily_losses": daily_losses,
            "daily_win_rate": round(win_rate, 1),
            "hour_trades": len(hour_trades),
            "hour_pnl": round(hour_pnl, 4),
            "hour_trade_details": hour_trades[:20],  # Cap detail list
            "scans": self._scans,
            "signals": self._signals,
            "skips": self._skips,
            "regime": regime,
        }

        with self._lock:
            self._reports.append(snapshot)
            self._reports = self._reports[-MAX_REPORTS:]
            _save_reports(self._reports)

        # Reset hourly counters
        self._scans = 0
        self._signals = 0
        self._skips = 0
        self._trades_this_hour.clear()

        logger.info(
            f"[HourlyReport] Snapshot: balance=${balance:.2f}, "
            f"daily_pnl=${daily_pnl:.4f}, hour_trades={len(hour_trades)}, "
            f"regime={regime}"
        )
        return snapshot

    # ── Query ────────────────────────────────────────────────────────────

    def get_reports(self, limit: int = 48) -> List[Dict]:
        """Return the most recent `limit` hourly snapshots."""
        with self._lock:
            return list(self._reports[-limit:])

    def get_latest(self) -> Optional[Dict]:
        with self._lock:
            return self._reports[-1] if self._reports else None

    def get_summary(self) -> Dict:
        """Aggregate summary across all stored reports."""
        with self._lock:
            reports = list(self._reports)
        if not reports:
            return {"count": 0}

        balances = [r["balance"] for r in reports if r["balance"] > 0]
        total_hour_trades = sum(r.get("hour_trades", 0) for r in reports)
        total_hour_pnl = sum(r.get("hour_pnl", 0) for r in reports)
        total_scans = sum(r.get("scans", 0) for r in reports)

        return {
            "count": len(reports),
            "first": reports[0]["hour"],
            "last": reports[-1]["hour"],
            "latest_balance": reports[-1]["balance"],
            "min_balance": round(min(balances), 2) if balances else 0,
            "max_balance": round(max(balances), 2) if balances else 0,
            "total_hour_trades": total_hour_trades,
            "total_hour_pnl": round(total_hour_pnl, 4),
            "total_scans": total_scans,
        }


# ─── Background scheduler thread ────────────────────────────────────────────

_reporter: Optional[HourlyReporter] = None


def get_hourly_reporter() -> HourlyReporter:
    global _reporter
    if _reporter is None:
        _reporter = HourlyReporter()
    return _reporter


def start_hourly_reporter(exchange=None, risk_manager=None, regime_detector=None):
    """Start background thread that captures a snapshot every hour."""
    reporter = get_hourly_reporter()
    reporter.set_components(exchange, risk_manager, regime_detector)

    # Take an immediate first snapshot
    reporter.capture()

    def _loop():
        while True:
            # Sleep until the top of the next hour
            now = datetime.now(timezone.utc)
            next_hour = (now + timedelta(hours=1)).replace(minute=0, second=5, microsecond=0)
            sleep_secs = (next_hour - now).total_seconds()
            time.sleep(max(sleep_secs, 60))
            try:
                reporter.capture()
            except Exception as e:
                logger.error(f"[HourlyReport] capture error: {e}")

    t = threading.Thread(target=_loop, daemon=True, name="hourly_reporter")
    t.start()
    logger.info("[HourlyReport] Background reporter started")
