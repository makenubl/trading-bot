"""
Deep Q-Network (Double DQN + Dueling Architecture) for crypto scalping.

Architecture:
  - Dueling DQN: separate value and advantage streams
  - Double DQN: decouple action selection from evaluation
  - Prioritised Experience Replay (proportional)
  - Target network with soft updates (Polyak averaging)
"""
import os
import random
import numpy as np
import torch
import torch.nn as nn
import torch.optim as optim
from collections import deque, namedtuple
from typing import Dict, List, Optional, Tuple

from utils.logger import get_logger

logger = get_logger(__name__)

Transition = namedtuple('Transition', ('state', 'action', 'reward', 'next_state', 'done'))

MODELS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "ai_models")


# ─────────────────────────── Dueling DQN Network ─────────────────────────────

class DuelingQNetwork(nn.Module):
    """
    Dueling DQN: splits into Value and Advantage streams.
    
    Q(s, a) = V(s) + A(s, a) - mean(A(s, ·))
    """

    def __init__(self, state_dim: int, action_dim: int, hidden_dim: int = 256):
        super().__init__()
        self.feature = nn.Sequential(
            nn.Linear(state_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.ReLU(),
        )
        # Value stream
        self.value_stream = nn.Sequential(
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.ReLU(),
            nn.Linear(hidden_dim // 2, 1),
        )
        # Advantage stream
        self.advantage_stream = nn.Sequential(
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.ReLU(),
            nn.Linear(hidden_dim // 2, action_dim),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        features = self.feature(x)
        value = self.value_stream(features)
        advantage = self.advantage_stream(features)
        # Combine: Q = V + (A - mean(A))
        q_values = value + advantage - advantage.mean(dim=-1, keepdim=True)
        return q_values


# ─────────────────────── Prioritised Replay Buffer ───────────────────────────

class PrioritisedReplayBuffer:
    """
    Proportional prioritised experience replay.
    Priorities based on TD-error magnitude.
    """

    def __init__(self, capacity: int = 100_000, alpha: float = 0.6):
        self.capacity = capacity
        self.alpha = alpha  # prioritisation exponent
        self.buffer: List[Optional[Transition]] = []
        self.priorities = np.zeros(capacity, dtype=np.float32)
        self.position = 0
        self.size = 0

    def push(self, *args):
        max_priority = self.priorities[:self.size].max() if self.size > 0 else 1.0
        transition = Transition(*args)

        if self.size < self.capacity:
            self.buffer.append(transition)
        else:
            self.buffer[self.position] = transition

        self.priorities[self.position] = max_priority
        self.position = (self.position + 1) % self.capacity
        self.size = min(self.size + 1, self.capacity)

    def sample(self, batch_size: int, beta: float = 0.4) -> Tuple:
        priorities = self.priorities[:self.size] ** self.alpha
        probabilities = priorities / priorities.sum()

        indices = np.random.choice(self.size, batch_size, p=probabilities, replace=False)
        transitions = [self.buffer[i] for i in indices]

        # Importance-sampling weights
        weights = (self.size * probabilities[indices]) ** (-beta)
        weights /= weights.max()  # normalise

        batch = Transition(*zip(*transitions))
        return batch, indices, torch.FloatTensor(weights)

    def update_priorities(self, indices: np.ndarray, td_errors: np.ndarray):
        for idx, td in zip(indices, td_errors):
            self.priorities[idx] = abs(td) + 1e-6

    def __len__(self):
        return self.size


# ─────────────────────────── DQN Agent ───────────────────────────────────────

class DQNAgent:
    """
    Double Dueling DQN with prioritised replay for trading.
    
    Actions: 0=HOLD, 1=LONG, 2=SHORT, 3=CLOSE
    """

    def __init__(
        self,
        state_dim: int,
        action_dim: int = 4,
        hidden_dim: int = 256,
        lr: float = 1e-4,
        gamma: float = 0.99,
        tau: float = 0.005,
        epsilon_start: float = 1.0,
        epsilon_end: float = 0.01,
        epsilon_decay: int = 50_000,
        buffer_size: int = 100_000,
        batch_size: int = 64,
        update_every: int = 4,
        target_update_every: int = 1000,
    ):
        self.state_dim = state_dim
        self.action_dim = action_dim
        self.gamma = gamma
        self.tau = tau
        self.batch_size = batch_size
        self.update_every = update_every
        self.target_update_every = target_update_every

        # Epsilon-greedy
        self.epsilon = epsilon_start
        self.epsilon_end = epsilon_end
        self.epsilon_decay = epsilon_decay
        self.step_count = 0

        # Device
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

        # Networks
        self.q_network = DuelingQNetwork(state_dim, action_dim, hidden_dim).to(self.device)
        self.target_network = DuelingQNetwork(state_dim, action_dim, hidden_dim).to(self.device)
        self.target_network.load_state_dict(self.q_network.state_dict())
        self.target_network.eval()

        # Optimiser
        self.optimizer = optim.Adam(self.q_network.parameters(), lr=lr)
        self.loss_fn = nn.SmoothL1Loss(reduction='none')  # Huber loss

        # Replay buffer
        self.replay_buffer = PrioritisedReplayBuffer(buffer_size)

        # Metrics
        self.train_losses: List[float] = []
        self.episode_rewards: List[float] = []

    def select_action(self, state: np.ndarray, evaluate: bool = False) -> int:
        """Epsilon-greedy action selection."""
        self.step_count += 1

        # Decay epsilon
        self.epsilon = self.epsilon_end + (1.0 - self.epsilon_end) * \
            np.exp(-self.step_count / self.epsilon_decay)

        if not evaluate and random.random() < self.epsilon:
            return random.randint(0, self.action_dim - 1)

        state_t = torch.FloatTensor(state).unsqueeze(0).to(self.device)
        with torch.no_grad():
            q_values = self.q_network(state_t)
        return int(q_values.argmax(dim=1).item())

    def store_transition(self, state, action, reward, next_state, done):
        self.replay_buffer.push(state, action, reward, next_state, done)

    def train_step(self) -> Optional[float]:
        """Perform one training step (Double DQN update)."""
        if len(self.replay_buffer) < self.batch_size:
            return None

        if self.step_count % self.update_every != 0:
            return None

        # Sample from prioritised replay
        beta = min(1.0, 0.4 + self.step_count * (1.0 - 0.4) / 100_000)
        batch, indices, weights = self.replay_buffer.sample(self.batch_size, beta)

        states = torch.FloatTensor(np.array(batch.state)).to(self.device)
        actions = torch.LongTensor(batch.action).unsqueeze(1).to(self.device)
        rewards = torch.FloatTensor(batch.reward).to(self.device)
        next_states = torch.FloatTensor(np.array(batch.next_state)).to(self.device)
        dones = torch.FloatTensor(batch.done).to(self.device)
        weights = weights.to(self.device)

        # Current Q values
        current_q = self.q_network(states).gather(1, actions).squeeze(1)

        # Double DQN: select action with online net, evaluate with target net
        with torch.no_grad():
            next_actions = self.q_network(next_states).argmax(dim=1, keepdim=True)
            next_q = self.target_network(next_states).gather(1, next_actions).squeeze(1)
            target_q = rewards + (1 - dones) * self.gamma * next_q

        # Weighted Huber loss
        td_errors = current_q - target_q
        loss = (self.loss_fn(current_q, target_q) * weights).mean()

        self.optimizer.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(self.q_network.parameters(), 10.0)
        self.optimizer.step()

        # Update priorities
        self.replay_buffer.update_priorities(
            indices, td_errors.detach().cpu().numpy()
        )

        # Soft update target network
        if self.step_count % self.target_update_every == 0:
            self._soft_update()

        loss_val = loss.item()
        self.train_losses.append(loss_val)
        return loss_val

    def _soft_update(self):
        """Polyak averaging: θ_target = τ·θ_online + (1-τ)·θ_target"""
        for target_p, online_p in zip(self.target_network.parameters(),
                                      self.q_network.parameters()):
            target_p.data.copy_(self.tau * online_p.data + (1 - self.tau) * target_p.data)

    # ──────────── Training Loop ──────────────

    def train(self, env, n_episodes: int = 500, max_steps: int = 2000,
              eval_every: int = 50, verbose: bool = True) -> Dict:
        """
        Full training loop.
        
        Returns training metrics dict.
        """
        best_reward = -np.inf
        metrics = {
            'episode_rewards': [],
            'episode_trades': [],
            'episode_sharpe': [],
            'losses': [],
            'epsilons': [],
        }

        for episode in range(1, n_episodes + 1):
            state, info = env.reset()
            episode_reward = 0.0

            for step in range(max_steps):
                action = self.select_action(state)
                next_state, reward, terminated, truncated, info = env.step(action)
                done = terminated or truncated

                self.store_transition(state, action, reward, next_state, float(done))
                loss = self.train_step()

                state = next_state
                episode_reward += reward

                if done:
                    break

            # Episode metrics
            ep_metrics = env.get_episode_metrics()
            metrics['episode_rewards'].append(episode_reward)
            metrics['episode_trades'].append(ep_metrics['total_trades'])
            metrics['episode_sharpe'].append(ep_metrics['sharpe'])
            metrics['epsilons'].append(self.epsilon)

            self.episode_rewards.append(episode_reward)

            if verbose and episode % eval_every == 0:
                avg_reward = np.mean(metrics['episode_rewards'][-eval_every:])
                avg_trades = np.mean(metrics['episode_trades'][-eval_every:])
                avg_sharpe = np.mean(metrics['episode_sharpe'][-eval_every:])
                logger.info(
                    f"[DQN] Ep {episode}/{n_episodes} | "
                    f"Reward={avg_reward:.2f} | Trades={avg_trades:.1f} | "
                    f"Sharpe={avg_sharpe:.2f} | ε={self.epsilon:.3f}"
                )

                if avg_reward > best_reward:
                    best_reward = avg_reward
                    self.save("dqn_best")

        self.save("dqn_final")
        return metrics

    def predict(self, state: np.ndarray) -> Tuple[int, np.ndarray]:
        """Get action and Q-values for inference."""
        state_t = torch.FloatTensor(state).unsqueeze(0).to(self.device)
        with torch.no_grad():
            q_values = self.q_network(state_t).cpu().numpy()[0]
        action = int(np.argmax(q_values))
        return action, q_values

    # ──────────── Persistence ──────────────

    def save(self, name: str = "dqn_agent"):
        os.makedirs(MODELS_DIR, exist_ok=True)
        path = os.path.join(MODELS_DIR, f"{name}.pt")
        torch.save({
            'q_network': self.q_network.state_dict(),
            'target_network': self.target_network.state_dict(),
            'optimizer': self.optimizer.state_dict(),
            'epsilon': self.epsilon,
            'step_count': self.step_count,
            'state_dim': self.state_dim,
            'action_dim': self.action_dim,
        }, path)
        logger.info(f"[DQN] Saved to {path}")

    def load(self, name: str = "dqn_agent"):
        path = os.path.join(MODELS_DIR, f"{name}.pt")
        if not os.path.exists(path):
            logger.warning(f"[DQN] No saved model at {path}")
            return False
        checkpoint = torch.load(path, map_location=self.device, weights_only=False)
        self.q_network.load_state_dict(checkpoint['q_network'])
        self.target_network.load_state_dict(checkpoint['target_network'])
        self.optimizer.load_state_dict(checkpoint['optimizer'])
        self.epsilon = checkpoint.get('epsilon', self.epsilon_end)
        self.step_count = checkpoint.get('step_count', 0)
        logger.info(f"[DQN] Loaded from {path}")
        return True

    def get_stats(self) -> Dict:
        return {
            'type': 'Double_Dueling_DQN',
            'epsilon': round(self.epsilon, 4),
            'step_count': self.step_count,
            'buffer_size': len(self.replay_buffer),
            'avg_loss': round(np.mean(self.train_losses[-100:]), 6) if self.train_losses else 0,
            'episodes_trained': len(self.episode_rewards),
            'avg_reward_last_50': round(np.mean(self.episode_rewards[-50:]), 3) if self.episode_rewards else 0,
        }
