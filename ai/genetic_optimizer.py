"""
Genetic Algorithm Parameter Optimizer — Evolves strategy parameters online.

Runs in background: periodically backtests parameter variants on recent data,
selects the best, and publishes optimized parameter overrides.

This implements the CGA (Coordinated Genetic Algorithm) approach from
recent research, adapted for online/live optimization.
"""
import os
import json
import random
import copy
import time
import threading
import numpy as np
import pandas as pd
from datetime import datetime, timezone
from typing import Dict, List, Tuple, Optional

from utils.logger import get_logger

logger = get_logger(__name__)

STATE_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "ai_models", "ga_optimizer_state.json")

# ─── Parameter Search Space ──────────────────────────────────────────────────

PARAMETER_SPACE = {
    "MIN_SIGNAL_STRENGTH": {
        "min": 0.45, "max": 0.85, "step": 0.05, "type": "float",
        "description": "Minimum signal strength to open a trade"
    },
    "RSI_OVERBOUGHT": {
        "min": 55, "max": 75, "step": 5, "type": "int",
        "description": "RSI level considered overbought"
    },
    "RSI_OVERSOLD": {
        "min": 25, "max": 45, "step": 5, "type": "int",
        "description": "RSI level considered oversold"
    },
    "DEFAULT_STOP_LOSS_PCT": {
        "min": 0.4, "max": 2.0, "step": 0.1, "type": "float",
        "description": "Stop loss percentage"
    },
    "DEFAULT_TAKE_PROFIT_PCT": {
        "min": 1.0, "max": 5.0, "step": 0.25, "type": "float",
        "description": "Take profit percentage"
    },
    "MIN_ADX_THRESHOLD": {
        "min": 15, "max": 35, "step": 5, "type": "int",
        "description": "Minimum ADX for trend confirmation"
    },
    "MIN_VOLUME_RATIO": {
        "min": 0.3, "max": 1.5, "step": 0.1, "type": "float",
        "description": "Minimum volume ratio filter"
    },
    "EMA_FAST": {
        "min": 5, "max": 15, "step": 2, "type": "int",
        "description": "Fast EMA period"
    },
    "EMA_MEDIUM": {
        "min": 15, "max": 30, "step": 3, "type": "int",
        "description": "Medium EMA period"
    },
    "EMA_SLOW": {
        "min": 40, "max": 100, "step": 10, "type": "int",
        "description": "Slow EMA period"
    },
    # ── Position Sizing Parameters (new) ──
    "POSITION_SIZE_PCT": {
        "min": 0.5, "max": 5.0, "step": 0.5, "type": "float",
        "description": "Position size as % of capital"
    },
    "SCALE_IN_THRESHOLD": {
        "min": 0.0, "max": 0.5, "step": 0.1, "type": "float",
        "description": "Score delta above min_signal to add to position (0=disabled)"
    },
    "MAX_DRAWDOWN_HALT": {
        "min": 3.0, "max": 15.0, "step": 1.0, "type": "float",
        "description": "Max drawdown % before halting trading"
    },
}


class Individual:
    """A single parameter set (chromosome) in the population"""
    
    def __init__(self, params: Optional[Dict] = None):
        if params:
            self.params = dict(params)
        else:
            # Random initialization from search space
            self.params = {}
            for name, space in PARAMETER_SPACE.items():
                if space["type"] == "float":
                    steps = int((space["max"] - space["min"]) / space["step"]) + 1
                    val = space["min"] + random.randint(0, steps - 1) * space["step"]
                    self.params[name] = round(val, 4)
                else:
                    steps = int((space["max"] - space["min"]) / space["step"]) + 1
                    val = space["min"] + random.randint(0, steps - 1) * space["step"]
                    self.params[name] = int(val)
        
        self.fitness = 0.0       # Sharpe ratio or composite score
        self.win_rate = 0.0
        self.total_pnl = 0.0
        self.num_trades = 0
        self.sharpe = 0.0
        self.max_drawdown = 0.0

    def mutate(self, mutation_rate: float = 0.2):
        """Randomly mutate some parameters"""
        for name, space in PARAMETER_SPACE.items():
            if random.random() < mutation_rate:
                if space["type"] == "float":
                    delta = random.choice([-1, 1]) * space["step"]
                    self.params[name] = round(
                        max(space["min"], min(space["max"], self.params[name] + delta)), 4
                    )
                else:
                    delta = random.choice([-1, 1]) * space["step"]
                    self.params[name] = int(
                        max(space["min"], min(space["max"], self.params[name] + delta))
                    )

    @staticmethod
    def crossover(parent1: 'Individual', parent2: 'Individual') -> 'Individual':
        """Single-point crossover between two parents"""
        child_params = {}
        keys = list(PARAMETER_SPACE.keys())
        crossover_point = random.randint(1, len(keys) - 1)
        
        for i, key in enumerate(keys):
            if i < crossover_point:
                child_params[key] = parent1.params[key]
            else:
                child_params[key] = parent2.params[key]
        
        return Individual(child_params)

    def to_dict(self):
        return {
            "params": self.params,
            "fitness": self.fitness,
            "win_rate": self.win_rate,
            "total_pnl": self.total_pnl,
            "num_trades": self.num_trades,
            "sharpe": self.sharpe,
            "max_drawdown": self.max_drawdown,
        }


class GeneticOptimizer:
    """
    Genetic Algorithm for strategy parameter optimization.
    
    Population of parameter sets evolves over generations.
    Fitness is evaluated by backtesting on recent data.
    Best parameters are published as overrides for the live strategy.
    """

    def __init__(self, population_size: int = 20, generations: int = 10):
        self.population_size = population_size
        self.generations = generations
        self.population: List[Individual] = []
        self.best_individual: Optional[Individual] = None
        self.generation_count = 0
        self.history: List[Dict] = []  # Track evolution progress
        
        # Current recommended overrides
        self.active_overrides: Dict = {}
        self.override_fitness: float = 0.0
        
        # Background optimization
        self._running = False
        self._thread: Optional[threading.Thread] = None
        
        self._load_state()

    def initialize_population(self, base_params: Optional[Dict] = None):
        """Create initial population, seeded with current settings"""
        self.population = []
        
        # First individual = current live settings (elite seed)
        if base_params:
            elite = Individual(base_params)
            self.population.append(elite)
        
        # Fill rest randomly
        while len(self.population) < self.population_size:
            self.population.append(Individual())

    def evaluate_fitness(self, individual: Individual, df: pd.DataFrame, 
                         leverage: int = 3) -> float:
        """
        Evaluate a parameter set by simulating trades on historical data.
        
        This is a simplified backtest focused on speed:
        - Scans for signals using the individual's parameters
        - Simulates entries/exits with fixed SL/TP
        - Returns composite fitness score
        
        Args:
            individual: parameter set to evaluate
            df: OHLCV DataFrame with indicators
            leverage: trading leverage
            
        Returns:
            fitness score (higher = better)
        """
        params = individual.params
        capital = 100.0  # Normalized starting capital
        trades = []
        pnl_series = []
        
        sl_pct = params.get("DEFAULT_STOP_LOSS_PCT", 0.8) / 100
        tp_pct = params.get("DEFAULT_TAKE_PROFIT_PCT", 2.0) / 100
        min_signal = params.get("MIN_SIGNAL_STRENGTH", 0.70)
        min_adx = params.get("MIN_ADX_THRESHOLD", 25)
        min_vol = params.get("MIN_VOLUME_RATIO", 0.5)
        rsi_ob = params.get("RSI_OVERBOUGHT", 55)
        rsi_os = params.get("RSI_OVERSOLD", 45)
        
        in_position = False
        entry_price = 0
        entry_side = None
        entry_idx = 0
        
        for i in range(50, len(df) - 3):
            row = df.iloc[i]
            
            if in_position:
                # Check SL/TP
                price = row['close']
                high = row['high']
                low = row['low']
                
                if entry_side == 'LONG':
                    # Check stop loss (hit if low breaches SL)
                    if low <= entry_price * (1 - sl_pct):
                        pnl = -sl_pct * capital * 0.01 * leverage
                        trades.append(pnl)
                        pnl_series.append(pnl)
                        in_position = False
                    # Check take profit (hit if high breaches TP)
                    elif high >= entry_price * (1 + tp_pct):
                        pnl = tp_pct * capital * 0.01 * leverage
                        trades.append(pnl)
                        pnl_series.append(pnl)
                        in_position = False
                    elif i - entry_idx > 20:  # Time-based exit (5h for 15m candles)
                        pnl = ((price - entry_price) / entry_price) * capital * 0.01 * leverage
                        trades.append(pnl)
                        pnl_series.append(pnl)
                        in_position = False
                        
                elif entry_side == 'SHORT':
                    if high >= entry_price * (1 + sl_pct):
                        pnl = -sl_pct * capital * 0.01 * leverage
                        trades.append(pnl)
                        pnl_series.append(pnl)
                        in_position = False
                    elif low <= entry_price * (1 - tp_pct):
                        pnl = tp_pct * capital * 0.01 * leverage
                        trades.append(pnl)
                        pnl_series.append(pnl)
                        in_position = False
                    elif i - entry_idx > 20:
                        pnl = ((entry_price - price) / entry_price) * capital * 0.01 * leverage
                        trades.append(pnl)
                        pnl_series.append(pnl)
                        in_position = False
                
                continue
            
            # Signal generation (simplified version of strategy scoring)
            rsi = row.get('rsi', 50)
            adx = row.get('adx', 25)
            vol_ratio = row.get('volume_ratio', 1.0)
            bb_pos = row.get('bb_position', 0.5)
            trend = row.get('trend', 0)
            macd_hist = row.get('macd_hist', 0)
            stoch_k = row.get('stoch_k', 50)
            
            # Skip if ADX or volume too low
            if adx < min_adx or vol_ratio < min_vol:
                pnl_series.append(0)
                continue
            
            # Compute simplified score
            long_score = 0.0
            short_score = 0.0
            
            # Momentum (1h)
            mom_1h = row.get('price_change_5', 0) if 'price_change_5' in df.columns else 0
            if mom_1h > 1.0:
                long_score += 0.25
            elif mom_1h < -1.0:
                short_score += 0.25
            
            # Trend alignment
            if trend == 1:
                long_score += 0.20
            elif trend == -1:
                short_score += 0.20
            
            # RSI
            if rsi < rsi_os:
                long_score += 0.15
            elif rsi > rsi_ob:
                short_score += 0.15
            
            # MACD
            if macd_hist > 0:
                long_score += 0.10
            elif macd_hist < 0:
                short_score += 0.10
            
            # BB position
            if bb_pos < 0.15:
                long_score += 0.15
            elif bb_pos > 0.85:
                short_score += 0.15
            
            # Stochastic
            if stoch_k < 20:
                long_score += 0.10
            elif stoch_k > 80:
                short_score += 0.10
            
            # Volume confirmation
            if vol_ratio > 1.0:
                long_score += 0.05
                short_score += 0.05
            
            # Check signal threshold
            best_score = max(long_score, short_score)
            if best_score >= min_signal:
                entry_price = row['close']
                entry_side = 'LONG' if long_score > short_score else 'SHORT'
                entry_idx = i
                in_position = True
            
            pnl_series.append(0)
        
        # Calculate fitness metrics
        if not trades:
            individual.fitness = -1.0
            individual.num_trades = 0
            return -1.0
        
        total_pnl = sum(trades)
        wins = [t for t in trades if t > 0]
        win_rate = len(wins) / len(trades) if trades else 0
        
        # Sharpe ratio (annualized from 15m bars)
        if len(pnl_series) > 1 and np.std(pnl_series) > 0:
            sharpe = (np.mean(pnl_series) / np.std(pnl_series)) * np.sqrt(96 * 365)  # 96 × 15m = 1 day
        else:
            sharpe = 0
        
        # Max drawdown
        equity = np.cumsum(pnl_series)
        peak = np.maximum.accumulate(equity)
        drawdown = peak - equity
        max_dd = np.max(drawdown) if len(drawdown) > 0 else 0
        
        # Composite fitness: Sharpe + win_rate bonus - drawdown penalty
        fitness = sharpe * 0.4 + win_rate * 30 + total_pnl * 0.1 - max_dd * 0.5
        
        # Bonus for having enough trades (penalize too few)
        if len(trades) < 5:
            fitness *= 0.3
        
        individual.fitness = round(fitness, 4)
        individual.win_rate = round(win_rate * 100, 1)
        individual.total_pnl = round(total_pnl, 4)
        individual.num_trades = len(trades)
        individual.sharpe = round(sharpe, 2)
        individual.max_drawdown = round(max_dd, 4)
        
        return fitness

    def evolve_generation(self, df: pd.DataFrame, leverage: int = 3) -> Dict:
        """
        Run one generation of evolution.
        
        1. Evaluate all individuals
        2. Select best (tournament)
        3. Crossover + mutate
        4. Replace worst with offspring
        
        Returns: generation summary
        """
        if not self.population:
            return {"error": "Population not initialized"}
        
        # Evaluate fitness
        for ind in self.population:
            self.evaluate_fitness(ind, df, leverage)
        
        # Sort by fitness (best first)
        self.population.sort(key=lambda x: x.fitness, reverse=True)
        
        best = self.population[0]
        avg_fitness = np.mean([ind.fitness for ind in self.population])
        
        # Update best ever
        if self.best_individual is None or best.fitness > self.best_individual.fitness:
            self.best_individual = copy.deepcopy(best)
            self.active_overrides = dict(best.params)
            self.override_fitness = best.fitness
        
        # Selection + reproduction
        new_population = []
        
        # Elitism: keep top 3
        elite_count = min(3, len(self.population))
        for i in range(elite_count):
            new_population.append(copy.deepcopy(self.population[i]))
        
        # Fill rest with offspring
        while len(new_population) < self.population_size:
            # Tournament selection (size 3)
            tournament = random.sample(self.population, min(3, len(self.population)))
            parent1 = max(tournament, key=lambda x: x.fitness)
            
            tournament = random.sample(self.population, min(3, len(self.population)))
            parent2 = max(tournament, key=lambda x: x.fitness)
            
            child = Individual.crossover(parent1, parent2)
            child.mutate(mutation_rate=0.25)
            new_population.append(child)
        
        self.population = new_population[:self.population_size]
        self.generation_count += 1
        
        summary = {
            "generation": self.generation_count,
            "best_fitness": round(best.fitness, 4),
            "avg_fitness": round(avg_fitness, 4),
            "best_params": best.params,
            "best_win_rate": best.win_rate,
            "best_pnl": best.total_pnl,
            "best_trades": best.num_trades,
            "best_sharpe": best.sharpe,
        }
        
        self.history.append(summary)
        self._save_state()
        
        logger.info(
            f"GA Gen {self.generation_count}: best fitness={best.fitness:.2f}, "
            f"win_rate={best.win_rate:.0f}%, PnL={best.total_pnl:.3f}, "
            f"trades={best.num_trades}, sharpe={best.sharpe:.2f}"
        )
        
        return summary

    def run_optimization(self, df: pd.DataFrame, base_params: Dict, 
                         leverage: int = 3, generations: int = None):
        """
        Run full optimization: initialize + evolve for N generations.
        
        Args:
            df: historical OHLCV with indicators
            base_params: current live parameters (seeded as elite)
            leverage: trading leverage
            generations: override for generations count
        """
        gens = generations or self.generations
        
        self.initialize_population(base_params)
        
        logger.info(f"GA Optimizer: starting {gens} generations with {self.population_size} individuals")
        
        for gen in range(gens):
            summary = self.evolve_generation(df, leverage)
        
        logger.info(
            f"GA Optimization complete: best fitness={self.best_individual.fitness:.2f}, "
            f"params={json.dumps(self.active_overrides, indent=0)}"
        )

    # ─── Rolling Window Optimization ─────────────────────────────────────────

    def run_rolling_optimization(
        self,
        df: pd.DataFrame,
        base_params: Dict,
        leverage: int = 3,
        window_bars: int = 2880,  # ~30 days of 15m candles
        step_bars: int = 960,     # ~10 days
        walk_forward_bars: int = 480,  # ~5 days (OOS validation)
        generations: int = 8,
    ) -> List[Dict]:
        """
        Walk-forward rolling window optimisation.

        For each window:
          1. Train on `window_bars` of data (in-sample)
          2. Test best params on next `walk_forward_bars` (out-of-sample)
          3. Slide window by `step_bars` and repeat

        Returns list of per-window results with IS and OOS performance.
        """
        n = len(df)
        if n < window_bars + walk_forward_bars:
            logger.warning(
                f"Rolling opt: need {window_bars + walk_forward_bars} bars, got {n}"
            )
            return []

        results: List[Dict] = []
        cursor = 0

        while cursor + window_bars + walk_forward_bars <= n:
            is_df = df.iloc[cursor : cursor + window_bars].copy()
            oos_df = df.iloc[
                cursor + window_bars : cursor + window_bars + walk_forward_bars
            ].copy()

            # In-sample optimisation
            self.initialize_population(base_params)
            for _ in range(generations):
                self.evolve_generation(is_df, leverage)

            best = self.best_individual
            if best is None:
                cursor += step_bars
                continue

            # Out-of-sample evaluation of the best individual
            oos_ind = copy.deepcopy(best)
            self.evaluate_fitness(oos_ind, oos_df, leverage)

            result = {
                "window_start": int(cursor),
                "window_end": int(cursor + window_bars),
                "oos_start": int(cursor + window_bars),
                "oos_end": int(cursor + window_bars + walk_forward_bars),
                "is_fitness": round(best.fitness, 4),
                "is_sharpe": best.sharpe,
                "is_win_rate": best.win_rate,
                "is_trades": best.num_trades,
                "oos_fitness": round(oos_ind.fitness, 4),
                "oos_sharpe": oos_ind.sharpe,
                "oos_win_rate": oos_ind.win_rate,
                "oos_trades": oos_ind.num_trades,
                "best_params": dict(best.params),
            }
            results.append(result)
            logger.info(
                f"Rolling window [{cursor}:{cursor + window_bars}] "
                f"IS Sharpe={best.sharpe:.2f}, OOS Sharpe={oos_ind.sharpe:.2f}, "
                f"OOS WR={oos_ind.win_rate:.0f}%"
            )

            cursor += step_bars

        # Use the params from the best OOS window as the active overrides
        if results:
            best_oos = max(results, key=lambda r: r["oos_fitness"])
            self.active_overrides = best_oos["best_params"]
            self.override_fitness = best_oos["oos_fitness"]
            logger.info(
                f"Rolling opt done: {len(results)} windows, "
                f"best OOS fitness={best_oos['oos_fitness']:.2f}"
            )
            self._save_state()

        return results

    def get_parameter_overrides(self) -> Dict:
        """Get the current best parameter overrides for the live strategy"""
        if self.best_individual and self.best_individual.fitness > 0:
            return dict(self.active_overrides)
        return {}

    def get_stats(self) -> Dict:
        """Get optimizer statistics"""
        return {
            "generation_count": self.generation_count,
            "population_size": self.population_size,
            "best_fitness": round(self.best_individual.fitness, 4) if self.best_individual else 0,
            "best_params": self.active_overrides,
            "best_win_rate": self.best_individual.win_rate if self.best_individual else 0,
            "best_sharpe": self.best_individual.sharpe if self.best_individual else 0,
            "evolution_history": self.history[-10:],  # Last 10 generations
        }

    def _save_state(self):
        """Persist optimizer state"""
        try:
            os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
            state = {
                "generation_count": self.generation_count,
                "active_overrides": self.active_overrides,
                "override_fitness": self.override_fitness,
                "best_individual": self.best_individual.to_dict() if self.best_individual else None,
                "history": self.history[-20:],
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            with open(STATE_FILE, "w") as f:
                json.dump(state, f, indent=2)
        except Exception as e:
            logger.warning(f"Error saving GA state: {e}")

    def _load_state(self):
        """Load optimizer state"""
        try:
            if not os.path.exists(STATE_FILE):
                return
            with open(STATE_FILE, "r") as f:
                state = json.load(f)
            self.generation_count = state.get("generation_count", 0)
            self.active_overrides = state.get("active_overrides", {})
            self.override_fitness = state.get("override_fitness", 0)
            self.history = state.get("history", [])
            
            best = state.get("best_individual")
            if best:
                self.best_individual = Individual(best.get("params"))
                self.best_individual.fitness = best.get("fitness", 0)
                self.best_individual.win_rate = best.get("win_rate", 0)
                self.best_individual.sharpe = best.get("sharpe", 0)
            
            if self.generation_count > 0:
                logger.info(f"GA loaded: gen {self.generation_count}, best fitness={self.override_fitness:.2f}")
        except Exception as e:
            logger.warning(f"Error loading GA state: {e}")

    # Public aliases expected by MetaController
    def save(self):
        self._save_state()

    def load(self):
        self._load_state()

    def evolve(self, df: pd.DataFrame, generations: int = 10, population_size: int = 20, **kwargs):
        """
        Run multiple generations of evolution.
        Wrapper called by ai_strategy — delegates to evolve_generation().
        """
        results = []
        for gen in range(generations):
            result = self.evolve_generation(df, leverage=kwargs.get('leverage', 3))
            results.append(result)
            if result.get('error'):
                break
        return results[-1] if results else {"error": "no_generations_run"}
