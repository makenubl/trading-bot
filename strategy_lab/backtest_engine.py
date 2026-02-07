"""Strategy Lab - Backtest Engine"""
import os, sys
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from strategy_lab.models import StrategyConfig, BacktestResult

class BacktestEngine:
    def __init__(self):
        self.client = None

    def _init_client(self):
        if self.client is None:
            try:
                from binance.client import Client
                from dotenv import load_dotenv
                load_dotenv()
                self.client = Client(os.getenv('BINANCE_API_KEY'), os.getenv('BINANCE_API_SECRET'))
            except Exception as e:
                print(f"Client init error: {e}")

    def fetch_historical_data(self, symbol: str, start_date: str, end_date: str, interval: str = '15m') -> List[Dict]:
        self._init_client()
        if not self.client: return []
        try:
            klines = self.client.futures_klines(symbol=symbol, interval=interval,
                startTime=int(datetime.strptime(start_date, '%Y-%m-%d').timestamp() * 1000),
                endTime=int(datetime.strptime(end_date, '%Y-%m-%d').timestamp() * 1000), limit=1500)
            return [{'timestamp': k[0], 'open': float(k[1]), 'high': float(k[2]),
                     'low': float(k[3]), 'close': float(k[4]), 'volume': float(k[5])} for k in klines]
        except Exception as e:
            print(f"Fetch error {symbol}: {e}")
            return []

    def _ema(self, data, period):
        r = np.zeros(len(data)); m = 2/(period+1); r[0] = data[0]
        for i in range(1, len(data)): r[i] = data[i]*m + r[i-1]*(1-m)
        return r

    def _sma(self, data, period):
        r = np.zeros(len(data))
        for i in range(len(data)): r[i] = np.mean(data[max(0,i-period+1):i+1])
        return r

    def _rsi(self, data, period):
        r = np.zeros(len(data)); d = np.diff(data)
        g = np.where(d > 0, d, 0); l = np.where(d < 0, -d, 0)
        ag = np.zeros(len(data)); al = np.zeros(len(data))
        if period < len(data): ag[period] = np.mean(g[:period]); al[period] = np.mean(l[:period])
        for i in range(period+1, len(data)):
            ag[i] = (ag[i-1]*(period-1) + g[i-1])/period
            al[i] = (al[i-1]*(period-1) + l[i-1])/period
        for i in range(period, len(data)):
            r[i] = 100 if al[i] == 0 else 100 - (100/(1 + ag[i]/al[i]))
        return r

    def calculate_indicators(self, data: List[Dict], cfg: StrategyConfig) -> List[Dict]:
        if len(data) < 50: return data
        c = np.array([d['close'] for d in data])
        h = np.array([d['high'] for d in data])
        l = np.array([d['low'] for d in data])
        v = np.array([d['volume'] for d in data])
        ef, em, es = self._ema(c, cfg.ema_fast), self._ema(c, cfg.ema_mid), self._ema(c, cfg.ema_slow)
        rsi = self._rsi(c, cfg.rsi_period)
        mf, ms = self._ema(c, cfg.macd_fast), self._ema(c, cfg.macd_slow)
        ml, msig = mf - ms, self._ema(mf - ms, cfg.macd_signal)
        mh = ml - msig
        bm = self._sma(c, cfg.bb_period)
        bs = np.array([np.std(c[max(0,i-cfg.bb_period+1):i+1]) if i > 0 else 0 for i in range(len(c))])
        bu, bl = bm + bs*cfg.bb_std, bm - bs*cfg.bb_std
        sk = np.zeros(len(c))
        for i in range(cfg.stoch_k-1, len(c)):
            hh, ll = np.max(h[i-cfg.stoch_k+1:i+1]), np.min(l[i-cfg.stoch_k+1:i+1])
            sk[i] = ((c[i]-ll)/(hh-ll))*100 if hh-ll > 0 else 50
        sd = self._sma(sk, cfg.stoch_d)
        vs = self._sma(v, 20)
        for i in range(len(data)):
            data[i].update({'ema_fast': ef[i], 'ema_mid': em[i], 'ema_slow': es[i], 'rsi': rsi[i],
                'macd_line': ml[i], 'macd_signal': msig[i], 'macd_hist': mh[i],
                'bb_upper': bu[i], 'bb_middle': bm[i], 'bb_lower': bl[i],
                'stoch_k': sk[i], 'stoch_d': sd[i], 'vol_sma': vs[i]})
        return data

    def generate_signal(self, candle: Dict, cfg: StrategyConfig, is_volatile: bool = False) -> Tuple[Optional[str], float]:
        if 'rsi' not in candle or candle['rsi'] is None: return None, 0
        c, rsi = candle['close'], candle['rsi']
        can_s = rsi >= cfg.rsi_safety_low
        can_l = rsi <= cfg.rsi_safety_high
        ls, ss = 0.0, 0.0
        if candle['ema_fast'] > candle['ema_mid'] > candle['ema_slow']: ls += cfg.weight_trend
        elif candle['ema_fast'] < candle['ema_mid'] < candle['ema_slow']: ss += cfg.weight_trend
        if candle['ema_fast'] > candle['ema_mid'] and c > candle['ema_fast']: ls += cfg.weight_momentum_strong
        elif candle['ema_fast'] < candle['ema_mid'] and c < candle['ema_fast']: ss += cfg.weight_momentum_strong
        if rsi < cfg.rsi_oversold: ls += cfg.weight_rsi_extreme
        elif rsi > cfg.rsi_overbought: ss += cfg.weight_rsi_extreme
        if c < candle['bb_lower']: ls += cfg.weight_bb
        elif c > candle['bb_upper']: ss += cfg.weight_bb
        if candle['macd_hist'] > 0 and candle['macd_line'] > candle['macd_signal']: ls += cfg.weight_macd
        elif candle['macd_hist'] < 0 and candle['macd_line'] < candle['macd_signal']: ss += cfg.weight_macd
        if candle['stoch_k'] < 20 and candle['stoch_k'] > candle['stoch_d']: ls += cfg.weight_stoch
        elif candle['stoch_k'] > 80 and candle['stoch_k'] < candle['stoch_d']: ss += cfg.weight_stoch
        if candle['volume'] > candle['vol_sma'] * 1.5:
            if ls > ss: ls += cfg.weight_volume
            elif ss > ls: ss += cfg.weight_volume
        th = cfg.min_signal_strength_volatile if is_volatile else cfg.min_signal_strength
        if ls > ss and ls >= th and can_l: return 'LONG', ls
        elif ss > ls and ss >= th and can_s: return 'SHORT', ss
        return None, max(ls, ss)

    def simulate_trade(self, ec: Dict, data: List[Dict], ei: int, d: str, cfg: StrategyConfig) -> Dict:
        ep = ec['close']
        if d == 'LONG': slp, tpp = ep*(1-cfg.stop_loss_pct/100), ep*(1+cfg.take_profit_pct/100)
        else: slp, tpp = ep*(1+cfg.stop_loss_pct/100), ep*(1-cfg.take_profit_pct/100)
        for i in range(ei+1, len(data)):
            cn = data[i]
            if d == 'LONG':
                if cn['low'] <= slp: return {'exit_idx': i, 'exit_price': slp, 'exit_reason': 'sl', 'pnl': -cfg.stop_loss_pct}
                if cn['high'] >= tpp: return {'exit_idx': i, 'exit_price': tpp, 'exit_reason': 'tp', 'pnl': cfg.take_profit_pct}
            else:
                if cn['high'] >= slp: return {'exit_idx': i, 'exit_price': slp, 'exit_reason': 'sl', 'pnl': -cfg.stop_loss_pct}
                if cn['low'] <= tpp: return {'exit_idx': i, 'exit_price': tpp, 'exit_reason': 'tp', 'pnl': cfg.take_profit_pct}
        lp = data[-1]['close']
        pnl = ((lp-ep)/ep*100) if d == 'LONG' else ((ep-lp)/ep*100)
        return {'exit_idx': len(data)-1, 'exit_price': lp, 'exit_reason': 'end', 'pnl': round(pnl, 2)}

    def run_backtest(self, strat: StrategyConfig, start_date: str, end_date: str) -> BacktestResult:
        result = BacktestResult(strategy_id=strat.strategy_id, strategy_name=strat.name, start_date=start_date, end_date=end_date)
        all_trades = []
        for symbol in strat.trading_pairs:
            print(f"Backtesting {symbol}...")
            all_data = []
            cs = datetime.strptime(start_date, '%Y-%m-%d')
            end = datetime.strptime(end_date, '%Y-%m-%d')
            while cs < end:
                ce = min(cs + timedelta(days=30), end)
                all_data.extend(self.fetch_historical_data(symbol, cs.strftime('%Y-%m-%d'), ce.strftime('%Y-%m-%d')))
                cs = ce
            if not all_data: continue
            all_data = self.calculate_indicators(all_data, strat)
            iv = symbol in strat.volatile_coins
            i = 50
            while i < len(all_data):
                cn = all_data[i]
                sig, st = self.generate_signal(cn, strat, iv)
                if sig:
                    tr = self.simulate_trade(cn, all_data, i, sig, strat)
                    et = datetime.fromtimestamp(cn['timestamp']/1000)
                    xt = datetime.fromtimestamp(all_data[tr['exit_idx']]['timestamp']/1000)
                    all_trades.append({'symbol': symbol, 'direction': sig,
                        'entry_time': et.strftime('%Y-%m-%d %H:%M'), 'exit_time': xt.strftime('%Y-%m-%d %H:%M'),
                        'entry_price': cn['close'], 'exit_price': tr['exit_price'],
                        'pnl': tr['pnl'], 'signal_strength': round(st, 2), 'exit_reason': tr['exit_reason']})
                    i = tr['exit_idx'] + 1
                else: i += 1
        result.trades = all_trades
        result.calculate_metrics()
        print(f"Done: {result.total_trades} trades, {result.win_rate:.1f}% WR, {result.total_pnl:.1f}% PnL")
        return result
