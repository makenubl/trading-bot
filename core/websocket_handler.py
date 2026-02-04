"""
WebSocket handler for real-time market data
"""
import json
import threading
import time
from typing import Callable, Dict, List, Optional
from binance.websocket.um_futures.websocket_client import UMFuturesWebsocketClient

from utils.logger import get_logger

logger = get_logger(__name__)


class BinanceWebSocket:
    """WebSocket client for real-time Binance Futures data"""
    
    def __init__(self):
        self.ws_client = None
        self.callbacks: Dict[str, List[Callable]] = {
            'kline': [],
            'mark_price': [],
            'ticker': [],
            'depth': [],
        }
        self.subscriptions = set()
        self._running = False
        self._reconnect_delay = 5
        
    def start(self):
        """Start WebSocket connection"""
        self._running = True
        self._connect()
        
    def _connect(self):
        """Establish WebSocket connection"""
        try:
            self.ws_client = UMFuturesWebsocketClient(
                on_message=self._on_message,
                on_error=self._on_error,
                on_close=self._on_close,
                on_open=self._on_open,
            )
            logger.info("WebSocket connection established")
        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}")
            if self._running:
                time.sleep(self._reconnect_delay)
                self._connect()
    
    def _on_open(self, ws):
        """Handle connection open"""
        logger.info("WebSocket connected")
        # Resubscribe to all streams
        for sub in self.subscriptions:
            self._subscribe(sub)
    
    def _on_message(self, ws, message):
        """Handle incoming message"""
        try:
            data = json.loads(message)
            
            # Determine message type and dispatch
            if 'e' in data:
                event_type = data['e']
                
                if event_type == 'kline':
                    for callback in self.callbacks['kline']:
                        callback(data)
                        
                elif event_type == 'markPriceUpdate':
                    for callback in self.callbacks['mark_price']:
                        callback(data)
                        
                elif event_type == '24hrTicker':
                    for callback in self.callbacks['ticker']:
                        callback(data)
                        
                elif event_type == 'depthUpdate':
                    for callback in self.callbacks['depth']:
                        callback(data)
                        
        except json.JSONDecodeError:
            logger.error(f"Failed to parse WebSocket message: {message}")
        except Exception as e:
            logger.error(f"Error processing WebSocket message: {e}")
    
    def _on_error(self, ws, error):
        """Handle WebSocket error"""
        logger.error(f"WebSocket error: {error}")
    
    def _on_close(self, ws, close_status_code, close_msg):
        """Handle connection close"""
        logger.warning(f"WebSocket closed: {close_status_code} - {close_msg}")
        if self._running:
            logger.info(f"Reconnecting in {self._reconnect_delay} seconds...")
            time.sleep(self._reconnect_delay)
            self._connect()
    
    def _subscribe(self, stream: str):
        """Internal subscribe to a stream"""
        if self.ws_client:
            # Parse stream type and subscribe
            pass  # Handled by specific subscribe methods
    
    def subscribe_kline(self, symbol: str, interval: str, callback: Callable):
        """Subscribe to kline/candlestick stream"""
        self.callbacks['kline'].append(callback)
        stream = f"{symbol.lower()}@kline_{interval}"
        self.subscriptions.add(stream)
        
        if self.ws_client:
            self.ws_client.kline(symbol=symbol, interval=interval)
            logger.info(f"Subscribed to {symbol} {interval} klines")
    
    def subscribe_mark_price(self, symbol: str, callback: Callable):
        """Subscribe to mark price stream"""
        self.callbacks['mark_price'].append(callback)
        stream = f"{symbol.lower()}@markPrice"
        self.subscriptions.add(stream)
        
        if self.ws_client:
            self.ws_client.mark_price(symbol=symbol, speed=1)
            logger.info(f"Subscribed to {symbol} mark price")
    
    def subscribe_ticker(self, symbol: str, callback: Callable):
        """Subscribe to 24hr ticker stream"""
        self.callbacks['ticker'].append(callback)
        stream = f"{symbol.lower()}@ticker"
        self.subscriptions.add(stream)
        
        if self.ws_client:
            self.ws_client.ticker(symbol=symbol)
            logger.info(f"Subscribed to {symbol} ticker")
    
    def subscribe_depth(self, symbol: str, callback: Callable, levels: int = 10):
        """Subscribe to order book depth stream"""
        self.callbacks['depth'].append(callback)
        stream = f"{symbol.lower()}@depth{levels}"
        self.subscriptions.add(stream)
        
        if self.ws_client:
            self.ws_client.partial_book_depth(symbol=symbol, level=levels, speed=100)
            logger.info(f"Subscribed to {symbol} depth")
    
    def stop(self):
        """Stop WebSocket connection"""
        self._running = False
        if self.ws_client:
            self.ws_client.stop()
            logger.info("WebSocket stopped")


class DataAggregator:
    """Aggregates real-time data from WebSocket"""
    
    def __init__(self):
        self.latest_prices: Dict[str, float] = {}
        self.latest_klines: Dict[str, Dict] = {}
        self.funding_rates: Dict[str, float] = {}
        self._lock = threading.Lock()
    
    def update_price(self, symbol: str, price: float):
        """Update latest price"""
        with self._lock:
            self.latest_prices[symbol] = price
    
    def update_kline(self, symbol: str, interval: str, kline: Dict):
        """Update latest kline"""
        key = f"{symbol}_{interval}"
        with self._lock:
            self.latest_klines[key] = kline
    
    def get_price(self, symbol: str) -> Optional[float]:
        """Get latest price"""
        with self._lock:
            return self.latest_prices.get(symbol)
    
    def get_kline(self, symbol: str, interval: str) -> Optional[Dict]:
        """Get latest kline"""
        key = f"{symbol}_{interval}"
        with self._lock:
            return self.latest_klines.get(key)
