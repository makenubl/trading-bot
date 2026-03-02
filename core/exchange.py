"""
Binance Futures Exchange Interface
v2.0 — Rate limiting, ISOLATED margin, leverage brackets, min notional
"""
import time
import threading
from collections import deque
from typing import Optional, Dict, List, Any
from binance.client import Client
from binance.exceptions import BinanceAPIException
import pandas as pd

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)


class RateLimiter:
    """Sliding-window rate limiter for Binance API (1200 req/min order, 2400 req/min weight)."""

    def __init__(self, max_calls: int = 1100, window_sec: int = 60):
        self._max_calls = max_calls
        self._window = window_sec
        self._calls: deque = deque()
        self._lock = threading.Lock()
        self._total_calls = 0

    def acquire(self, weight: int = 1):
        """Block until we can safely make the API call."""
        with self._lock:
            now = time.time()
            # Purge old entries
            while self._calls and self._calls[0] < now - self._window:
                self._calls.popleft()

            if len(self._calls) + weight >= self._max_calls:
                sleep_time = self._calls[0] + self._window - now + 0.1
                if sleep_time > 0:
                    logger.warning(f"Rate limit approaching ({len(self._calls)}/{self._max_calls}), sleeping {sleep_time:.1f}s")
                    time.sleep(sleep_time)
                    # Re-purge after sleep
                    now = time.time()
                    while self._calls and self._calls[0] < now - self._window:
                        self._calls.popleft()

            for _ in range(weight):
                self._calls.append(now)
            self._total_calls += weight

    @property
    def calls_in_window(self) -> int:
        with self._lock:
            now = time.time()
            while self._calls and self._calls[0] < now - self._window:
                self._calls.popleft()
            return len(self._calls)


class BinanceExchange:
    """Binance Futures API wrapper using python-binance Client"""
    
    def __init__(self):
        self.api_key = settings.BINANCE_API_KEY
        self.api_secret = settings.BINANCE_API_SECRET
        
        # Initialize client with sane timeout so network stalls don't freeze scans
        self.client = Client(self.api_key, self.api_secret, requests_params={'timeout': 20})
        self._last_time_sync = 0.0
        self._sync_server_time(force=True)
        
        # Rate limiter (Binance: 1200 weight/min for orders, 2400 for data)
        self._rate_limiter = RateLimiter(max_calls=1100, window_sec=60)
        
        # Cache for exchange info (refresh every 15 min, not 1 hour)
        self._exchange_info = None
        self._exchange_info_time = 0
        self._exchange_info_ttl = 900  # 15 min
        
        # Leverage bracket cache
        self._leverage_brackets: Dict[str, List] = {}
        self._leverage_brackets_time = 0
        
        # Min notional cache per symbol
        self._min_notional_cache: Dict[str, float] = {}
        
        # Default margin type (ISOLATED is safer for small accounts)
        self.default_margin_type = getattr(settings, 'DEFAULT_MARGIN_TYPE', 'ISOLATED')
        
        logger.info(f"Binance exchange initialized (margin={self.default_margin_type})")

    def _sync_server_time(self, force: bool = False):
        """Sync local timestamp offset with Binance server clock."""
        now = time.time()
        if not force and (now - self._last_time_sync) < 30:
            return
        try:
            server_time = self.client.get_server_time()
            local_time = int(time.time() * 1000)
            self.client.timestamp_offset = server_time['serverTime'] - local_time
            self._last_time_sync = now
            logger.info(f"Time offset with Binance server: {self.client.timestamp_offset}ms")
        except Exception as e:
            logger.warning(f"Could not sync server time: {e}")

    @staticmethod
    def _is_timestamp_error(error: BinanceAPIException) -> bool:
        """Return True when Binance rejects request due to timestamp drift."""
        try:
            if int(getattr(error, 'code', 0)) == -1021:
                return True
        except Exception:
            pass
        msg = str(error).lower()
        return ('timestamp' in msg and 'ahead' in msg) or ('timestamp for this request' in msg)

    def _call_with_time_sync(self, fn, *args, weight: int = 1, **kwargs):
        """Execute Binance API call with rate limiting and auto-retry on -1021."""
        self._rate_limiter.acquire(weight)
        # M2: Set recvWindow on all calls for latency tolerance
        if 'recvWindow' not in kwargs:
            kwargs['recvWindow'] = 10000
        try:
            result = fn(*args, **kwargs)
            return result
        except BinanceAPIException as e:
            if self._is_timestamp_error(e):
                logger.warning("Timestamp drift detected (-1021). Resyncing time and retrying once...")
                self._sync_server_time(force=True)
                self._rate_limiter.acquire(weight)
                return fn(*args, **kwargs)
            # M6: Force-refresh exchange info on order rejection errors
            code = int(getattr(e, 'code', 0))
            if code in (-1111, -1116, -2019, -4061):
                logger.warning(f"Order rejected (code={code}), refreshing exchange info")
                self._exchange_info = None
                self._exchange_info_time = 0
            raise

    @staticmethod
    def _is_post_only_rejection(error: BinanceAPIException) -> bool:
        """Return True when Binance rejects a post-only order."""
        # python-binance exposes code/message inconsistently across versions,
        # so check both structured code and normalized text.
        try:
            code = int(getattr(error, "code", 0))
        except Exception:
            code = 0

        if code in (-5022, -5028):
            return True

        msg = str(error).lower()
        keywords = (
            "post only",
            "post-only",
            "gtx",
            "could not be executed as maker",
            "would be immediately",
        )
        return any(k in msg for k in keywords)
    
    # =========================================================================
    # ACCOUNT METHODS
    # =========================================================================
    
    def get_account_balance(self) -> Dict[str, float]:
        """Get futures account balance"""
        try:
            account = self._call_with_time_sync(self.client.futures_account)
            balances = {}
            
            for asset in account.get('assets', []):
                if float(asset['walletBalance']) > 0:
                    balances[asset['asset']] = {
                        'wallet_balance': float(asset['walletBalance']),
                        'unrealized_pnl': float(asset['unrealizedProfit']),
                        'margin_balance': float(asset['marginBalance']),
                        'available_balance': float(asset['availableBalance']),
                    }
            
            return balances
        except BinanceAPIException as e:
            logger.error(f"Error getting account balance: {e}")
            raise
    
    def get_usdt_balance(self) -> float:
        """Get available USDT balance (free cash for new trades)"""
        balances = self.get_account_balance()
        usdt = balances.get('USDT', {})
        return usdt.get('available_balance', 0.0)
    
    def get_total_balance(self) -> float:
        """Get total wallet balance (includes margin in positions + unrealized PnL)"""
        balances = self.get_account_balance()
        usdt = balances.get('USDT', {})
        # margin_balance = wallet_balance + unrealized_pnl
        return usdt.get('margin_balance', usdt.get('wallet_balance', 0.0))
    
    def get_positions(self) -> List[Dict]:
        """Get all open positions"""
        try:
            account = self._call_with_time_sync(self.client.futures_account)
            positions = []
            
            for pos in account.get('positions', []):
                amt = float(pos['positionAmt'])
                if amt != 0:
                    positions.append({
                        'symbol': pos['symbol'],
                        'side': 'LONG' if amt > 0 else 'SHORT',
                        'size': abs(amt),
                        'entry_price': float(pos['entryPrice']),
                        'mark_price': float(pos['markPrice']) if 'markPrice' in pos else 0,
                        'unrealized_pnl': float(pos['unrealizedProfit']),
                        'leverage': int(pos['leverage']),
                        'margin_type': pos.get('marginType', 'CROSSED'),
                    })
            
            return positions
        except BinanceAPIException as e:
            logger.error(f"Error getting positions: {e}")
            raise
    
    def get_position(self, symbol: str) -> Optional[Dict]:
        """Get position for specific symbol"""
        positions = self.get_positions()
        for pos in positions:
            if pos['symbol'] == symbol:
                return pos
        return None
    
    # =========================================================================
    # MARKET DATA METHODS
    # =========================================================================
    
    def get_klines(self, symbol: str, interval: str, limit: int = 200) -> pd.DataFrame:
        """Get candlestick data as DataFrame"""
        try:
            klines = self._call_with_time_sync(
                self.client.futures_klines,
                symbol=symbol,
                interval=interval,
                limit=limit
            )
            
            df = pd.DataFrame(klines, columns=[
                'open_time', 'open', 'high', 'low', 'close', 'volume',
                'close_time', 'quote_volume', 'trades', 'taker_buy_base',
                'taker_buy_quote', 'ignore'
            ])
            
            # Convert to proper types
            df['open_time'] = pd.to_datetime(df['open_time'], unit='ms')
            df['close_time'] = pd.to_datetime(df['close_time'], unit='ms')
            
            for col in ['open', 'high', 'low', 'close', 'volume', 'quote_volume']:
                df[col] = df[col].astype(float)
            
            df.set_index('open_time', inplace=True)
            
            return df
        except BinanceAPIException as e:
            logger.error(f"Error getting klines for {symbol}: {e}")
            raise
    
    def get_current_price(self, symbol: str) -> float:
        """Get current mark price"""
        try:
            ticker = self._call_with_time_sync(self.client.futures_mark_price, symbol=symbol)
            return float(ticker['markPrice'])
        except BinanceAPIException as e:
            logger.error(f"Error getting price for {symbol}: {e}")
            raise
    
    def get_funding_rate(self, symbol: str) -> Dict[str, float]:
        """Get current and predicted funding rate"""
        try:
            funding = self._call_with_time_sync(self.client.futures_funding_rate, symbol=symbol, limit=1)
            mark_price = self._call_with_time_sync(self.client.futures_mark_price, symbol=symbol)
            
            return {
                'current_rate': float(funding[0]['fundingRate']) if funding else 0,
                'predicted_rate': float(mark_price.get('lastFundingRate', 0)),
                'next_funding_time': mark_price.get('nextFundingTime', 0),
            }
        except BinanceAPIException as e:
            logger.error(f"Error getting funding rate for {symbol}: {e}")
            return {'current_rate': 0, 'predicted_rate': 0, 'next_funding_time': 0}
    
    def get_open_interest(self, symbol: str) -> float:
        """Get open interest"""
        try:
            oi = self._call_with_time_sync(self.client.futures_open_interest, symbol=symbol)
            return float(oi['openInterest'])
        except BinanceAPIException as e:
            logger.error(f"Error getting open interest for {symbol}: {e}")
            return 0.0
    
    def get_ticker_24h(self, symbol: str) -> Dict:
        """Get 24h ticker stats"""
        try:
            ticker = self._call_with_time_sync(self.client.futures_ticker, symbol=symbol)
            return {
                'price_change_pct': float(ticker['priceChangePercent']),
                'volume': float(ticker['volume']),
                'quote_volume': float(ticker['quoteVolume']),
                'high': float(ticker['highPrice']),
                'low': float(ticker['lowPrice']),
                'last_price': float(ticker['lastPrice']),
            }
        except BinanceAPIException as e:
            logger.error(f"Error getting 24h ticker for {symbol}: {e}")
            raise
    
    # =========================================================================
    # TRADING METHODS
    # =========================================================================
    
    def set_leverage(self, symbol: str, leverage: int) -> bool:
        """Set leverage for a symbol"""
        try:
            self._call_with_time_sync(self.client.futures_change_leverage, symbol=symbol, leverage=leverage)
            logger.info(f"Set leverage for {symbol} to {leverage}x")
            return True
        except BinanceAPIException as e:
            if "No need to change leverage" in str(e):
                return True
            msg = str(e)
            if "-4028" in msg or "not valid" in msg.lower():
                for fallback in [5, 4, 3, 2, 1]:
                    if fallback == leverage:
                        continue
                    try:
                        self._call_with_time_sync(self.client.futures_change_leverage, symbol=symbol, leverage=fallback)
                        logger.warning(f"Leverage {leverage}x invalid for {symbol}; using {fallback}x")
                        return True
                    except BinanceAPIException:
                        continue
            logger.error(f"Error setting leverage for {symbol}: {e}")
            return False
    
    def set_margin_type(self, symbol: str, margin_type: str = "CROSSED") -> bool:
        """Set margin type (CROSSED or ISOLATED).
        Auto-detects Multi-Assets mode and skips further attempts."""
        # Skip if Multi-Assets mode was already detected (saves REST calls)
        if getattr(self, '_multi_asset_mode', False):
            return True
        try:
            self._call_with_time_sync(self.client.futures_change_margin_type, symbol=symbol, marginType=margin_type)
            logger.info(f"Set margin type for {symbol} to {margin_type}")
            return True
        except BinanceAPIException as e:
            if "No need to change margin type" in str(e):
                return True
            # -4168: Multi-Assets mode — margin type is account-level, skip all future calls
            if '-4168' in str(e) or 'Multi-Assets mode' in str(e):
                logger.info(f"Multi-Assets mode detected — skipping margin type changes")
                self._multi_asset_mode = True
                return True
            logger.error(f"Error setting margin type for {symbol}: {e}")
            return False
    
    def place_market_order(
        self,
        symbol: str,
        side: str,  # BUY or SELL
        quantity: float,
        reduce_only: bool = False
    ) -> Optional[Dict]:
        """Place a market order"""
        try:
            params = {
                'symbol': symbol,
                'side': side,
                'type': 'MARKET',
                'quantity': quantity,
            }
            
            if reduce_only:
                params['reduceOnly'] = True
            
            order = self._call_with_time_sync(self.client.futures_create_order, **params)
            logger.info(f"Market order placed: {side} {quantity} {symbol}")
            return order
        except BinanceAPIException as e:
            logger.error(f"Error placing market order: {e}")
            raise
    
    def place_limit_order(
        self,
        symbol: str,
        side: str,
        quantity: float,
        price: float,
        reduce_only: bool = False,
        time_in_force: str = "GTC",
        post_only: bool = False
    ) -> Optional[Dict]:
        """Place a limit order. If post_only=True, uses GTX to ensure maker fee."""
        try:
            # v3.1.0: GTX = post-only, guarantees maker fee (0.02% vs 0.04% taker)
            tif = "GTX" if post_only else time_in_force
            
            params = {
                'symbol': symbol,
                'side': side,
                'type': 'LIMIT',
                'quantity': quantity,
                'price': price,
                'timeInForce': tif,
            }
            
            if reduce_only:
                params['reduceOnly'] = True
            
            order = self._call_with_time_sync(self.client.futures_create_order, **params)
            fee_type = "MAKER(GTX)" if post_only else tif
            logger.info(f"Limit order placed [{fee_type}]: {side} {quantity} {symbol} @ {price}")
            return order
        except BinanceAPIException as e:
            # If post-only rejected (would take liquidity), fall back to GTC.
            if post_only and self._is_post_only_rejection(e):
                logger.warning(
                    f"Post-only rejected for {symbol} (code={getattr(e, 'code', 'n/a')}), "
                    "retrying with GTC"
                )
                return self.place_limit_order(symbol, side, quantity, price, reduce_only, 'GTC', False)
            logger.error(f"Error placing limit order: {e}")
            raise
    
    def place_stop_loss(
        self,
        symbol: str,
        side: str,  # SELL for long positions, BUY for short
        quantity: float,
        stop_price: float
    ) -> Optional[Dict]:
        """Place a stop-loss order using quantity-based reduceOnly (most reliable)"""
        try:
            order = self._call_with_time_sync(
                self.client.futures_create_order,
                symbol=symbol,
                side=side,
                type='STOP_MARKET',
                quantity=quantity,
                stopPrice=stop_price,
                reduceOnly=True,
                workingType='MARK_PRICE'
            )
            logger.info(f"Stop-loss placed: {side} {symbol} @ {stop_price} qty={quantity} (reduceOnly)")
            return order
        except BinanceAPIException as e:
            # Fallback to closePosition if quantity-based fails
            if 'reduceOnly' in str(e) or 'quantity' in str(e).lower() or 'notional' in str(e).lower():
                logger.warning(f"reduceOnly SL failed for {symbol}, trying closePosition")
                try:
                    order = self._call_with_time_sync(
                        self.client.futures_create_order,
                        symbol=symbol,
                        side=side,
                        type='STOP_MARKET',
                        stopPrice=stop_price,
                        closePosition=True,
                        workingType='MARK_PRICE',
                        priceProtect=True
                    )
                    logger.info(f"Stop-loss placed: {side} {symbol} @ {stop_price} (closePosition fallback)")
                    return order
                except Exception as e2:
                    logger.error(f"Both SL methods failed for {symbol}: {e2}")
                    raise
            logger.error(f"Error placing stop-loss: {e}")
            raise
    
    def place_take_profit(
        self,
        symbol: str,
        side: str,
        quantity: float,
        take_profit_price: float
    ) -> Optional[Dict]:
        """Place a take-profit order using quantity-based reduceOnly (most reliable)"""
        try:
            order = self._call_with_time_sync(
                self.client.futures_create_order,
                symbol=symbol,
                side=side,
                type='TAKE_PROFIT_MARKET',
                quantity=quantity,
                stopPrice=take_profit_price,
                reduceOnly=True,
                workingType='MARK_PRICE'
            )
            logger.info(f"Take-profit placed: {side} {symbol} @ {take_profit_price} qty={quantity} (reduceOnly)")
            return order
        except BinanceAPIException as e:
            # Fallback to closePosition if quantity-based fails
            if 'reduceOnly' in str(e) or 'quantity' in str(e).lower() or 'notional' in str(e).lower():
                logger.warning(f"reduceOnly TP failed for {symbol}, trying closePosition")
                try:
                    order = self._call_with_time_sync(
                        self.client.futures_create_order,
                        symbol=symbol,
                        side=side,
                        type='TAKE_PROFIT_MARKET',
                        stopPrice=take_profit_price,
                        closePosition=True,
                        workingType='MARK_PRICE',
                        priceProtect=True
                    )
                    logger.info(f"Take-profit placed: {side} {symbol} @ {take_profit_price} (closePosition fallback)")
                    return order
                except Exception as e2:
                    logger.error(f"Both TP methods failed for {symbol}: {e2}")
                    raise
            logger.error(f"Error placing take-profit: {e}")
            raise
    
    def cancel_order(self, symbol: str, order_id: int, is_algo: bool = False) -> bool:
        """Cancel a specific order (regular or algo)"""
        try:
            if is_algo:
                return self.cancel_algo_order(symbol, order_id)
            self._call_with_time_sync(self.client.futures_cancel_order, symbol=symbol, orderId=order_id)
            logger.info(f"Order {order_id} cancelled for {symbol}")
            return True
        except BinanceAPIException as e:
            # If regular cancel fails, try as algo order
            if 'Unknown order' in str(e) or '-2011' in str(e):
                logger.debug(f"Regular cancel failed for {order_id}, trying algo cancel")
                return self.cancel_algo_order(symbol, order_id)
            logger.error(f"Error cancelling order: {e}")
            return False
    
    def cancel_all_orders(self, symbol: str) -> bool:
        """Cancel all open orders for a symbol (regular + algo)"""
        success = True
        try:
            self._call_with_time_sync(self.client.futures_cancel_all_open_orders, symbol=symbol)
            logger.info(f"All regular orders cancelled for {symbol}")
        except BinanceAPIException as e:
            logger.error(f"Error cancelling regular orders: {e}")
            success = False
        
        # Also cancel algo/conditional orders
        try:
            algo_orders = self.get_algo_orders(symbol=symbol)
            for o in algo_orders:
                algo_id = o.get('algoId')
                if algo_id:
                    self.cancel_algo_order(symbol, algo_id)
        except Exception as e:
            logger.error(f"Error cancelling algo orders for {symbol}: {e}")
            success = False
        
        return success
    
    def get_open_orders(self, symbol: Optional[str] = None, include_algo: bool = True) -> List[Dict]:
        """Get all open orders including conditional/algo orders (SL/TP)"""
        all_orders = []
        
        try:
            if symbol:
                orders = self.client.futures_get_open_orders(symbol=symbol)
            else:
                orders = self.client.futures_get_open_orders()
            all_orders.extend(orders)
        except BinanceAPIException as e:
            logger.error(f"Error getting regular orders: {e}")
        
        if include_algo:
            try:
                algo_orders = self.get_algo_orders(symbol=symbol)
                all_orders.extend(algo_orders)
            except Exception as e:
                logger.error(f"Error getting algo orders: {e}")
        
        return all_orders
    
    def get_algo_orders(self, symbol: Optional[str] = None) -> List[Dict]:
        """Get conditional/algo orders from Binance algo orders system"""
        import hmac
        import hashlib
        import requests
        
        try:
            base_url = "https://fapi.binance.com"
            self._sync_server_time(force=False)
            # Use client's timestamp offset for correct server time
            timestamp = int(time.time() * 1000) + getattr(self.client, 'timestamp_offset', 0)
            
            if symbol:
                query_string = f"symbol={symbol}&timestamp={timestamp}&recvWindow=10000"
            else:
                query_string = f"timestamp={timestamp}&recvWindow=10000"
            
            signature = hmac.new(self.api_secret.encode(), query_string.encode(), hashlib.sha256).hexdigest()
            headers = {'X-MBX-APIKEY': self.api_key}
            url = f"{base_url}/fapi/v1/openAlgoOrders?{query_string}&signature={signature}"
            
            response = requests.get(url, headers=headers, timeout=10)
            data = response.json()
            
            # Handle both list and dict (error) responses
            if isinstance(data, dict) and 'orders' in data:
                algo_orders = data['orders']
            elif isinstance(data, list):
                algo_orders = data
            else:
                if isinstance(data, dict) and 'code' in data:
                    logger.debug(f"Algo orders response: {data}")
                return []
            
            normalized = []
            for o in algo_orders:
                normalized.append({
                    'orderId': o.get('algoId'),
                    'algoId': o.get('algoId'),
                    'symbol': o.get('symbol'),
                    'type': o.get('orderType'),
                    'side': o.get('side'),
                    'stopPrice': o.get('triggerPrice'),
                    'origQty': o.get('quantity'),
                    'status': o.get('algoStatus'),
                    'isAlgoOrder': True,
                })
            return normalized
        except Exception as e:
            logger.error(f"Error fetching algo orders: {e}")
            return []
    
    def cancel_algo_order(self, symbol: str, algo_id: int) -> bool:
        """Cancel a specific algo/conditional order"""
        import hmac
        import hashlib
        import requests
        
        try:
            base_url = "https://fapi.binance.com"
            self._sync_server_time(force=False)
            timestamp = int(time.time() * 1000) + getattr(self.client, 'timestamp_offset', 0)
            query_string = f"symbol={symbol}&algoId={algo_id}&timestamp={timestamp}&recvWindow=10000"
            signature = hmac.new(self.api_secret.encode(), query_string.encode(), hashlib.sha256).hexdigest()
            headers = {'X-MBX-APIKEY': self.api_key}
            url = f"{base_url}/fapi/v1/algoOrder?{query_string}&signature={signature}"
            
            response = requests.delete(url, headers=headers, timeout=10)
            if response.status_code == 200:
                logger.info(f"Algo order {algo_id} cancelled for {symbol}")
                return True
            else:
                logger.warning(f"Algo cancel response {response.status_code}: {response.text}")
                return False
        except Exception as e:
            logger.error(f"Error canceling algo order: {e}")
            return False
    
    # =========================================================================
    # UTILITY METHODS
    # =========================================================================
    
    def get_exchange_info(self, symbol: str = None) -> Dict:
        """Get exchange info (cached for 15 min)"""
        current_time = time.time()
        
        if self._exchange_info is None or (current_time - self._exchange_info_time) > self._exchange_info_ttl:
            self._exchange_info = self.client.futures_exchange_info()
            self._exchange_info_time = current_time
            # Rebuild min notional cache
            self._rebuild_min_notional_cache()
        
        if symbol:
            for s in self._exchange_info.get('symbols', []):
                if s['symbol'] == symbol:
                    return s
            return {}
        
        return self._exchange_info
    
    def _rebuild_min_notional_cache(self):
        """Cache MIN_NOTIONAL per symbol from exchange info."""
        if not self._exchange_info:
            return
        for s in self._exchange_info.get('symbols', []):
            sym = s['symbol']
            for f in s.get('filters', []):
                if f['filterType'] == 'MIN_NOTIONAL':
                    self._min_notional_cache[sym] = float(f.get('notional', 5.0))
                    break
    
    def get_min_notional(self, symbol: str) -> float:
        """Get minimum notional value for a symbol (dynamic, from exchange)."""
        if symbol in self._min_notional_cache:
            return self._min_notional_cache[symbol]
        # Fallback: fetch info and check
        info = self.get_exchange_info(symbol)
        for f in info.get('filters', []):
            if f['filterType'] == 'MIN_NOTIONAL':
                val = float(f.get('notional', 5.0))
                self._min_notional_cache[symbol] = val
                return val
        return 5.0  # Safe default
    
    def get_leverage_brackets(self, symbol: str) -> List[Dict]:
        """Get leverage brackets for a symbol (max leverage per notional tier)."""
        now = time.time()
        if not self._leverage_brackets or (now - self._leverage_brackets_time) > 3600:
            try:
                brackets = self._call_with_time_sync(
                    self.client.futures_leverage_bracket
                )
                for item in brackets:
                    sym = item.get('symbol', '')
                    self._leverage_brackets[sym] = item.get('brackets', [])
                self._leverage_brackets_time = now
            except Exception as e:
                logger.error(f"Failed to fetch leverage brackets: {e}")
                return []
        
        return self._leverage_brackets.get(symbol, [])
    
    def get_max_leverage(self, symbol: str, notional_value: float = 0) -> int:
        """Get maximum allowed leverage for symbol at given notional value."""
        brackets = self.get_leverage_brackets(symbol)
        if not brackets:
            return 20  # Conservative default
        
        for bracket in brackets:
            cap = bracket.get('notionalCap', bracket.get('qtyFloor', float('inf')))
            if notional_value <= cap:
                return int(bracket.get('initialLeverage', 20))
        
        # If notional exceeds all brackets, use the last (lowest) bracket
        return int(brackets[-1].get('initialLeverage', 1)) if brackets else 1
    
    def setup_symbol_for_trading(self, symbol: str, leverage: int) -> dict:
        """Configure symbol with ISOLATED margin and proper leverage. Returns actual settings."""
        result = {'symbol': symbol, 'leverage': leverage, 'margin_type': self.default_margin_type}
        
        # Set margin type (ISOLATED for safety)
        self.set_margin_type(symbol, self.default_margin_type)
        result['margin_type'] = self.default_margin_type
        
        # Validate leverage against brackets
        max_lev = self.get_max_leverage(symbol)
        actual_lev = min(leverage, max_lev)
        if actual_lev != leverage:
            logger.warning(f"{symbol}: Requested {leverage}x but max is {max_lev}x, using {actual_lev}x")
        
        self.set_leverage(symbol, actual_lev)
        result['leverage'] = actual_lev
        
        return result
    
    def get_symbol_precision(self, symbol: str) -> Dict[str, int]:
        """Get price and quantity precision for a symbol"""
        info = self.get_exchange_info(symbol)
        
        price_precision = 2
        qty_precision = 3
        
        for f in info.get('filters', []):
            if f['filterType'] == 'PRICE_FILTER':
                tick_size = f['tickSize'].rstrip('0')
                if '.' in tick_size:
                    price_precision = len(tick_size.split('.')[-1])
                else:
                    price_precision = 0
            elif f['filterType'] == 'LOT_SIZE':
                step_size = f['stepSize'].rstrip('0')
                if '.' in step_size:
                    qty_precision = len(step_size.split('.')[-1])
                else:
                    qty_precision = 0  # Whole numbers only (DOGE, SHIB)
        
        return {
            'price_precision': price_precision,
            'qty_precision': qty_precision,
        }
    
    def round_price(self, symbol: str, price: float) -> float:
        """Round price to valid precision"""
        precision = self.get_symbol_precision(symbol)
        return round(price, precision['price_precision'])
    
    def round_quantity(self, symbol: str, quantity: float) -> float:
        """Round quantity to valid precision"""
        precision = self.get_symbol_precision(symbol)
        return round(quantity, precision['qty_precision'])
    
    def get_current_price_ws(self, symbol: str) -> float:
        """Get current mark price from WebSocket data store (instant, no API call).
        Falls back to REST if WebSocket data not available."""
        try:
            from core.websocket_handler import get_ws_data_store
            store = get_ws_data_store()
            price = store.get_price(symbol)
            if price and price > 0:
                return price
        except Exception:
            pass
        # Fallback to REST
        return self.get_current_price(symbol)

    def get_funding_rate_ws(self, symbol: str) -> Dict[str, float]:
        """Get funding rate from WebSocket data store (instant).
        Falls back to REST if not available."""
        try:
            from core.websocket_handler import get_ws_data_store
            store = get_ws_data_store()
            rate = store.get_funding_rate(symbol)
            if rate is not None:
                countdown = store.funding_countdowns.get(symbol, 0)
                return {
                    'current_rate': rate,
                    'predicted_rate': rate,
                    'next_funding_time': countdown,
                }
        except Exception:
            pass
        return self.get_funding_rate(symbol)

    def get_ticker_24h_ws(self, symbol: str) -> Dict:
        """Get 24h ticker from WebSocket data store (instant).
        Falls back to REST if not available."""
        try:
            from core.websocket_handler import get_ws_data_store
            store = get_ws_data_store()
            ticker = store.get_ticker(symbol)
            if ticker and ticker.get('last_price', 0) > 0:
                return ticker
        except Exception:
            pass
        return self.get_ticker_24h(symbol)

    def get_positions_ws(self) -> List[Dict]:
        """Get positions from WebSocket data store if available.
        Falls back to REST. WS positions update instantly on trade."""
        try:
            from core.websocket_handler import get_ws_data_store
            store = get_ws_data_store()
            ws_positions = store.get_all_positions()
            if ws_positions:
                return list(ws_positions.values())
        except Exception:
            pass
        return self.get_positions()

    def test_connection(self) -> bool:
        """Test API connection"""
        try:
            self.client.futures_ping()
            logger.info("Binance connection test successful")
            return True
        except Exception as e:
            logger.error(f"Binance connection test failed: {e}")
            return False
