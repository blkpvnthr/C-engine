"""§5 — functional distributional-RL training harness (QR-DQN) with correctness verification.

Formulation choice (NOT an indiscriminate QR-DQN+TQC mix): the live algorithm is a hybrid dueling
**DDQN** (discrete action selection) + **SAC** (continuous parameters conditioned on the discrete
action). The distribution that drives *trade selection* and *tail-risk* decisions is the discrete
action-value distribution, so the primary distributional component is **QR-DQN on the DDQN value head**
(dist_model.QRDDQN). The SAC continuous critic can *optionally* be made distributional via the
complementary TQC quantile critic (dist_model.QuantileCritic) in the gated training phase; the two are
on different heads (discrete value vs continuous critic), not redundant.

This module is the functional trainer + a controlled correctness experiment on a deterministic synthetic
MDP with a KNOWN return distribution, verifying: quantile-Huber convergence, quantile calibration,
CVaR estimation, target-network updates, replay, and exact checkpoint/resume. Training on real market
data remains GATED; the existing scalar policy is the untouched control. Default-disabled in execution.
"""
from __future__ import annotations
import copy
import numpy as np
import torch
from torch import nn

from dist_model import quantile_huber


class QRMlp(nn.Module):
    """Small quantile Q-network (K atoms per action) for controlled verification."""

    def __init__(self, obs_dim, n_actions, k=51, w=64):
        super().__init__()
        self.n_actions = n_actions
        self.k = k
        self.net = nn.Sequential(nn.Linear(obs_dim, w), nn.ReLU(), nn.Linear(w, w), nn.ReLU(),
                                 nn.Linear(w, n_actions * k))
        taus = (torch.arange(k, dtype=torch.float32) + 0.5) / k
        self.register_buffer("taus", taus)

    def forward(self, obs):
        return self.net(obs).view(-1, self.n_actions, self.k)

    def q_scalar(self, obs):
        return self.forward(obs).mean(-1)


class SyntheticReturnMDP:
    """One-step bandit: each of `n_actions` arms returns Normal(mu_a, sigma_a). The optimal action by
    expectation vs by CVaR can differ — the test for risk-sensitive selection."""

    def __init__(self, mus, sigmas, seed=0):
        self.mus = np.asarray(mus, float)
        self.sigmas = np.asarray(sigmas, float)
        self.n = len(mus)
        self.rng = np.random.default_rng(seed)

    def obs(self):
        return np.ones(1, dtype=np.float32)  # single constant state (pure bandit)

    def reward(self, a):
        return float(self.rng.normal(self.mus[a], self.sigmas[a]))

    def true_quantiles(self, a, taus):
        from scipy.stats import norm
        return self.mus[a] + self.sigmas[a] * norm.ppf(taus)

    def true_cvar(self, a, alpha):
        from scipy.stats import norm
        # CVaR of the lower tail of a Normal: mu - sigma * phi(z_alpha)/alpha
        z = norm.ppf(alpha)
        return self.mus[a] - self.sigmas[a] * norm.pdf(z) / alpha


def cvar_from_atoms(atoms, alpha):
    a = np.sort(np.asarray(atoms, float))
    m = max(1, int(np.ceil(alpha * len(a))))
    return float(a[:m].mean())


class DistTrainer:
    """QR-DQN trainer with target network, replay, telemetry and exact checkpoint/resume."""

    def __init__(self, net, lr=1e-3, gamma=1.0, target_every=200, buffer=5000, batch=128, seed=0,
                 kappa=1.0):
        self.net = net
        self.target = copy.deepcopy(net).eval()
        self.opt = torch.optim.Adam(net.parameters(), lr=lr)
        self.gamma = gamma
        self.target_every = target_every
        self.batch = batch
        self.kappa = kappa
        self.rng = np.random.default_rng(seed)
        self.buf = []
        self.cap = buffer
        self.step = 0
        self.loss_history = []

    def add(self, obs, a, r, done, nobs):
        if len(self.buf) >= self.cap:
            self.buf.pop(0)
        self.buf.append((obs, a, r, float(done), nobs))

    def update(self):
        if len(self.buf) < self.batch:
            return None
        idx = self.rng.choice(len(self.buf), self.batch, replace=False)
        obs = torch.tensor(np.stack([self.buf[i][0] for i in idx]))
        a = torch.tensor(np.array([self.buf[i][1] for i in idx]), dtype=torch.long)
        r = torch.tensor(np.array([self.buf[i][2] for i in idx]), dtype=torch.float32)
        done = torch.tensor(np.array([self.buf[i][3] for i in idx]), dtype=torch.float32)
        nobs = torch.tensor(np.stack([self.buf[i][4] for i in idx]))
        with torch.no_grad():
            # distributional double-Q target
            na = self.net(nobs).mean(-1).argmax(1)
            nz = self.target(nobs)[torch.arange(self.batch), na]       # (B,K)
            target = r[:, None] + self.gamma * (1 - done)[:, None] * nz  # (B,K)
        z = self.net(obs)[torch.arange(self.batch), a]                  # (B,K)
        loss = quantile_huber(z, target, self.net.taus, self.kappa)
        self.opt.zero_grad(); loss.backward(); self.opt.step()
        self.step += 1
        if self.step % self.target_every == 0:
            self.target.load_state_dict(self.net.state_dict())
        self.loss_history.append(float(loss.item()))
        return float(loss.item())

    def state_dict(self):
        # copy mutable containers so later add()/update() cannot retroactively alter the snapshot
        return dict(net=copy.deepcopy(self.net.state_dict()), target=copy.deepcopy(self.target.state_dict()),
                    opt=copy.deepcopy(self.opt.state_dict()), step=self.step,
                    rng=copy.deepcopy(self.rng.bit_generator.state),
                    torch_rng=torch.get_rng_state().clone(), buf=list(self.buf),
                    loss_history=list(self.loss_history))

    def load_state_dict(self, z):
        self.net.load_state_dict(z["net"]); self.target.load_state_dict(z["target"])
        self.opt.load_state_dict(z["opt"]); self.step = z["step"]
        self.rng.bit_generator.state = z["rng"]; torch.set_rng_state(z["torch_rng"])
        self.buf = list(z["buf"]); self.loss_history = list(z["loss_history"])


def train_bandit(mdp, k=51, steps=4000, seed=0, lr=1e-3):
    """Controlled QR-DQN training on the synthetic bandit. Returns (trainer, net)."""
    torch.manual_seed(seed)
    net = QRMlp(obs_dim=1, n_actions=mdp.n, k=k)
    tr = DistTrainer(net, lr=lr, gamma=1.0, target_every=200, seed=seed)
    rng = np.random.default_rng(seed + 1)
    for _ in range(steps):
        o = mdp.obs()
        a = int(rng.integers(mdp.n))                     # uniform exploration (bandit)
        r = mdp.reward(a)
        tr.add(o, a, r, True, mdp.obs())
        tr.update()
    return tr, net
