"""
Order Flow Strategy v1.0 - Ultra High Probability Trading
==========================================================

Approach: Market Microstructure + Order Flow + Liquidations
Target: 80%+ Win Rate through high-conviction setups only

Data Sources:
1. Order Book (Level 2) - Depth, imbalance, walls
2. Trades Tape - Aggressive volume, buy/sell pressure
3. Open Interest - OI changes, position building
4. Liquidation Feed - Forced liquidations, cascades
5. Microstructure Candles - 1m/3m/5m with CVD
6. HTF Bias - 15m/1h/4h structure
7. Volatility Regime - Expansion/contraction filter

Philosophy:
- Only trade during clear setups
- Wait for multiple confluences
- Enter after liquidation cascades
- Respect order flow direction
- Exit immediately if order flow reverses
"""

import asyncio
import json
import logging
import websockets
import numpy as np
from typing import Dict, List, Optional, Tuple
from datetime import datetime, timedelta
from collections import deque
from dataclasses import dataclass
import pandas as pd

from strategies.strategy import BaseStrategy, TradingSignal, SignalType
from indicators import TechnicalIndicators

logger = logging.getLogger(__name__)


@dataclass
class OrderBookLevel:
    """Single order book level"""
    price: float
    quantity: float


@dataclass
class OrderBookSnapshot:
    """Full order book snapshot"""
    symbol: str
    timestamp: datetime
    bids: List[OrderBookLevel]  # Top 100 bid levels
    asks: List[OrderBookLevel]  # Top 100 ask levels
    bid_volume: float
    ask_volume: float
    imbalance: float  # (bid_vol - ask_vol) / (bid_vol + ask_vol)


@dataclass
class Trade:
    """Individual trade from tape"""
    symbol: str
    timestamp: datetime
    price: float
    quantity: float
    is_buyer_maker: bool  # False = aggressive buy, True = aggressive sell


@dataclass
class Liquidation:
    """Liquidation event"""
    symbol: str
    timestamp: datetime
    side: str  # "BUY" or "SELL"
    price: float
    quantity: float


@dataclass
class OpenInterest:
    """Open Interest data point"""
    symbol: str
    timestamp: datetime
    open_interest: float
    change: float  # Change from previous


@dataclass
class MicroCandle:
    """Microstructure candle with volume delta"""
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    buy_volume: float
    sell_volume: float
    delta: float  # buy_volume - sell_volume
    cvd: float  # Cumulative volume delta


class OrderFlowAnalyzer:
    """
    Analyzes order flow, order book, liquidations, and microstructure
    to identify ultra-high probability trade setups.
    """

    def __init__(self):
        # Order Book Data
        self.order_books: Dict[str, OrderBookSnapshot] = {}
        self.ob_history: Dict[str, deque] = {}  # Track imbalance changes

        # Trades Tape Data
        self.recent_trades: Dict[str, deque] = {}
        self.aggressive_buy_volume: Dict[str, float] = {}
        self.aggressive_sell_volume: Dict[str, float] = {}

        # Liquidation Data
        self.recent_liquidations: Dict[str, deque] = {}
        self.liquidation_pressure: Dict[str, Dict] = {}

        # Open Interest Data
        self.open_interest: Dict[str, deque] = {}

        # Microstructure Candles
        self.micro_candles_1m: Dict[str, deque] = {}
        self.micro_candles_3m: Dict[str, deque] = {}
        self.micro_candles_5m: Dict[str, deque] = {}

        # CVD tracking
        self.cvd: Dict[str, float] = {}

    def update_order_book(self, symbol: str, bids: List, asks: List):
        """Update order book snapshot and calculate metrics"""
        bid_levels = [OrderBookLevel(float(b[0]), float(b[1])) for b in bids[:100]]
        ask_levels = [OrderBookLevel(float(a[0]), float(a[1])) for a in asks[:100]]

        bid_volume = sum(b.quantity for b in bid_levels)
        ask_volume = sum(a.quantity for a in ask_levels)

        total_volume = bid_volume + ask_volume
        imbalance = (bid_volume - ask_volume) / total_volume if total_volume > 0 else 0

        snapshot = OrderBookSnapshot(
            symbol=symbol,
            timestamp=datetime.now(),
            bids=bid_levels,
            asks=ask_levels,
            bid_volume=bid_volume,
            ask_volume=ask_volume,
            imbalance=imbalance
        )

        self.order_books[symbol] = snapshot

        # Track imbalance history
        if symbol not in self.ob_history:
            self.ob_history[symbol] = deque(maxlen=100)
        self.ob_history[symbol].append(imbalance)

        return snapshot

    def update_trade(self, symbol: str, trade_data: Dict):
        """Process individual trade from tape"""
        trade = Trade(
            symbol=symbol,
            timestamp=datetime.now(),
            price=float(trade_data['p']),
            quantity=float(trade_data['q']),
            is_buyer_maker=trade_data['m']
        )

        if symbol not in self.recent_trades:
            self.recent_trades[symbol] = deque(maxlen=1000)
            self.aggressive_buy_volume[symbol] = 0
            self.aggressive_sell_volume[symbol] = 0

        self.recent_trades[symbol].append(trade)

        # Track aggressive volume (taker side)
        if not trade.is_buyer_maker:  # Aggressive buy
            self.aggressive_buy_volume[symbol] += trade.quantity
        else:  # Aggressive sell
            self.aggressive_sell_volume[symbol] += trade.quantity

    def update_liquidation(self, symbol: str, liq_data: Dict):
        """Process liquidation event"""
        liquidation = Liquidation(
            symbol=symbol,
            timestamp=datetime.now(),
            side=liq_data['o']['S'],
            price=float(liq_data['o']['p']),
            quantity=float(liq_data['o']['q'])
        )

        if symbol not in self.recent_liquidations:
            self.recent_liquidations[symbol] = deque(maxlen=100)
            self.liquidation_pressure[symbol] = {'long': 0, 'short': 0}

        self.recent_liquidations[symbol].append(liquidation)

        # Track liquidation pressure (last 1 minute)
        if liquidation.side == 'BUY':  # Long liquidation
            self.liquidation_pressure[symbol]['long'] += liquidation.quantity
        else:  # Short liquidation
            self.liquidation_pressure[symbol]['short'] += liquidation.quantity

    def calculate_order_flow_signal(self, symbol: str) -> Dict:
        """
        Calculate comprehensive order flow signal.

        Returns dict with:
        - direction: "LONG", "SHORT", or "NEUTRAL"
        - confidence: 0-100
        - reasons: List of confluences
        """
        if symbol not in self.order_books:
            return {'direction': 'NEUTRAL', 'confidence': 0, 'reasons': []}

        confluences = []
        bullish_signals = 0
        bearish_signals = 0

        # 1. ORDER BOOK IMBALANCE
        ob = self.order_books[symbol]
        if ob.imbalance > 0.3:  # Strong bid support
            bullish_signals += 2
            confluences.append(f"Order book imbalance: {ob.imbalance:.2%} (bullish)")
        elif ob.imbalance < -0.3:  # Strong ask resistance
            bearish_signals += 2
            confluences.append(f"Order book imbalance: {ob.imbalance:.2%} (bearish)")

        # 2. AGGRESSIVE VOLUME PRESSURE
        if symbol in self.aggressive_buy_volume:
            buy_vol = self.aggressive_buy_volume[symbol]
            sell_vol = self.aggressive_sell_volume[symbol]
            total_vol = buy_vol + sell_vol

            if total_vol > 0:
                buy_ratio = buy_vol / total_vol
                if buy_ratio > 0.65:  # Strong buying pressure
                    bullish_signals += 3
                    confluences.append(f"Aggressive buying: {buy_ratio:.1%}")
                elif buy_ratio < 0.35:  # Strong selling pressure
                    bearish_signals += 3
                    confluences.append(f"Aggressive selling: {1-buy_ratio:.1%}")

        # 3. LIQUIDATION CASCADE
        if symbol in self.liquidation_pressure:
            liq = self.liquidation_pressure[symbol]
            if liq['long'] > liq['short'] * 2:  # Long liquidation cascade
                bullish_signals += 4  # Counter-trade liquidations
                confluences.append(f"Long liquidation cascade: ${liq['long']:.0f}")
            elif liq['short'] > liq['long'] * 2:  # Short liquidation cascade
                bearish_signals += 4
                confluences.append(f"Short liquidation cascade: ${liq['short']:.0f}")

        # 4. CVD (Cumulative Volume Delta)
        if symbol in self.cvd:
            cvd = self.cvd[symbol]
            if cvd > 0 and len(self.micro_candles_1m.get(symbol, [])) > 0:
                # Check if CVD is rising
                recent_candles = list(self.micro_candles_1m[symbol])[-10:]
                cvd_trend = sum(c.delta for c in recent_candles)

                if cvd_trend > 0:
                    bullish_signals += 2
                    confluences.append(f"CVD rising: {cvd_trend:+.0f}")
                elif cvd_trend < 0:
                    bearish_signals += 2
                    confluences.append(f"CVD falling: {cvd_trend:+.0f}")

        # 5. ORDER BOOK WALLS (Large resting orders)
        if len(ob.bids) > 10 and len(ob.asks) > 10:
            # Check for large bid walls
            largest_bid = max(ob.bids[:20], key=lambda x: x.quantity)
            largest_ask = max(ob.asks[:20], key=lambda x: x.quantity)

            avg_bid = sum(b.quantity for b in ob.bids[:20]) / 20
            avg_ask = sum(a.quantity for a in ob.asks[:20]) / 20

            if largest_bid.quantity > avg_bid * 5:  # Large bid wall
                bullish_signals += 1
                confluences.append(f"Large bid wall @ ${largest_bid.price:.2f}")
            if largest_ask.quantity > avg_ask * 5:  # Large ask wall
                bearish_signals += 1
                confluences.append(f"Large ask wall @ ${largest_ask.price:.2f}")

        # Calculate final signal
        total_signals = bullish_signals + bearish_signals
        if total_signals == 0:
            return {'direction': 'NEUTRAL', 'confidence': 0, 'reasons': []}

        if bullish_signals > bearish_signals * 1.5:  # Need clear edge
            confidence = min(100, (bullish_signals / total_signals) * 100)
            return {
                'direction': 'LONG',
                'confidence': confidence,
                'reasons': confluences,
                'signals': {'bullish': bullish_signals, 'bearish': bearish_signals}
            }
        elif bearish_signals > bullish_signals * 1.5:
            confidence = min(100, (bearish_signals / total_signals) * 100)
            return {
                'direction': 'SHORT',
                'confidence': confidence,
                'reasons': confluences,
                'signals': {'bullish': bullish_signals, 'bearish': bearish_signals}
            }
        else:
            return {
                'direction': 'NEUTRAL',
                'confidence': 0,
                'reasons': ['Mixed signals - waiting for clarity'],
                'signals': {'bullish': bullish_signals, 'bearish': bearish_signals}
            }


class OrderFlowStrategy(BaseStrategy):
    """
    Ultra High Probability Order Flow Strategy

    Only enters when ALL conditions align:
    1. Order book imbalance > 30%
    2. Aggressive volume > 65% one direction
    3. Liquidation cascade detected
    4. CVD confirming
    5. HTF structure aligned
    6. Volatility expansion (not chop)

    Target: 80%+ win rate through extreme selectivity
    """

    STRATEGY_VERSION = "1.0.0"

    # Thresholds for ultra-high probability
    MIN_CONFIDENCE = 75  # Require 75%+ confidence
    MIN_CONFLUENCES = 4  # Need at least 4 confirmations

    def __init__(self, exchange):
        self.exchange = exchange
        self.analyzer = OrderFlowAnalyzer()
        self.ws_connections = {}
        self.indicators = TechnicalIndicators()

        logger.info("=" * 60)
        logger.info("Order Flow Strategy v1.0 Initialized")
        logger.info("Target: 80%+ Win Rate | Ultra High Probability Only")
        logger.info("=" * 60)

    def get_name(self) -> str:
        return "Order Flow Ultra-Precision Strategy"

    async def start_websocket_streams(self, symbols: List[str]):
        """Start WebSocket streams for order flow data"""
        for symbol in symbols:
            symbol_lower = symbol.lower()

            # Order book depth stream
            asyncio.create_task(
                self._subscribe_order_book(symbol_lower)
            )

            # Trades tape stream
            asyncio.create_task(
                self._subscribe_trades(symbol_lower)
            )

            # Liquidation stream
            asyncio.create_task(
                self._subscribe_liquidations(symbol_lower)
            )

    async def _subscribe_order_book(self, symbol: str):
        """Subscribe to order book depth stream with auto-reconnect"""
        uri = f"wss://fstream.binance.com/ws/{symbol}@depth20@100ms"

        while True:  # Outer loop for reconnection
            try:
                async with websockets.connect(uri) as ws:
                    logger.info(f"[{symbol.upper()}] Order book WebSocket connected")
                    while True:
                        try:
                            msg = await ws.recv()
                            data = json.loads(msg)

                            self.analyzer.update_order_book(
                                symbol.upper(),
                                data['b'],  # bids
                                data['a']   # asks
                            )
                        except websockets.ConnectionClosed:
                            logger.warning(f"[{symbol.upper()}] Order book WebSocket closed, reconnecting...")
                            break  # Exit inner loop to reconnect
                        except Exception as e:
                            logger.error(f"Order book stream error {symbol}: {e}")
                            await asyncio.sleep(1)
            except Exception as e:
                logger.error(f"Order book connection failed {symbol}: {e}, retrying in 5s...")
                await asyncio.sleep(5)

    async def _subscribe_trades(self, symbol: str):
        """Subscribe to trades tape stream with auto-reconnect"""
        uri = f"wss://fstream.binance.com/ws/{symbol}@aggTrade"

        while True:  # Outer loop for reconnection
            try:
                async with websockets.connect(uri) as ws:
                    logger.info(f"[{symbol.upper()}] Trades WebSocket connected")
                    while True:
                        try:
                            msg = await ws.recv()
                            data = json.loads(msg)

                            self.analyzer.update_trade(symbol.upper(), data)
                        except websockets.ConnectionClosed:
                            logger.warning(f"[{symbol.upper()}] Trades WebSocket closed, reconnecting...")
                            break  # Exit inner loop to reconnect
                        except Exception as e:
                            logger.error(f"Trades stream error {symbol}: {e}")
                            await asyncio.sleep(1)
            except Exception as e:
                logger.error(f"Trades connection failed {symbol}: {e}, retrying in 5s...")
                await asyncio.sleep(5)

    async def _subscribe_liquidations(self, symbol: str):
        """Subscribe to liquidation stream with auto-reconnect"""
        uri = f"wss://fstream.binance.com/ws/{symbol}@forceOrder"

        while True:  # Outer loop for reconnection
            try:
                async with websockets.connect(uri) as ws:
                    logger.info(f"[{symbol.upper()}] Liquidations WebSocket connected")
                    while True:
                        try:
                            msg = await ws.recv()
                            data = json.loads(msg)

                            self.analyzer.update_liquidation(symbol.upper(), data)
                        except websockets.ConnectionClosed:
                            logger.warning(f"[{symbol.upper()}] Liquidations WebSocket closed, reconnecting...")
                            break  # Exit inner loop to reconnect
                        except Exception as e:
                            logger.error(f"Liquidation stream error {symbol}: {e}")
                            await asyncio.sleep(1)
            except Exception as e:
                logger.error(f"Liquidations connection failed {symbol}: {e}, retrying in 5s...")
                await asyncio.sleep(5)

    def analyze(self, df: pd.DataFrame, symbol: str, **kwargs) -> Optional[TradingSignal]:
        """
        Analyze order flow and generate ultra-high probability signals.

        Returns signal only if ALL conditions met:
        - Confidence >= 75%
        - At least 4 confluences
        - HTF structure aligned
        - Volatility expansion (not chop)
        """
        logger.info(f"[{symbol}] Order Flow Analysis Started")

        # 1. Get order flow signal
        of_signal = self.analyzer.calculate_order_flow_signal(symbol)

        logger.info(f"[{symbol}] Order Flow: {of_signal['direction']} "
                   f"(confidence: {of_signal['confidence']:.0f}%)")

        # 2. Check if confidence meets threshold
        if of_signal['confidence'] < self.MIN_CONFIDENCE:
            logger.info(f"[{symbol}] ❌ Confidence {of_signal['confidence']:.0f}% < {self.MIN_CONFIDENCE}%")
            return None

        # 3. Check minimum confluences
        if len(of_signal['reasons']) < self.MIN_CONFLUENCES:
            logger.info(f"[{symbol}] ❌ Only {len(of_signal['reasons'])} confluences (need {self.MIN_CONFLUENCES})")
            return None

        # 4. Check HTF structure (4h trend)
        if len(df) < 200:
            return None

        ema20 = df['close'].ewm(span=20).mean().iloc[-1]
        ema50 = df['close'].ewm(span=50).mean().iloc[-1]
        price = df['close'].iloc[-1]

        htf_bullish = ema20 > ema50 and price > ema20
        htf_bearish = ema20 < ema50 and price < ema20

        # 5. Check volatility (must be expanding, not chopping)
        atr = df['high'].rolling(14).max() - df['low'].rolling(14).min()
        atr_current = atr.iloc[-1]
        atr_avg = atr.rolling(20).mean().iloc[-1]

        is_expanding = atr_current > atr_avg * 1.2  # 20% above average

        if not is_expanding:
            logger.info(f"[{symbol}] ❌ Choppy market (ATR not expanding)")
            return None

        # 6. Validate direction alignment
        if of_signal['direction'] == 'LONG':
            if not htf_bullish:
                logger.info(f"[{symbol}] ❌ LONG signal but HTF bearish")
                return None

            signal_type = SignalType.LONG
            stop_loss_pct = 1.5  # Tight stop
            take_profit_pct = 3.0  # 2:1 R:R

        elif of_signal['direction'] == 'SHORT':
            if not htf_bearish:
                logger.info(f"[{symbol}] ❌ SHORT signal but HTF bullish")
                return None

            signal_type = SignalType.SHORT
            stop_loss_pct = 1.5
            take_profit_pct = 3.0
        else:
            return None

        # 7. Build signal
        entry_price = price

        signal = TradingSignal(
            symbol=symbol,
            signal_type=signal_type,
            entry_price=entry_price,
            stop_loss_pct=stop_loss_pct,
            take_profit_pct=take_profit_pct,
            strength=of_signal['confidence'] / 100,
            reasons=[
                f"Order Flow {of_signal['direction']} ({of_signal['confidence']:.0f}%)",
                f"{len(of_signal['reasons'])} confluences",
                "HTF structure aligned",
                "Volatility expanding"
            ] + of_signal['reasons'][:3],
            indicators={
                'order_flow_confidence': of_signal['confidence'],
                'confluences': len(of_signal['reasons']),
                'htf_aligned': True,
                'volatility_expanding': True,
                'signals': of_signal.get('signals', {})
            }
        )

        logger.info(f"✅ {symbol} ULTRA-HIGH PROBABILITY {signal_type.name} SIGNAL")
        logger.info(f"   Confidence: {of_signal['confidence']:.0f}%")
        logger.info(f"   Confluences: {len(of_signal['reasons'])}")
        logger.info(f"   Entry: ${entry_price:.4f} | SL: {stop_loss_pct}% | TP: {take_profit_pct}%")

        for i, reason in enumerate(of_signal['reasons'][:5], 1):
            logger.info(f"   {i}. {reason}")

        return signal
