"""
Binance Futures WebSocket Handler — Production Real-Time Data System
====================================================================
Provides continuous real-time monitoring of:
  • Mark prices for all tracked symbols (1s updates)
  • Kline/candlestick streams (15m, 1h, 4h)
  • 24h tickers (volume, price change)
  • User Data Stream (positions, orders, balance — instant updates)

Architecture:
  WebSocketManager → ThreadedWebsocketManager (python-binance)
  WebSocketDataStore → thread-safe shared state (singleton)
  Both main.py and dashboard.py read from the same data store.

Usage:
  from core.websocket_handler import get_ws_manager, get_ws_data_store
  ws = get_ws_manager(exchange)
  ws.start()
  store = get_ws_data_store()
  price = store.get_price("BTCUSDT")
"""
import json
import logging
import time
import threading
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Any
from collections import defaultdict

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)


# ─── Suppress "Read loop has been closed" log flood from python-binance ──────
# python-binance's start_listener() catches ReadLoopClosed but continues looping,
# producing hundreds of thousands of error log lines.  This filter rate-limits
# the message to at most once per 60 seconds so the log stays usable.

class _ReadLoopSpamFilter(logging.Filter):
    """Rate-limit the infinite 'Error receiving message: Read loop has been
    closed' spam from python-binance's ThreadedApiManager.start_listener."""

    def __init__(self):
        super().__init__()
        self._last_log_time = 0.0
        self._suppressed_count = 0

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if "Read loop has been closed" not in msg:
            return True  # allow all other messages
        now = time.time()
        if now - self._last_log_time < 60:
            self._suppressed_count += 1
            return False  # suppress
        self._last_log_time = now
        if self._suppressed_count:
            record.msg = f"{record.msg} (suppressed {self._suppressed_count} duplicates in last 60s)"
        self._suppressed_count = 0
        return True


# Apply filter to the specific binance library logger that produces the spam
for _logger_name in ("binance.ws.threaded_stream", "binance.ws"):
    logging.getLogger(_logger_name).addFilter(_ReadLoopSpamFilter())

# ─── Singleton instances ──────────────────────────────────────────────────────
_ws_manager_instance = None
_ws_data_store_instance = None
_ws_lock = threading.RLock()   # RLock: get_ws_manager → WebSocketManager.__init__ → get_ws_data_store


def get_ws_data_store() -> "WebSocketDataStore":
    """Get the singleton WebSocketDataStore (creates if needed)."""
    global _ws_data_store_instance
    if _ws_data_store_instance is None:
        with _ws_lock:
            if _ws_data_store_instance is None:
                _ws_data_store_instance = WebSocketDataStore()
    return _ws_data_store_instance


def get_ws_manager(exchange=None) -> "WebSocketManager":
    """Get the singleton WebSocketManager (creates if needed, requires exchange on first call)."""
    global _ws_manager_instance
    if _ws_manager_instance is None:
        with _ws_lock:
            if _ws_manager_instance is None:
                if exchange is None:
                    raise ValueError("exchange required on first call to get_ws_manager()")
                _ws_manager_instance = WebSocketManager(exchange)
    return _ws_manager_instance


# ─── WebSocket Data Store (Thread-Safe Shared State) ─────────────────────────

class WebSocketDataStore:
    """
    Thread-safe in-memory store for all real-time WebSocket data.
    Readable from any thread (main bot, dashboard, position monitor).
    """

    def __init__(self):
        self._lock = threading.RLock()

        # Market data
        self.prices: Dict[str, float] = {}                       # symbol → mark price
        self.price_times: Dict[str, float] = {}                  # symbol → timestamp
        self.tickers: Dict[str, Dict] = {}                       # symbol → 24h ticker
        self.klines: Dict[str, Dict] = {}                        # "SYM_15m" → latest kline
        self.funding_rates: Dict[str, float] = {}                # symbol → funding rate
        self.funding_countdowns: Dict[str, int] = {}             # symbol → ms until next

        # User account data (from User Data Stream)
        self.balance: float = 0.0                                # USDT wallet balance
        self.available_balance: float = 0.0                      # free margin
        self.margin_balance: float = 0.0                         # wallet + unrealized
        self.positions: Dict[str, Dict] = {}                     # symbol → position info
        self.order_updates: List[Dict] = []                      # last N order events
        self.balance_updates: List[Dict] = []                    # last N balance events

        # Connection health
        self.connected: bool = False
        self.user_stream_connected: bool = False
        self.last_message_time: float = 0.0
        self.last_user_message_time: float = 0.0
        self.reconnect_count: int = 0
        self.stream_count: int = 0
        self.message_count: int = 0

        # Callbacks for external consumers (dashboard SSE, etc.)
        self._callbacks: Dict[str, List[Callable]] = defaultdict(list)

    # ── Read methods ────────────────────────────────────────────────────────

    def get_price(self, symbol: str) -> Optional[float]:
        with self._lock:
            return self.prices.get(symbol)

    def get_all_prices(self) -> Dict[str, float]:
        with self._lock:
            return dict(self.prices)

    def get_ticker(self, symbol: str) -> Optional[Dict]:
        with self._lock:
            return self.tickers.get(symbol)

    def get_all_tickers(self) -> Dict[str, Dict]:
        with self._lock:
            return dict(self.tickers)

    def get_kline(self, symbol: str, interval: str) -> Optional[Dict]:
        key = f"{symbol}_{interval}"
        with self._lock:
            return self.klines.get(key)

    def get_funding_rate(self, symbol: str) -> Optional[float]:
        with self._lock:
            return self.funding_rates.get(symbol)

    def get_position(self, symbol: str) -> Optional[Dict]:
        with self._lock:
            return self.positions.get(symbol)

    def get_all_positions(self) -> Dict[str, Dict]:
        with self._lock:
            return dict(self.positions)

    def get_account_info(self) -> Dict:
        with self._lock:
            return {
                "balance": self.balance,
                "available_balance": self.available_balance,
                "margin_balance": self.margin_balance,
                "positions": dict(self.positions),
            }

    def get_recent_order_updates(self, limit: int = 50) -> List[Dict]:
        with self._lock:
            return list(self.order_updates[-limit:])

    def get_health(self) -> Dict:
        now = time.time()
        with self._lock:
            market_age = now - self.last_message_time if self.last_message_time > 0 else -1
            user_age = now - self.last_user_message_time if self.last_user_message_time > 0 else -1
            return {
                "connected": self.connected,
                "user_stream_connected": self.user_stream_connected,
                "last_market_msg_age_s": round(market_age, 1),
                "last_user_msg_age_s": round(user_age, 1),
                "reconnect_count": self.reconnect_count,
                "stream_count": self.stream_count,
                "message_count": self.message_count,
            }

    # ── Write methods (called by WebSocketManager) ──────────────────────────

    def update_price(self, symbol: str, price: float, funding_rate: float = None,
                     next_funding_time: int = None):
        with self._lock:
            self.prices[symbol] = price
            self.price_times[symbol] = time.time()
            self.last_message_time = time.time()
            self.message_count += 1
            if funding_rate is not None:
                self.funding_rates[symbol] = funding_rate
            if next_funding_time is not None:
                self.funding_countdowns[symbol] = next_funding_time
        self._fire("price", {"symbol": symbol, "price": price})

    def update_ticker(self, symbol: str, ticker: Dict):
        with self._lock:
            self.tickers[symbol] = ticker
            self.last_message_time = time.time()
            self.message_count += 1
        self._fire("ticker", {"symbol": symbol, **ticker})

    def update_kline(self, symbol: str, interval: str, kline: Dict):
        key = f"{symbol}_{interval}"
        with self._lock:
            self.klines[key] = kline
            self.last_message_time = time.time()
            self.message_count += 1
        if kline.get("is_closed"):
            self._fire("kline_closed", {"symbol": symbol, "interval": interval, **kline})

    def update_position(self, symbol: str, position: Dict):
        with self._lock:
            if position.get("size", 0) == 0:
                self.positions.pop(symbol, None)
            else:
                self.positions[symbol] = position
            self.last_user_message_time = time.time()
            self.message_count += 1
        self._fire("position", {"symbol": symbol, **position})

    def update_balance(self, balance: float, available: float, margin: float):
        with self._lock:
            self.balance = balance
            self.available_balance = available
            self.margin_balance = margin
            self.balance_updates.append({
                "time": datetime.now(timezone.utc).isoformat(),
                "balance": balance,
                "available": available,
                "margin": margin,
            })
            if len(self.balance_updates) > 200:
                self.balance_updates = self.balance_updates[-100:]
            self.last_user_message_time = time.time()
            self.message_count += 1
        self._fire("balance", {"balance": balance, "available": available, "margin": margin})

    def add_order_update(self, order: Dict):
        with self._lock:
            self.order_updates.append(order)
            if len(self.order_updates) > 500:
                self.order_updates = self.order_updates[-250:]
            self.last_user_message_time = time.time()
            self.message_count += 1
        self._fire("order", order)

    # ── Callback registration ───────────────────────────────────────────────

    def on(self, event: str, callback: Callable):
        """Register a callback for an event type: price, ticker, kline_closed, position, balance, order."""
        self._callbacks[event].append(callback)

    def _fire(self, event: str, data: Dict):
        for cb in self._callbacks.get(event, []):
            try:
                cb(data)
            except Exception as e:
                logger.debug(f"WS callback error ({event}): {e}")


# ─── WebSocket Manager ───────────────────────────────────────────────────────

class WebSocketManager:
    """
    Manages all Binance Futures WebSocket connections.
    Uses python-binance's ThreadedWebsocketManager for reliability.
    """

    def __init__(self, exchange):
        """
        Args:
            exchange: BinanceExchange instance (for API keys + REST fallbacks)
        """
        self.exchange = exchange
        self.store = get_ws_data_store()

        self._twm = None            # ThreadedWebsocketManager
        self._running = False
        self._symbols: List[str] = []
        self._stream_names: Dict[str, str] = {}  # label → stream_name for management
        self._health_thread: Optional[threading.Thread] = None
        self._keepalive_thread: Optional[threading.Thread] = None

        # Config
        self._kline_intervals = ["15m"]  # Primary timeframe streams
        self._include_user_stream = True
        self._reconnect_delay = 5
        self._max_reconnect_delay = 60

        # Dead-stream detection: when a callback receives a ReadLoopClosed error,
        # it sets this flag so the health monitor triggers a full restart.
        self._dead_stream_detected = False
        self._last_restart_time = 0.0
        self._error_lock = threading.Lock()
        self._restart_lock = threading.Lock()  # Prevents concurrent restarts
        self._stream_error_count = 0
        self._last_error_reset = time.time()

    # ── Public API ──────────────────────────────────────────────────────────

    def start(self, symbols: List[str] = None):
        """Start all WebSocket streams."""
        if self._running:
            logger.warning("WebSocket manager already running")
            return

        from binance import ThreadedWebsocketManager

        self._symbols = symbols or []
        self._running = True

        try:
            self._twm = ThreadedWebsocketManager(
                api_key=settings.BINANCE_API_KEY,
                api_secret=settings.BINANCE_API_SECRET,
            )
            logger.info("WebSocket: starting TWM thread...")
            self._twm.start()
            time.sleep(1)  # Allow thread to initialize
            logger.info("WebSocket: TWM thread started")

            # 1) All mark prices stream (covers every symbol, 1s updates)
            name = self._twm.start_all_mark_price_socket(
                callback=self._on_mark_price,
                fast=True,
            )
            self._stream_names["all_mark_price"] = name
            self.store.stream_count += 1
            logger.info("WebSocket: subscribed to ALL mark prices (1s)")

            # 2) Book ticker stream (real-time best bid/ask for all futures)
            name = self._twm.start_all_ticker_futures_socket(
                callback=self._on_ticker,
            )
            self._stream_names["all_book_tickers"] = name
            self.store.stream_count += 1
            logger.info("WebSocket: subscribed to ALL futures book tickers (bid/ask)")

            # 3) 24h mini-ticker stream (volume, price change for all futures)
            try:
                name = self._twm.start_futures_multiplex_socket(
                    callback=self._on_ticker,
                    streams=["!miniTicker@arr"],
                )
                self._stream_names["all_mini_tickers"] = name
                self.store.stream_count += 1
                logger.info("WebSocket: subscribed to ALL futures 24h mini-tickers")
            except Exception as e:
                logger.warning(f"WebSocket: 24h mini-ticker stream failed: {e}")

            # 3) Kline streams for tracked symbols — use multiplex to avoid 50+ connections
            if self._symbols and self._kline_intervals:
                kline_streams = []
                for symbol in self._symbols:
                    for interval in self._kline_intervals:
                        kline_streams.append(f"{symbol.lower()}@kline_{interval}")
                # Binance allows up to 200 streams per multiplex connection
                for batch_i in range(0, len(kline_streams), 200):
                    batch = kline_streams[batch_i:batch_i + 200]
                    try:
                        name = self._twm.start_futures_multiplex_socket(
                            callback=self._on_kline,
                            streams=batch,
                        )
                        self._stream_names[f"kline_multiplex_{batch_i}"] = name
                        self.store.stream_count += 1
                    except Exception as e:
                        logger.warning(f"WebSocket: kline multiplex batch {batch_i} failed: {e}")

            if self._symbols:
                logger.info(f"WebSocket: subscribed to klines for {len(self._symbols)} symbols ({', '.join(self._kline_intervals)})")

            # 4) User Data Stream (account, orders, positions)
            if self._include_user_stream:
                try:
                    name = self._twm.start_futures_user_socket(
                        callback=self._on_user_data,
                    )
                    self._stream_names["user_data"] = name
                    self.store.user_stream_connected = True
                    self.store.stream_count += 1
                    logger.info("WebSocket: User Data Stream connected (positions, orders, balance)")
                except Exception as e:
                    logger.error(f"WebSocket: User Data Stream failed: {e}")
                    self.store.user_stream_connected = False

            self.store.connected = True
            logger.info(f"WebSocket: {self.store.stream_count} streams active")

            # Start health monitor thread
            self._health_thread = threading.Thread(target=self._health_monitor, daemon=True)
            self._health_thread.start()

        except Exception as e:
            logger.error(f"WebSocket: failed to start: {e}")
            self.store.connected = False
            self._running = False

    def stop(self):
        """Stop all WebSocket streams."""
        self._running = False
        self.store.connected = False
        self.store.user_stream_connected = False

        if self._twm:
            try:
                self._twm.stop()
                logger.info("WebSocket: all streams stopped")
            except Exception as e:
                logger.warning(f"WebSocket: error stopping: {e}")
            self._twm = None

        self._stream_names.clear()
        self.store.stream_count = 0

    def restart(self, symbols: List[str] = None):
        """Restart all streams (e.g., after symbol list changes)."""
        if not self._restart_lock.acquire(blocking=False):
            logger.info("WebSocket: restart already in progress, skipping")
            return
        try:
            logger.info("WebSocket: restarting all streams...")
            self.stop()
            time.sleep(2)
            self.store.reconnect_count += 1
            self.start(symbols or self._symbols)
        finally:
            self._restart_lock.release()

    def update_symbols(self, symbols: List[str]):
        """Update tracked symbols — restart kline multiplex with new list."""
        new_symbols = set(symbols) - set(self._symbols)
        removed = set(self._symbols) - set(symbols)

        if not new_symbols and not removed:
            return  # No change

        self._symbols = list(symbols)

        # Stop existing kline multiplex streams
        for key in list(self._stream_names.keys()):
            if key.startswith("kline_multiplex_"):
                sname = self._stream_names.pop(key, None)
                if sname and self._twm:
                    try:
                        self._twm.stop_socket(sname)
                        self.store.stream_count -= 1
                    except Exception:
                        pass

        # Re-create kline multiplex with updated symbol list
        if self._symbols and self._kline_intervals:
            kline_streams = []
            for symbol in self._symbols:
                for interval in self._kline_intervals:
                    kline_streams.append(f"{symbol.lower()}@kline_{interval}")
            for batch_i in range(0, len(kline_streams), 200):
                batch = kline_streams[batch_i:batch_i + 200]
                try:
                    name = self._twm.start_futures_multiplex_socket(
                        callback=self._on_kline,
                        streams=batch,
                    )
                    self._stream_names[f"kline_multiplex_{batch_i}"] = name
                    self.store.stream_count += 1
                except Exception as e:
                    logger.warning(f"WebSocket: kline multiplex update failed: {e}")

        if new_symbols:
            logger.info(f"WebSocket: added kline streams for {', '.join(new_symbols)}")
        if removed:
            logger.info(f"WebSocket: removed kline streams for {', '.join(removed)}")

    @property
    def is_running(self) -> bool:
        return self._running and self.store.connected

    # ── Dead-stream detection ───────────────────────────────────────────────

    def _handle_stream_error(self, msg: Dict, stream_label: str):
        """Called by any callback that receives an error message.
        If the error is ReadLoopClosed (dead socket), schedules a full restart."""
        error_type = str(msg.get("type", ""))
        error_msg = str(msg.get("m", ""))

        is_dead = ("ReadLoopClosed" in error_type
                   or "Read loop" in error_msg
                   or "ConnectionClosed" in error_type)

        if not is_dead:
            logger.warning(f"WebSocket stream error ({stream_label}): {error_type}: {error_msg}")
            return

        with self._error_lock:
            self._stream_error_count += 1
            # Debounce: only request one restart per 60 seconds
            now = time.time()
            if now - self._last_restart_time < 60:
                return
            self._dead_stream_detected = True
            self._last_restart_time = now

        logger.warning(
            f"WebSocket: dead stream detected ({stream_label}), scheduling full restart..."
        )
        # Restart in a separate thread so the callback returns immediately
        threading.Thread(target=self._safe_restart, daemon=True, name="ws-restart").start()

    def _safe_restart(self):
        """Restart all WebSocket streams from a background thread."""
        try:
            time.sleep(3)  # Let other error callbacks settle
            if self._running:
                logger.info("WebSocket: executing safe restart...")
                self.restart(self._symbols)
                with self._error_lock:
                    self._dead_stream_detected = False
                    self._stream_error_count = 0
                    self._last_error_reset = time.time()
        except Exception as e:
            logger.error(f"WebSocket: safe restart failed: {e}")

    # ── Message Handlers ────────────────────────────────────────────────────

    @staticmethod
    def _unwrap(msg):
        """Unwrap TWM stream wrapper: {stream: ..., data: ...} → data."""
        if isinstance(msg, dict) and "data" in msg:
            return msg["data"]
        return msg

    def _on_mark_price(self, msg: Dict):
        """Handle mark price updates (all symbols, 1s)."""
        try:
            if isinstance(msg, dict) and msg.get("e") == "error":
                self._handle_stream_error(msg, "mark_price")
                return

            # Unwrap TWM stream wrapper then handle list or single item
            data = self._unwrap(msg)
            items = data if isinstance(data, list) else [data]

            for item in items:
                if not isinstance(item, dict):
                    continue
                symbol = item.get("s")
                if not symbol:
                    continue

                price = float(item.get("p", 0))
                if price <= 0:
                    continue

                funding_rate = None
                next_funding = None
                try:
                    fr = item.get("r")
                    if fr is not None:
                        funding_rate = float(fr)
                except (ValueError, TypeError):
                    pass
                try:
                    nft = item.get("T")
                    if nft is not None:
                        next_funding = int(nft)
                except (ValueError, TypeError):
                    pass

                self.store.update_price(symbol, price, funding_rate, next_funding)
        except Exception as e:
            logger.debug(f"WS mark_price handler error: {e}")

    def _on_ticker(self, msg: Dict):
        """Handle ticker updates — supports both bookTicker and 24hTicker formats."""
        try:
            if isinstance(msg, dict) and msg.get("e") == "error":
                self._handle_stream_error(msg, "ticker")
                return

            data = self._unwrap(msg)
            items = data if isinstance(data, list) else [data]

            for item in items:
                if not isinstance(item, dict):
                    continue
                symbol = item.get("s")
                if not symbol:
                    continue

                event = item.get("e", "")

                if event == "bookTicker":
                    # Real-time best bid/ask stream
                    bid = float(item.get("b", 0))
                    ask = float(item.get("a", 0))
                    mid = (bid + ask) / 2 if bid > 0 and ask > 0 else 0
                    spread = (ask - bid) / mid * 100 if mid > 0 else 0
                    existing = self.store.tickers.get(symbol, {})
                    ticker = {
                        **existing,  # preserve 24h fields if set
                        "best_bid": bid,
                        "best_bid_qty": float(item.get("B", 0)),
                        "best_ask": ask,
                        "best_ask_qty": float(item.get("A", 0)),
                        "mid_price": mid,
                        "spread_pct": round(spread, 6),
                    }
                    self.store.update_ticker(symbol, ticker)

                elif event in ("24hrTicker", "24hrMiniTicker"):
                    # 24h rolling stats (from !ticker@arr or !miniTicker@arr)
                    existing = self.store.tickers.get(symbol, {})
                    close_price = float(item.get("c", 0))
                    open_price = float(item.get("o", 0))
                    # P field exists in 24hrTicker but not miniTicker
                    change_pct = float(item.get("P", 0))
                    if change_pct == 0 and open_price > 0 and close_price > 0:
                        change_pct = round((close_price - open_price) / open_price * 100, 4)
                    ticker = {
                        **existing,  # preserve bid/ask fields if set
                        "price_change_pct": change_pct,
                        "volume": float(item.get("v", 0)),
                        "quote_volume": float(item.get("q", 0)),
                        "high": float(item.get("h", 0)),
                        "low": float(item.get("l", 0)),
                        "last_price": close_price,
                        "open_price": open_price,
                    }
                    # Only present in full 24hrTicker
                    if "w" in item:
                        ticker["weighted_avg_price"] = float(item["w"])
                    if "n" in item:
                        ticker["trades_count"] = int(item["n"])
                    self.store.update_ticker(symbol, ticker)

                else:
                    # Unknown ticker event — try generic parsing
                    ticker = {
                        "last_price": float(item.get("c", 0) or item.get("p", 0)),
                        "volume": float(item.get("v", 0)),
                    }
                    if ticker["last_price"] > 0:
                        self.store.update_ticker(symbol, ticker)
        except Exception as e:
            logger.debug(f"WS ticker handler error: {e}")

    def _on_kline(self, msg: Dict):
        """Handle kline/candlestick updates (both regular and continuous klines)."""
        try:
            if isinstance(msg, dict) and msg.get("e") == "error":
                self._handle_stream_error(msg, "kline")
                return

            data = self._unwrap(msg)
            if not isinstance(data, dict):
                return

            event = data.get("e", "")
            if event == "continuous_kline":
                # Continuous contract kline: symbol in "ps" field
                symbol = data.get("ps")
            elif event == "kline":
                symbol = data.get("s")
            else:
                return

            k = data.get("k", {})
            interval = k.get("i", "15m")

            kline = {
                "open_time": k.get("t"),
                "close_time": k.get("T"),
                "open": float(k.get("o", 0)),
                "high": float(k.get("h", 0)),
                "low": float(k.get("l", 0)),
                "close": float(k.get("c", 0)),
                "volume": float(k.get("v", 0)),
                "quote_volume": float(k.get("q", 0)),
                "trades": int(k.get("n", 0)),
                "is_closed": k.get("x", False),
            }
            self.store.update_kline(symbol, interval, kline)
        except Exception as e:
            logger.debug(f"WS kline handler error: {e}")

    def _on_user_data(self, msg: Dict):
        """Handle User Data Stream events (account, orders, positions)."""
        try:
            data = self._unwrap(msg)
            if isinstance(data, dict) and data.get("e") == "error":
                self._handle_stream_error(data, "user_data")
                return

            event_type = data.get("e") if isinstance(data, dict) else None

            if event_type == "ACCOUNT_UPDATE":
                self._handle_account_update(data)

            elif event_type == "ORDER_TRADE_UPDATE":
                self._handle_order_update(data)

            elif event_type == "MARGIN_CALL":
                self._handle_margin_call(data)

            elif event_type == "ACCOUNT_CONFIG_UPDATE":
                logger.info(f"WebSocket: account config updated: {data}")

            elif event_type == "listenKeyExpired":
                logger.warning("WebSocket: listenKey expired, reconnecting user stream...")
                self._reconnect_user_stream()

        except Exception as e:
            logger.error(f"WS user data handler error: {e}")

    def _handle_account_update(self, msg: Dict):
        """Process ACCOUNT_UPDATE events."""
        try:
            data = msg.get("a", {})
            reason = data.get("m", "UNKNOWN")

            # Update balances
            for b in data.get("B", []):
                if b.get("a") == "USDT":
                    balance = float(b.get("wb", 0))
                    cross_wallet = float(b.get("cw", 0))
                    balance_change = float(b.get("bc", 0))
                    self.store.update_balance(
                        balance=balance,
                        available=cross_wallet,
                        margin=balance,  # Simplified; real margin = wallet + unrealized
                    )
                    if abs(balance_change) > 0.001:
                        logger.info(f"WebSocket: balance update ({reason}): ${balance:.4f} (change: ${balance_change:+.4f})")

            # Update positions
            for p in data.get("P", []):
                symbol = p.get("s")
                if not symbol:
                    continue

                amt = float(p.get("pa", 0))
                entry = float(p.get("ep", 0))
                unrealized = float(p.get("up", 0))

                position = {
                    "symbol": symbol,
                    "side": "LONG" if amt > 0 else "SHORT" if amt < 0 else "NONE",
                    "size": abs(amt),
                    "entry_price": entry,
                    "unrealized_pnl": unrealized,
                    "margin_type": p.get("mt", "cross"),
                    "update_reason": reason,
                    "update_time": datetime.now(timezone.utc).isoformat(),
                }
                self.store.update_position(symbol, position)

                if abs(amt) > 0:
                    logger.info(
                        f"WebSocket: position {symbol} {'LONG' if amt > 0 else 'SHORT'} "
                        f"size={abs(amt)} entry=${entry:.4f} uPnL=${unrealized:+.4f} ({reason})"
                    )
                else:
                    logger.info(f"WebSocket: position CLOSED {symbol} ({reason})")

        except Exception as e:
            logger.error(f"WS account update handler error: {e}")

    def _handle_order_update(self, msg: Dict):
        """Process ORDER_TRADE_UPDATE events."""
        try:
            o = msg.get("o", {})

            order = {
                "symbol": o.get("s"),
                "side": o.get("S"),
                "type": o.get("o"),
                "status": o.get("X"),
                "order_id": o.get("i"),
                "price": float(o.get("p", 0)),
                "avg_price": float(o.get("ap", 0)),
                "stop_price": float(o.get("sp", 0)),
                "quantity": float(o.get("q", 0)),
                "filled_qty": float(o.get("z", 0)),
                "realized_pnl": float(o.get("rp", 0)),
                "commission": float(o.get("n", 0)),
                "time": datetime.now(timezone.utc).isoformat(),
                "reduce_only": o.get("R", False),
                "close_position": o.get("cp", False),
                "working_type": o.get("wt"),
            }
            self.store.add_order_update(order)

            status = order["status"]
            symbol = order["symbol"]

            if status == "FILLED":
                pnl = order["realized_pnl"]
                pnl_str = f" PnL=${pnl:+.4f}" if abs(pnl) > 0.0001 else ""
                logger.info(
                    f"WebSocket: ORDER FILLED {order['side']} {symbol} "
                    f"qty={order['filled_qty']} @ ${order['avg_price']:.4f}"
                    f" ({order['type']}){pnl_str}"
                )
            elif status == "CANCELED":
                logger.info(f"WebSocket: order CANCELED {symbol} #{order['order_id']}")
            elif status == "NEW":
                logger.debug(f"WebSocket: new order {order['side']} {symbol} {order['type']}")
            elif status == "EXPIRED":
                logger.info(f"WebSocket: order EXPIRED {symbol} #{order['order_id']} ({order['type']})")

        except Exception as e:
            logger.error(f"WS order update handler error: {e}")

    def _handle_margin_call(self, msg: Dict):
        """Process MARGIN_CALL events — critical alert."""
        try:
            positions = msg.get("p", [])
            for p in positions:
                symbol = p.get("s")
                side = p.get("ps")
                margin_type = p.get("mt")
                logger.warning(
                    f"!!! MARGIN CALL: {symbol} {side} margin_type={margin_type} !!!"
                )
            self.store._fire("margin_call", {"positions": positions})
        except Exception as e:
            logger.error(f"WS margin call handler error: {e}")

    def _reconnect_user_stream(self):
        """Reconnect the User Data Stream after listenKey expires.
        H4 FIX: Force full position sync via REST after reconnect."""
        if not self._running:
            return
        try:
            old_name = self._stream_names.pop("user_data", None)
            if old_name and self._twm:
                try:
                    self._twm.stop_socket(old_name)
                except Exception:
                    pass

            time.sleep(2)
            name = self._twm.start_futures_user_socket(callback=self._on_user_data)
            self._stream_names["user_data"] = name
            self.store.user_stream_connected = True
            logger.info("WebSocket: User Data Stream reconnected")
            
            # H4: Force full position/balance sync via REST after reconnect gap
            try:
                from core.exchange import BinanceExchange
                # Use the exchange instance that created this WS manager
                positions = self.exchange.get_positions()
                for pos in positions:
                    self.store.update_position(pos['symbol'], pos)
                balance_info = self.exchange.get_account_balance().get('USDT', {})
                if balance_info:
                    self.store.update_balance(
                        balance=balance_info.get('wallet_balance', 0),
                        available=balance_info.get('available_balance', 0),
                        margin=balance_info.get('margin_balance', 0),
                    )
                logger.info(f"WebSocket: post-reconnect sync: {len(positions)} positions refreshed")
            except Exception as sync_err:
                logger.warning(f"WebSocket: post-reconnect sync failed: {sync_err}")
                
        except Exception as e:
            logger.error(f"WebSocket: user stream reconnect failed: {e}")
            self.store.user_stream_connected = False

    # ── Health Monitor ──────────────────────────────────────────────────────

    def _health_monitor(self):
        """Background thread: check stream health, auto-reconnect if stale."""
        STALE_THRESHOLD = 30  # seconds without any market message
        USER_STALE_THRESHOLD = 300  # 5 min for user stream (less frequent)
        ERROR_RATE_THRESHOLD = 50  # errors per 60s window → force restart

        while self._running:
            try:
                time.sleep(15)
                if not self._running:
                    break

                now = time.time()
                health = self.store.get_health()

                # ── Check 1: Dead stream flag (set by _handle_stream_error) ──
                # _safe_restart already handles this, but double-check as backup
                if self._dead_stream_detected:
                    elapsed_since_restart = now - self._last_restart_time
                    if elapsed_since_restart > 90:
                        # _safe_restart didn't clear the flag — force another
                        logger.warning("WebSocket: dead_stream flag still set after 90s, forcing restart")
                        self._dead_stream_detected = False
                        self.restart(self._symbols)
                        continue

                # ── Check 2: Error rate (catches spam even if flag was missed) ──
                with self._error_lock:
                    window = now - self._last_error_reset
                    if window > 60:
                        error_rate = self._stream_error_count
                        self._stream_error_count = 0
                        self._last_error_reset = now
                    else:
                        error_rate = 0  # Wait for full window

                if error_rate > ERROR_RATE_THRESHOLD:
                    logger.warning(
                        f"WebSocket: high error rate ({error_rate} errors/60s), restarting..."
                    )
                    self.restart(self._symbols)
                    continue

                # ── Check 3: Market data staleness ──
                market_age = health["last_market_msg_age_s"]
                if market_age > STALE_THRESHOLD and market_age > 0:
                    logger.warning(
                        f"WebSocket: market data stale ({market_age:.0f}s), restarting..."
                    )
                    self.restart(self._symbols)
                    continue

                # Log health periodically (every ~5 min)
                if int(now) % 300 < 16:
                    with self._error_lock:
                        err_count = self._stream_error_count
                    logger.info(
                        f"WebSocket health: {health['stream_count']} streams, "
                        f"{health['message_count']} msgs, "
                        f"market_age={health['last_market_msg_age_s']:.0f}s, "
                        f"user_age={health['last_user_msg_age_s']:.0f}s, "
                        f"errors_window={err_count}"
                    )

            except Exception as e:
                logger.error(f"WebSocket health monitor error: {e}")
                time.sleep(10)

        logger.info("WebSocket health monitor stopped")
