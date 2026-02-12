"""
Proximal Policy Optimisation (PPO) for continuous-action crypto trading.

Architecture:
  - Actor-Critic with shared feature extractor
  - Clipped surrogate objective (ε = 0.2)
  - Generalised Advantage Estimation (GAE, λ = 0.95)
  - Entropy bonus for exploration
  - Continuous action space: position target ∈ [-1, 1]
"""
import os
import numpy as np
import torch
import torch.nn as nn
import torch.optim as optim
from torch.distributions import Normal
from typing import Dict, List, Optional, Tuple

from utils.logger import get_logger

logger = get_logger(__name__)

MODELS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "ai_models")


# ─────────────────────────── Actor-Critic Network ────────────────────────────

class ActorCritic(nn.Module):
    """
    Shared-backbone Actor-Critic for PPO.
    
    Actor: outputs mean + log_std → Normal distribution → action ∈ [-1, 1]
    Critic: outputs scalar state value V(s)
    """

    def __init__(self, state_dim: int, action_dim: int = 1, hidden_dim: int = 256):
        super().__init__()

        # Shared feature extractor
        self.shared = nn.Sequential(
            nn.Linear(state_dim, hidden_dim),
            nn.Tanh(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.Tanh(),
        )

        # Actor head
        self.actor_mean = nn.Linear(hidden_dim, action_dim)
        self.actor_log_std = nn.Parameter(torch.zeros(1, action_dim))

        # Critic head
        self.critic = nn.Sequential(
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.Tanh(),
            nn.Linear(hidden_dim // 2, 1),
        )

        # Initialize
        self._init_weights()

    def _init_weights(self):
        for m in self.modules():
            if isinstance(m, nn.Linear):
                nn.init.orthogonal_(m.weight, gain=np.sqrt(2))
                nn.init.constant_(m.bias, 0.0)
        # Small init for actor output
        nn.init.orthogonal_(self.actor_mean.weight, gain=0.01)

    def forward(self, state: torch.Tensor):
        features = self.shared(state)
        # Actor
        mean = torch.tanh(self.actor_mean(features))  # bound to [-1, 1]
        log_std = self.actor_log_std.expand_as(mean)
        std = torch.exp(torch.clamp(log_std, -5, 2))
        # Critic
        value = self.critic(features)
        return mean, std, value

    def get_action(self, state: torch.Tensor, deterministic: bool = False):
        mean, std, value = self(state)
        dist = Normal(mean, std)

        if deterministic:
            action = mean
        else:
            action = dist.sample()

        action = torch.clamp(action, -1.0, 1.0)
        log_prob = dist.log_prob(action).sum(dim=-1)

        return action, log_prob, value

    def evaluate(self, state: torch.Tensor, action: torch.Tensor):
        mean, std, value = self(state)
        dist = Normal(mean, std)
        log_prob = dist.log_prob(action).sum(dim=-1)
        entropy = dist.entropy().sum(dim=-1)
        return log_prob, value, entropy


# ─────────────────────────── Rollout Buffer ──────────────────────────────────

class RolloutBuffer:
    """Stores trajectory data for PPO updates."""

    def __init__(self):
        self.states = []
        self.actions = []
        self.rewards = []
        self.values = []
        self.log_probs = []
        self.dones = []

    def store(self, state, action, reward, value, log_prob, done):
        self.states.append(state)
        self.actions.append(action)
        self.rewards.append(reward)
        self.values.append(value)
        self.log_probs.append(log_prob)
        self.dones.append(done)

    def clear(self):
        self.__init__()

    def __len__(self):
        return len(self.states)

    def compute_returns_and_advantages(
        self, last_value: float, gamma: float = 0.99, gae_lambda: float = 0.95
    ) -> Tuple[np.ndarray, np.ndarray]:
        """Compute GAE advantages and discounted returns."""
        n = len(self.rewards)
        advantages = np.zeros(n, dtype=np.float32)
        returns = np.zeros(n, dtype=np.float32)

        last_gae = 0.0
        for t in reversed(range(n)):
            if t == n - 1:
                next_value = last_value
                next_non_terminal = 1.0 - self.dones[t]
            else:
                next_value = self.values[t + 1]
                next_non_terminal = 1.0 - self.dones[t]

            delta = self.rewards[t] + gamma * next_value * next_non_terminal - self.values[t]
            last_gae = delta + gamma * gae_lambda * next_non_terminal * last_gae
            advantages[t] = last_gae

        returns = advantages + np.array(self.values, dtype=np.float32)
        return returns, advantages


# ─────────────────────────── PPO Agent ───────────────────────────────────────

class PPOAgent:
    """
    PPO with clipped surrogate objective for continuous trading actions.
    
    Action ∈ [-1, 1]: position target.
      -1 = full short, 0 = flat, +1 = full long
    """

    def __init__(
        self,
        state_dim: int,
        action_dim: int = 1,
        hidden_dim: int = 256,
        lr: float = 3e-4,
        gamma: float = 0.99,
        gae_lambda: float = 0.95,
        clip_epsilon: float = 0.2,
        entropy_coeff: float = 0.01,
        value_coeff: float = 0.5,
        max_grad_norm: float = 0.5,
        ppo_epochs: int = 10,
        mini_batch_size: int = 64,
        rollout_length: int = 2048,
    ):
        self.state_dim = state_dim
        self.action_dim = action_dim
        self.gamma = gamma
        self.gae_lambda = gae_lambda
        self.clip_epsilon = clip_epsilon
        self.entropy_coeff = entropy_coeff
        self.value_coeff = value_coeff
        self.max_grad_norm = max_grad_norm
        self.ppo_epochs = ppo_epochs
        self.mini_batch_size = mini_batch_size
        self.rollout_length = rollout_length

        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

        # Network
        self.policy = ActorCritic(state_dim, action_dim, hidden_dim).to(self.device)
        self.optimizer = optim.Adam(self.policy.parameters(), lr=lr, eps=1e-5)

        # Buffer
        self.buffer = RolloutBuffer()

        # Metrics
        self.episode_rewards: List[float] = []
        self.train_losses: List[float] = []
        self.total_steps = 0

    def select_action(self, state: np.ndarray, deterministic: bool = False) -> Tuple[np.ndarray, float, float]:
        state_t = torch.FloatTensor(state).unsqueeze(0).to(self.device)
        with torch.no_grad():
            action, log_prob, value = self.policy.get_action(state_t, deterministic)
        return (
            action.cpu().numpy()[0],
            log_prob.cpu().item(),
            value.cpu().item(),
        )

    def update(self) -> Dict:
        """PPO update using collected rollout data."""
        # Get last value for GAE
        last_state = self.buffer.states[-1]
        last_state_t = torch.FloatTensor(last_state).unsqueeze(0).to(self.device)
        with torch.no_grad():
            _, _, last_value = self.policy(last_state_t)
        last_value = last_value.cpu().item()

        returns, advantages = self.buffer.compute_returns_and_advantages(
            last_value, self.gamma, self.gae_lambda
        )

        # Normalise advantages
        advantages = (advantages - advantages.mean()) / (advantages.std() + 1e-8)

        # Convert to tensors
        states = torch.FloatTensor(np.array(self.buffer.states)).to(self.device)
        actions = torch.FloatTensor(np.array(self.buffer.actions)).to(self.device)
        old_log_probs = torch.FloatTensor(self.buffer.log_probs).to(self.device)
        returns_t = torch.FloatTensor(returns).to(self.device)
        advantages_t = torch.FloatTensor(advantages).to(self.device)

        n = len(states)
        total_loss = 0.0
        n_updates = 0

        for _ in range(self.ppo_epochs):
            # Mini-batch SGD
            indices = np.random.permutation(n)
            for start in range(0, n, self.mini_batch_size):
                end = start + self.mini_batch_size
                if end > n:
                    break
                batch_idx = indices[start:end]

                b_states = states[batch_idx]
                b_actions = actions[batch_idx]
                b_old_log_probs = old_log_probs[batch_idx]
                b_returns = returns_t[batch_idx]
                b_advantages = advantages_t[batch_idx]

                # Evaluate current policy
                new_log_probs, values, entropy = self.policy.evaluate(b_states, b_actions)
                values = values.squeeze(-1)

                # PPO clipped surrogate loss
                ratio = torch.exp(new_log_probs - b_old_log_probs)
                surr1 = ratio * b_advantages
                surr2 = torch.clamp(ratio, 1 - self.clip_epsilon, 1 + self.clip_epsilon) * b_advantages
                policy_loss = -torch.min(surr1, surr2).mean()

                # Value loss
                value_loss = nn.functional.mse_loss(values, b_returns)

                # Entropy bonus
                entropy_loss = -entropy.mean()

                # Total loss
                loss = policy_loss + self.value_coeff * value_loss + self.entropy_coeff * entropy_loss

                self.optimizer.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(self.policy.parameters(), self.max_grad_norm)
                self.optimizer.step()

                total_loss += loss.item()
                n_updates += 1

        self.buffer.clear()
        avg_loss = total_loss / max(n_updates, 1)
        self.train_losses.append(avg_loss)

        return {
            'loss': avg_loss,
            'policy_loss': policy_loss.item(),
            'value_loss': value_loss.item(),
            'entropy': -entropy_loss.item(),
        }

    # ──────────── Training Loop ──────────────

    def train(self, env, n_episodes: int = 500, max_steps: int = 2000,
              eval_every: int = 50, verbose: bool = True) -> Dict:
        """Full PPO training loop with rollout collection."""
        best_reward = -np.inf
        metrics = {
            'episode_rewards': [],
            'episode_trades': [],
            'episode_sharpe': [],
            'losses': [],
        }

        state, info = env.reset()
        episode_reward = 0.0
        episode_count = 0

        while episode_count < n_episodes:
            # Collect rollout
            for _ in range(self.rollout_length):
                action, log_prob, value = self.select_action(state)
                next_state, reward, terminated, truncated, info = env.step(action)
                done = terminated or truncated

                self.buffer.store(state, action, reward, value, log_prob, float(done))
                self.total_steps += 1
                episode_reward += reward
                state = next_state

                if done:
                    ep_metrics = env.get_episode_metrics()
                    metrics['episode_rewards'].append(episode_reward)
                    metrics['episode_trades'].append(ep_metrics['total_trades'])
                    metrics['episode_sharpe'].append(ep_metrics['sharpe'])
                    self.episode_rewards.append(episode_reward)

                    episode_count += 1

                    if verbose and episode_count % eval_every == 0:
                        avg_r = np.mean(metrics['episode_rewards'][-eval_every:])
                        avg_t = np.mean(metrics['episode_trades'][-eval_every:])
                        avg_s = np.mean(metrics['episode_sharpe'][-eval_every:])
                        logger.info(
                            f"[PPO] Ep {episode_count}/{n_episodes} | "
                            f"Reward={avg_r:.2f} | Trades={avg_t:.1f} | "
                            f"Sharpe={avg_s:.2f} | Steps={self.total_steps}"
                        )
                        if avg_r > best_reward:
                            best_reward = avg_r
                            self.save("ppo_best")

                    episode_reward = 0.0
                    state, info = env.reset()

                    if episode_count >= n_episodes:
                        break

            # PPO update
            if len(self.buffer) >= self.mini_batch_size:
                update_info = self.update()
                metrics['losses'].append(update_info['loss'])

        self.save("ppo_final")
        return metrics

    def predict(self, state: np.ndarray) -> Tuple[np.ndarray, float]:
        """Get deterministic action for inference."""
        action, _, value = self.select_action(state, deterministic=True)
        return action, value

    # ──────────── Persistence ──────────────

    def save(self, name: str = "ppo_agent"):
        os.makedirs(MODELS_DIR, exist_ok=True)
        path = os.path.join(MODELS_DIR, f"{name}.pt")
        torch.save({
            'policy': self.policy.state_dict(),
            'optimizer': self.optimizer.state_dict(),
            'total_steps': self.total_steps,
            'state_dim': self.state_dim,
            'action_dim': self.action_dim,
        }, path)
        logger.info(f"[PPO] Saved to {path}")

    def load(self, name: str = "ppo_agent"):
        path = os.path.join(MODELS_DIR, f"{name}.pt")
        if not os.path.exists(path):
            logger.warning(f"[PPO] No saved model at {path}")
            return False
        checkpoint = torch.load(path, map_location=self.device, weights_only=False)
        self.policy.load_state_dict(checkpoint['policy'])
        self.optimizer.load_state_dict(checkpoint['optimizer'])
        self.total_steps = checkpoint.get('total_steps', 0)
        logger.info(f"[PPO] Loaded from {path}")
        return True

    def get_stats(self) -> Dict:
        return {
            'type': 'PPO_Continuous',
            'total_steps': self.total_steps,
            'episodes_trained': len(self.episode_rewards),
            'avg_loss': round(np.mean(self.train_losses[-100:]), 6) if self.train_losses else 0,
            'avg_reward_last_50': round(np.mean(self.episode_rewards[-50:]), 3) if self.episode_rewards else 0,
        }
