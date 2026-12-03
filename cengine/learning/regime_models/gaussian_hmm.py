"""Numerically stable multivariate Gaussian Hidden Markov Model (CASPI.3 / directive §6).

Log-space forward-backward, Baum-Welch (EM), Viterbi decoding, causal filtering and one-step
prediction, log-likelihood, covariance regularization, multiple initialization seeds,
convergence diagnostics, and persistence.

Causality: :meth:`filter` and :meth:`predict_next_state` are causal (use information through
the current step only) and are the intended prospective features. :meth:`forward_backward`
(smoothed) and :meth:`decode` (full-sequence Viterbi) use the whole sequence and are
research/diagnostic only — never use them as live features.

Hidden states are STATISTICAL: this class does not assign economic meaning. State count and
interpretation must be established by empirical validation downstream.
"""

from __future__ import annotations

from typing import Any, Optional

import numpy as np
from scipy.special import logsumexp

_LOG_FLOOR = 1e-300


def _mvn_logpdf(X: np.ndarray, mean: np.ndarray, cov: np.ndarray) -> np.ndarray:
    """Multivariate-normal log-density for each row of X (Cholesky; cov assumed PD)."""
    d = mean.shape[0]
    chol = np.linalg.cholesky(cov)
    diff = (X - mean).T                      # (d, T)
    sol = np.linalg.solve(chol, diff)        # (d, T)
    maha = np.sum(sol * sol, axis=0)         # (T,)
    logdet = 2.0 * np.sum(np.log(np.diag(chol)))
    return -0.5 * (d * np.log(2.0 * np.pi) + logdet + maha)


class GaussianHMM:
    def __init__(self, n_states: int, n_features: int, *,
                 covariance_regularization: float = 1e-6, seed: Optional[int] = None) -> None:
        if int(n_states) < 1 or int(n_features) < 1:
            raise ValueError("n_states and n_features must be >= 1")
        self.n_states = int(n_states)
        self.n_features = int(n_features)
        self._reg = float(covariance_regularization)
        self._seed = seed
        self.startprob_ = np.full(self.n_states, 1.0 / self.n_states)
        self.transmat_ = np.full((self.n_states, self.n_states), 1.0 / self.n_states)
        self.means_ = np.zeros((self.n_states, self.n_features))
        self.covars_ = np.stack([np.eye(self.n_features) for _ in range(self.n_states)])

    # -- helpers -------------------------------------------------------------
    def _check_X(self, X: np.ndarray) -> np.ndarray:
        X = np.asarray(X, dtype=float)
        if X.ndim != 2 or X.shape[1] != self.n_features:
            raise ValueError(f"X must be (T,{self.n_features}); got {X.shape}")
        return X

    def _log_emission(self, X: np.ndarray) -> np.ndarray:
        out = np.empty((X.shape[0], self.n_states))
        for k in range(self.n_states):
            out[:, k] = _mvn_logpdf(X, self.means_[k], self.covars_[k])
        return out

    def _forward(self, log_e: np.ndarray) -> tuple[np.ndarray, float]:
        T = log_e.shape[0]
        log_pi = np.log(self.startprob_ + _LOG_FLOOR)
        log_A = np.log(self.transmat_ + _LOG_FLOOR)
        log_alpha = np.empty((T, self.n_states))
        log_alpha[0] = log_pi + log_e[0]
        for t in range(1, T):
            log_alpha[t] = logsumexp(log_alpha[t - 1][:, None] + log_A, axis=0) + log_e[t]
        return log_alpha, float(logsumexp(log_alpha[-1]))

    def _backward(self, log_e: np.ndarray) -> np.ndarray:
        T = log_e.shape[0]
        log_A = np.log(self.transmat_ + _LOG_FLOOR)
        log_beta = np.zeros((T, self.n_states))
        for t in range(T - 2, -1, -1):
            log_beta[t] = logsumexp(log_A + (log_e[t + 1] + log_beta[t + 1])[None, :], axis=1)
        return log_beta

    # -- inference -----------------------------------------------------------
    def score(self, X: np.ndarray) -> float:
        X = self._check_X(X)
        return self._forward(self._log_emission(X))[1]

    def filter(self, X: np.ndarray) -> np.ndarray:
        """Causal filtered posteriors P(z_t | x_1..t), shape (T, K)."""
        X = self._check_X(X)
        log_alpha, _ = self._forward(self._log_emission(X))
        return np.exp(log_alpha - logsumexp(log_alpha, axis=1, keepdims=True))

    def predict_next_state(self, X: np.ndarray) -> np.ndarray:
        """Predictive next-state distribution P(z_{T+1} | x_1..T), shape (K,)."""
        return self.filter(X)[-1] @ self.transmat_

    def forward_backward(self, X: np.ndarray) -> np.ndarray:
        """Smoothed posteriors P(z_t | x_1..T) — RESEARCH ONLY (uses the full sequence)."""
        X = self._check_X(X)
        log_e = self._log_emission(X)
        log_alpha, _ = self._forward(log_e)
        log_beta = self._backward(log_e)
        log_g = log_alpha + log_beta
        return np.exp(log_g - logsumexp(log_g, axis=1, keepdims=True))

    def decode(self, X: np.ndarray) -> tuple[np.ndarray, float]:
        """Viterbi most-probable path — RESEARCH/diagnostic (full-sequence)."""
        X = self._check_X(X)
        log_e = self._log_emission(X)
        T = X.shape[0]
        log_pi = np.log(self.startprob_ + _LOG_FLOOR)
        log_A = np.log(self.transmat_ + _LOG_FLOOR)
        delta = np.empty((T, self.n_states))
        psi = np.zeros((T, self.n_states), dtype=int)
        delta[0] = log_pi + log_e[0]
        for t in range(1, T):
            seq = delta[t - 1][:, None] + log_A      # (K_from, K_to)
            psi[t] = np.argmax(seq, axis=0)
            delta[t] = seq[psi[t], np.arange(self.n_states)] + log_e[t]
        path = np.empty(T, dtype=int)
        path[-1] = int(np.argmax(delta[-1]))
        logprob = float(delta[-1, path[-1]])
        for t in range(T - 2, -1, -1):
            path[t] = psi[t + 1, path[t + 1]]
        return path, logprob

    # -- training ------------------------------------------------------------
    def fit(self, X: np.ndarray, *, n_iter: int = 100, tol: float = 1e-4,
            n_init: int = 1) -> dict[str, Any]:
        X = self._check_X(X)
        best: Optional[dict] = None
        for init in range(max(1, n_init)):
            lls, converged = self._fit_once(X, n_iter, tol, init)
            params = self._get_params()
            if best is None or lls[-1] > best["ll"]:
                best = {"params": params, "ll": lls[-1], "lls": lls, "converged": converged}
        self._set_params(best["params"])
        self.fit_info_ = {"log_likelihoods": best["lls"], "converged": best["converged"],
                          "n_iter": len(best["lls"])}
        return self

    def _init_params(self, X: np.ndarray, seed_offset: int) -> None:
        rng = np.random.default_rng(None if self._seed is None else self._seed + seed_offset)
        idx = rng.choice(X.shape[0], size=self.n_states, replace=False)
        self.means_ = X[idx].copy()
        base_cov = np.cov(X, rowvar=False)
        if base_cov.ndim == 0:
            base_cov = np.array([[float(base_cov)]])
        base_cov = base_cov + self._reg * np.eye(self.n_features)
        self.covars_ = np.stack([base_cov.copy() for _ in range(self.n_states)])
        self.startprob_ = np.full(self.n_states, 1.0 / self.n_states)
        self.transmat_ = np.full((self.n_states, self.n_states), 1.0 / self.n_states)

    def _fit_once(self, X: np.ndarray, n_iter: int, tol: float, seed_offset: int):
        self._init_params(X, seed_offset)
        T = X.shape[0]
        lls: list[float] = []
        converged = False
        for it in range(max(1, n_iter)):
            log_e = self._log_emission(X)
            log_alpha, loglik = self._forward(log_e)
            log_beta = self._backward(log_e)
            log_g = log_alpha + log_beta
            log_g -= logsumexp(log_g, axis=1, keepdims=True)
            gamma = np.exp(log_g)
            lls.append(float(loglik))
            if it > 0 and abs(lls[-1] - lls[-2]) < tol:
                converged = True
                break
            # E-step: expected transition counts (log-space)
            log_A = np.log(self.transmat_ + _LOG_FLOOR)
            log_xi = np.full((self.n_states, self.n_states), -np.inf)
            for t in range(T - 1):
                m = (log_alpha[t][:, None] + log_A
                     + (log_e[t + 1] + log_beta[t + 1])[None, :] - loglik)
                log_xi = np.logaddexp(log_xi, m)
            # M-step
            self.startprob_ = gamma[0] / gamma[0].sum()
            xi = np.exp(log_xi)
            self.transmat_ = xi / xi.sum(axis=1, keepdims=True)
            nk = gamma.sum(axis=0) + _LOG_FLOOR
            for k in range(self.n_states):
                self.means_[k] = (gamma[:, k:k + 1] * X).sum(axis=0) / nk[k]
                diff = X - self.means_[k]
                self.covars_[k] = (gamma[:, k:k + 1] * diff).T @ diff / nk[k] \
                    + self._reg * np.eye(self.n_features)
        return lls, converged

    # -- persistence ---------------------------------------------------------
    def _get_params(self) -> dict:
        return {"startprob": self.startprob_.copy(), "transmat": self.transmat_.copy(),
                "means": self.means_.copy(), "covars": self.covars_.copy()}

    def _set_params(self, p: dict) -> None:
        self.startprob_, self.transmat_ = p["startprob"], p["transmat"]
        self.means_, self.covars_ = p["means"], p["covars"]

    def to_dict(self) -> dict:
        return {
            "n_states": self.n_states, "n_features": self.n_features,
            "covariance_regularization": self._reg, "seed": self._seed,
            "startprob": self.startprob_.tolist(), "transmat": self.transmat_.tolist(),
            "means": self.means_.tolist(), "covars": self.covars_.tolist(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "GaussianHMM":
        hmm = cls(d["n_states"], d["n_features"],
                  covariance_regularization=d.get("covariance_regularization", 1e-6),
                  seed=d.get("seed"))
        hmm.startprob_ = np.asarray(d["startprob"], dtype=float)
        hmm.transmat_ = np.asarray(d["transmat"], dtype=float)
        hmm.means_ = np.asarray(d["means"], dtype=float)
        hmm.covars_ = np.asarray(d["covars"], dtype=float)
        return hmm
