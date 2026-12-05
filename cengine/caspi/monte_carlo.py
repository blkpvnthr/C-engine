"""Monte Carlo scenario intelligence (CASPI.5 / directive §8).

Reproducible scenario generation (GBM baseline + historical block bootstrap) and risk
summaries: expected return, quantiles, probability of positive net return, Value at Risk,
Conditional Value at Risk (expected shortfall), path-dependent maximum adverse / favorable
excursion, and a mean standard-error (convergence) estimate.

Reproducibility: all randomness is drawn from a seeded ``numpy`` Generator. Synthetic
scenarios are NOT a substitute for empirical out-of-sample evidence (directive §8).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True, slots=True)
class ScenarioSummary:
    n_paths: int
    horizon: int
    expected_return: float
    std_return: float
    quantiles: dict[str, float]
    prob_positive: float
    var_95: float          # positive loss magnitude at the configured level
    cvar_95: float         # expected shortfall (>= var_95)
    expected_mae: float    # mean maximum adverse excursion (<= 0), as a return
    expected_mfe: float    # mean maximum favorable excursion (>= 0), as a return
    mean_standard_error: float


class MonteCarloEngine:
    def __init__(self, seed: int | None = None) -> None:
        self._seed = seed
        self._rng = np.random.default_rng(seed)

    def _fresh_rng(self) -> np.random.Generator:
        # Deterministic per-engine: reseed so repeated calls on a fresh engine match.
        return np.random.default_rng(self._seed)

    def simulate_gbm(self, s0: float, mu: float, sigma: float, horizon: int,
                     n_paths: int, *, dt: float = 1.0) -> np.ndarray:
        """Geometric Brownian motion paths, shape (n_paths, horizon+1) incl. the s0 column."""
        rng = self._fresh_rng()
        shocks = rng.standard_normal((int(n_paths), int(horizon)))
        drift = (mu - 0.5 * sigma * sigma) * dt
        diffusion = sigma * np.sqrt(dt) * shocks
        log_steps = drift + diffusion
        log_paths = np.cumsum(log_steps, axis=1)
        paths = float(s0) * np.exp(log_paths)
        return np.column_stack([np.full(int(n_paths), float(s0)), paths])

    def block_bootstrap_paths(self, historical_returns: np.ndarray, horizon: int,
                              n_paths: int, *, block_size: int = 5, s0: float = 1.0) -> np.ndarray:
        """Resample overlapping return blocks to build price paths (preserves autocorr)."""
        r = np.asarray(historical_returns, dtype=float)
        if r.ndim != 1 or r.size == 0:
            raise ValueError("historical_returns must be a non-empty 1-D array")
        block_size = max(1, int(block_size))
        n_blocks = int(np.ceil(horizon / block_size))
        max_start = max(1, r.size - block_size + 1)
        rng = self._fresh_rng()
        out = np.empty((int(n_paths), int(horizon) + 1))
        out[:, 0] = float(s0)
        for p in range(int(n_paths)):
            starts = rng.integers(0, max_start, size=n_blocks)
            seq = np.concatenate([r[s:s + block_size] for s in starts])[:horizon]
            out[p, 1:] = float(s0) * np.cumprod(1.0 + seq)
        return out

    def summarize(self, paths: np.ndarray, *, var_level: float = 0.95) -> ScenarioSummary:
        paths = np.asarray(paths, dtype=float)
        s0 = paths[:, 0]
        terminal = paths[:, -1] / s0 - 1.0
        n = terminal.shape[0]
        tail = (1.0 - var_level) * 100.0
        var_threshold = np.percentile(terminal, tail)
        var = -float(var_threshold)
        shortfall = terminal[terminal <= var_threshold]
        cvar = -float(shortfall.mean()) if shortfall.size else var
        path_returns = paths / s0[:, None] - 1.0
        return ScenarioSummary(
            n_paths=int(n),
            horizon=int(paths.shape[1] - 1),
            expected_return=float(terminal.mean()),
            std_return=float(terminal.std(ddof=1)) if n > 1 else 0.0,
            quantiles={
                "p05": float(np.percentile(terminal, 5)),
                "p25": float(np.percentile(terminal, 25)),
                "p50": float(np.percentile(terminal, 50)),
                "p75": float(np.percentile(terminal, 75)),
                "p95": float(np.percentile(terminal, 95)),
            },
            prob_positive=float((terminal > 0).mean()),
            var_95=var,
            cvar_95=cvar,
            expected_mae=float(path_returns.min(axis=1).mean()),
            expected_mfe=float(path_returns.max(axis=1).mean()),
            mean_standard_error=(float(terminal.std(ddof=1) / np.sqrt(n)) if n > 1 else 0.0),
        )
