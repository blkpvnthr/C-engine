"""§14 — behavioral cloning: the first learned trading-policy baseline (engineering verification).

A deterministic, dependency-light multinomial-logistic policy (pure NumPy, fixed init, seeded
full-batch gradient descent) trained to IMITATE the deterministic teacher's masked action choices
from the causal observation vector. Behavioral cloning is an INITIALIZATION mechanism, not proof of
trading skill — the learned policy must later demonstrate independent improvement. It respects the
action mask at prediction time and never proposes a short (the teacher never does, and masked
logits exclude infeasible actions). No economic claim: this verifies the learning MACHINERY on
(currently synthetic) demonstrations while economic training admission remains closed.
"""
from __future__ import annotations

import numpy as np

from .trading_env import ACTIONS

_NA = len(ACTIONS)


def _standardize(x: np.ndarray):
    mu = x.mean(axis=0)
    sd = x.std(axis=0)
    sd[sd == 0] = 1.0
    return mu, sd


class BehavioralCloningPolicy:
    """Masked multinomial-logistic behavioral-cloning policy (deterministic)."""

    def __init__(self, *, lr: float = 0.5, epochs: int = 400, l2: float = 1e-4) -> None:
        self.lr = lr
        self.epochs = epochs
        self.l2 = l2
        self._W: np.ndarray | None = None       # (features+1, n_actions)
        self._mu = None
        self._sd = None
        self.n_features = 0

    def fit(self, demonstrations) -> "BehavioralCloningPolicy":
        X = np.array([d.observation for d in demonstrations], dtype=float)
        y = np.array([d.action for d in demonstrations], dtype=int)
        self.n_features = X.shape[1]
        self._mu, self._sd = _standardize(X)
        Xs = (X - self._mu) / self._sd
        Xb = np.hstack([Xs, np.ones((len(Xs), 1))])      # bias column
        n, f = Xb.shape
        rng = np.random.RandomState(0)                    # deterministic init
        W = rng.normal(0, 0.01, size=(f, _NA))
        Y = np.zeros((n, _NA))
        Y[np.arange(n), y] = 1.0
        for _ in range(self.epochs):
            logits = Xb @ W
            logits -= logits.max(axis=1, keepdims=True)
            p = np.exp(logits)
            p /= p.sum(axis=1, keepdims=True)
            grad = Xb.T @ (p - Y) / n + self.l2 * W
            W -= self.lr * grad
        self._W = W
        return self

    def _logits(self, obs_vec) -> np.ndarray:
        xs = (np.array(obs_vec, dtype=float) - self._mu) / self._sd
        xb = np.hstack([xs, [1.0]])
        return xb @ self._W

    def predict(self, obs_vec, mask=None) -> int:
        """Masked greedy action. ``mask`` = per-ACTIONS bool list; infeasible actions excluded."""
        if self._W is None:
            raise RuntimeError("policy not fitted")
        logits = self._logits(obs_vec).copy()
        if mask is not None:
            for i, ok in enumerate(mask):
                if not ok:
                    logits[i] = -1e30
        return int(np.argmax(logits))

    def accuracy(self, demonstrations) -> float:
        """Fraction of demonstrations whose masked prediction matches the teacher's action."""
        if not demonstrations:
            return 0.0
        correct = sum(1 for d in demonstrations
                      if self.predict(d.observation, d.mask) == d.action)
        return correct / len(demonstrations)

    def mask_compliance(self, demonstrations) -> float:
        """Fraction of predictions that select a feasible (unmasked) action."""
        if not demonstrations:
            return 1.0
        ok = sum(1 for d in demonstrations if d.mask[self.predict(d.observation, d.mask)])
        return ok / len(demonstrations)
