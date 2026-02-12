"""
Trading Environment for Deep Reinforcement Learning.

Gym-compatible environment simulating crypto futures scalping on Binance.
Handles:
  - Multi-feature observation space (OHLCV + indicators)
  - Discrete action space: HOLD / LONG / SHORT / CLOSE
  - Realistic fee + slippage model
  - Custom reward shaping for PnL, drawdown, transaction costs
"""
import numpy as np
import pandas as pd
import gym
from gym import spaces
from typing import Optional, Dict, Tuple, List


class TradingEnvironment(gym.Env):
    """
    Crypto Futures scalping environment for RL agents.

    Observation: sliding window of normalised OHLCV + indicator features.
    Action:      0 = HOLD, 1 = LONG, 2 = SHORT, 3 = CLOSE
    Reward:      custom function (see ``_compute_reward``).
    """

    metadata = {"render_modes": ["human"]}

    # ── Action constants ──
    HOLD = 0
    LONG = 1
    SHORT = 2
    CLOSE = 3

    def __init__(
        self,
        df: pd.DataFrame,
        feature_columns: Optional[List[str]] = None,
        window_size: int = 30,
        initial_balance: float = 1000.0,
        commission: float = 0.0004,      # 0.04% taker
        slippage_bps: float = 2.0,       # 2 bps slippage
        leverage: int = 3,
        max_position_pct: float = 0.15,  # of balance
        episode_length: Optional[int] = None,
    ):
        super().__init__()

        self.df = df.reset_index(drop=True).copy()
        self.window_size = window_size
        self.initial_balance = initial_balance
        self.commission = commission
        self.slippage_pct = slippage_bps / 10_000
        self.leverage = leverage
        self.max_position_pct = max_position_pct
        self.episode_length = episode_length

        # Feature columns
        default_features = [
            'open', 'high', 'low', 'close', 'volume',
            'rsi', 'macd_hist', 'bb_position', 'atr_pct',
            'adx', 'volume_ratio', 'ema_9', 'ema_21', 'ema_50',
            'stoch_k', 'stoch_d', 'obv',
        ]
        self.feature_columns = feature_columns or [
            c for c in default_features if c in self.df.columns
        ]
        # Fallback: at minimum need OHLCV
        if len(self.feature_columns) < 5:
            self.feature_columns = [c for c in ['open', 'high', 'low', 'close', 'volume'] if c in self.df.columns]

        self.n_features = len(self.feature_columns)

        # Normalisation stats (computed per-reset on training split)
        self._feature_mean = None
        self._feature_std = None

        # Spaces
        # obs = window of features + position info (3 extra: position_side, unrealised_pnl, hold_time_norm)
        obs_dim = self.window_size * self.n_features + 3
        self.observation_space = spaces.Box(
            low=-np.inf, high=np.inf, shape=(obs_dim,), dtype=np.float32
        )
        self.action_space = spaces.Discrete(4)  # HOLD, LONG, SHORT, CLOSE

        # State (set in reset)
        self._step = 0
        self._start_idx = 0
        self._end_idx = 0
        self.balance = initial_balance
        self.peak_balance = initial_balance
        self.position = None  # {'side': 1/-1, 'entry': float, 'size': float, 'step': int}
        self.trades: List[Dict] = []
        self.equity_curve: List[float] = []
        self.done = False

    # ──────────────────────────── Gym API ────────────────────────────

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        self.balance = self.initial_balance
        self.peak_balance = self.initial_balance
        self.position = None
        self.trades = []
        self.equity_curve = [self.initial_balance]
        self.done = False

        # Random starting point (leave room for window + at least 100 steps)
        max_start = len(self.df) - self.window_size - 100
        if max_start <= self.window_size:
            self._start_idx = self.window_size
        else:
            self._start_idx = self.np_random.integers(self.window_size, max_start)

        if self.episode_length:
            self._end_idx = min(self._start_idx + self.episode_length, len(self.df) - 1)
        else:
            self._end_idx = len(self.df) - 1

        self._step = self._start_idx

        # Compute normalisation on the window preceding start
        window_data = self.df[self.feature_columns].iloc[:self._start_idx]
        self._feature_mean = window_data.mean().values.astype(np.float32)
        self._feature_std = window_data.std().values.astype(np.float32)
        self._feature_std[self._feature_std < 1e-8] = 1.0

        obs = self._get_observation()
        info = self._get_info()
        return obs, info

    def step(self, action: int) -> Tuple[np.ndarray, float, bool, bool, dict]:
        if self.done:
            obs = self._get_observation()
            return obs, 0.0, True, False, self._get_info()

        current_price = float(self.df.iloc[self._step]['close'])
        prev_balance = self.balance
        reward = 0.0
        trade_made = False

        # ── Execute action ──
        if action == self.LONG:
            if self.position is None:
                self._open_position(1, current_price)
                trade_made = True
            elif self.position['side'] == -1:
                # Close short, then open long
                reward += self._close_position(current_price)
                self._open_position(1, current_price)
                trade_made = True

        elif action == self.SHORT:
            if self.position is None:
                self._open_position(-1, current_price)
                trade_made = True
            elif self.position['side'] == 1:
                reward += self._close_position(current_price)
                self._open_position(-1, current_price)
                trade_made = True

        elif action == self.CLOSE:
            if self.position is not None:
                reward += self._close_position(current_price)
                trade_made = True

        # HOLD: do nothing

        # ── Advance ──
        self._step += 1

        # Check if episode is done
        truncated = self._step >= self._end_idx
        terminated = self.balance <= self.initial_balance * 0.5  # 50% drawdown = bust

        if truncated or terminated:
            # Force close on episode end
            if self.position is not None:
                close_price = float(self.df.iloc[min(self._step, len(self.df) - 1)]['close'])
                reward += self._close_position(close_price)
            self.done = True

        # ── Compute reward ──
        reward += self._compute_reward(prev_balance, current_price, trade_made)

        # Track equity
        equity = self._calculate_equity(
            float(self.df.iloc[min(self._step, len(self.df) - 1)]['close'])
        )
        self.equity_curve.append(equity)
        self.peak_balance = max(self.peak_balance, equity)

        obs = self._get_observation()
        info = self._get_info()

        return obs, float(reward), terminated, truncated, info

    # ──────────────────────────── Position Management ────────────────

    def _open_position(self, side: int, price: float):
        slipped_price = price * (1 + side * self.slippage_pct)
        position_value = self.balance * self.max_position_pct * self.leverage
        size = position_value / slipped_price
        fee = position_value * self.commission
        self.balance -= fee

        self.position = {
            'side': side,
            'entry': slipped_price,
            'size': size,
            'value': position_value,
            'step': self._step,
        }

    def _close_position(self, price: float) -> float:
        if self.position is None:
            return 0.0

        side = self.position['side']
        entry = self.position['entry']
        size = self.position['size']

        slipped_price = price * (1 - side * self.slippage_pct)
        pnl = side * (slipped_price - entry) * size
        fee = abs(size * slipped_price) * self.commission
        net_pnl = pnl - fee
        self.balance += net_pnl

        self.trades.append({
            'side': 'LONG' if side == 1 else 'SHORT',
            'entry': entry,
            'exit': slipped_price,
            'pnl': net_pnl,
            'pnl_pct': (net_pnl / self.position['value']) * 100,
            'hold_bars': self._step - self.position['step'],
            'fee': fee + self.position['value'] * self.commission,
        })

        self.position = None
        return net_pnl

    # ──────────────────────────── Reward Function ────────────────────

    def _compute_reward(self, prev_balance: float, current_price: float,
                        trade_made: bool) -> float:
        """
        Custom reward combining:
          - Realised P&L (already added by _close_position)
          - Unrealised P&L delta
          - Drawdown penalty
          - Idle penalty (holding too long)
          - Transaction cost awareness
        """
        reward = 0.0

        # Unrealised PnL change (for open positions)
        if self.position is not None:
            side = self.position['side']
            entry = self.position['entry']
            size = self.position['size']
            unrealised = side * (current_price - entry) * size
            unrealised_pct = unrealised / self.initial_balance
            reward += unrealised_pct * 10  # Scale factor

            # Penalise holding too long (scalping should be quick)
            hold_bars = self._step - self.position['step']
            if hold_bars > 20:
                reward -= 0.001 * (hold_bars - 20)

        # Drawdown penalty
        equity = self._calculate_equity(current_price)
        if self.peak_balance > 0:
            drawdown = (self.peak_balance - equity) / self.peak_balance
            if drawdown > 0.02:
                reward -= drawdown * 5

        # Small reward for profitable balance growth
        balance_change = (self.balance - prev_balance) / self.initial_balance
        reward += balance_change * 50

        return reward

    # ──────────────────────────── Observation ────────────────────────

    def _get_observation(self) -> np.ndarray:
        idx = min(self._step, len(self.df) - 1)
        start = max(0, idx - self.window_size + 1)

        # Get feature window
        window = self.df[self.feature_columns].iloc[start:idx + 1].values.astype(np.float32)

        # Pad if needed
        if len(window) < self.window_size:
            pad = np.zeros((self.window_size - len(window), self.n_features), dtype=np.float32)
            window = np.vstack([pad, window])

        # Normalise
        if self._feature_mean is not None:
            window = (window - self._feature_mean) / self._feature_std

        # Replace NaN/inf
        window = np.nan_to_num(window, nan=0.0, posinf=3.0, neginf=-3.0)

        # Flatten
        flat = window.flatten()

        # Position info
        if self.position is not None:
            pos_side = float(self.position['side'])
            current_price = float(self.df.iloc[idx]['close'])
            unrealised_pct = self.position['side'] * (current_price - self.position['entry']) / self.position['entry']
            hold_norm = min((self._step - self.position['step']) / 50.0, 1.0)
        else:
            pos_side = 0.0
            unrealised_pct = 0.0
            hold_norm = 0.0

        pos_info = np.array([pos_side, unrealised_pct, hold_norm], dtype=np.float32)
        obs = np.concatenate([flat, pos_info])

        return obs

    def _calculate_equity(self, current_price: float) -> float:
        equity = self.balance
        if self.position is not None:
            side = self.position['side']
            entry = self.position['entry']
            size = self.position['size']
            unrealised = side * (current_price - entry) * size
            equity += unrealised
        return equity

    def _get_info(self) -> dict:
        return {
            'balance': self.balance,
            'equity': self._calculate_equity(
                float(self.df.iloc[min(self._step, len(self.df) - 1)]['close'])
            ),
            'position': self.position,
            'n_trades': len(self.trades),
            'step': self._step,
            'peak_balance': self.peak_balance,
        }

    # ──────────────────────────── Metrics ────────────────────────────

    def get_episode_metrics(self) -> Dict:
        """Compute episode performance metrics."""
        if not self.trades:
            return {
                'total_trades': 0, 'win_rate': 0, 'total_pnl': 0,
                'sharpe': 0, 'max_drawdown': 0, 'final_balance': self.balance,
            }

        pnls = [t['pnl'] for t in self.trades]
        wins = sum(1 for p in pnls if p > 0)
        total_pnl = sum(pnls)
        returns = np.array(pnls) / self.initial_balance

        # Sharpe
        if len(returns) > 1 and np.std(returns) > 0:
            sharpe = np.mean(returns) / np.std(returns) * np.sqrt(252 * 24)
        else:
            sharpe = 0.0

        # Max drawdown from equity curve
        eq = np.array(self.equity_curve)
        peak = np.maximum.accumulate(eq)
        dd = (peak - eq) / peak
        max_dd = float(np.max(dd)) if len(dd) > 0 else 0.0

        return {
            'total_trades': len(self.trades),
            'win_rate': wins / len(self.trades) if self.trades else 0,
            'total_pnl': total_pnl,
            'total_return_pct': (self.balance - self.initial_balance) / self.initial_balance * 100,
            'sharpe': sharpe,
            'max_drawdown': max_dd * 100,
            'final_balance': self.balance,
            'avg_hold_bars': np.mean([t['hold_bars'] for t in self.trades]),
            'total_fees': sum(t['fee'] for t in self.trades),
            'avg_pnl': np.mean(pnls),
        }


class ContinuousTradingEnvironment(TradingEnvironment):
    """
    Variant with continuous action space for PPO / SAC.

    Action: [position_target]  ∈ [-1, 1]
      -1.0 = full short
       0.0 = flat (no position)
      +1.0 = full long
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.action_space = spaces.Box(
            low=np.array([-1.0], dtype=np.float32),
            high=np.array([1.0], dtype=np.float32),
        )

    def step(self, action: np.ndarray):
        target = float(np.clip(action[0], -1.0, 1.0))
        current_price = float(self.df.iloc[self._step]['close'])

        # Determine desired position
        threshold = 0.2  # Dead zone
        if abs(target) < threshold:
            discrete_action = self.CLOSE if self.position else self.HOLD
        elif target > 0:
            if self.position and self.position['side'] == 1:
                discrete_action = self.HOLD
            else:
                discrete_action = self.LONG
        else:
            if self.position and self.position['side'] == -1:
                discrete_action = self.HOLD
            else:
                discrete_action = self.SHORT

        return super().step(discrete_action)
