"""CASPI.5 — Monte Carlo scenario intelligence (directive §8).

Reproducible scenario generation (GBM baseline + historical block bootstrap) with return
quantiles, probability of positive net return, VaR/CVaR, and path-dependent MAE/MFE.
Synthetic scenarios are NOT a substitute for empirical out-of-sample evidence.
"""

from __future__ import annotations

import numpy as np

from cengine.caspi.monte_carlo import MonteCarloEngine


def test_gbm_is_reproducible_with_seed():
    a = MonteCarloEngine(seed=1).simulate_gbm(100.0, 0.0, 0.2, horizon=10, n_paths=500)
    b = MonteCarloEngine(seed=1).simulate_gbm(100.0, 0.0, 0.2, horizon=10, n_paths=500)
    assert np.array_equal(a, b)
    assert a.shape == (500, 11)  # horizon+1 columns incl. s0


def test_gbm_drift_matches_expectation():
    # With per-step drift mu and n steps, E[S_T] ~ s0 * exp(mu * horizon).
    eng = MonteCarloEngine(seed=3)
    paths = eng.simulate_gbm(100.0, 0.01, 0.05, horizon=20, n_paths=20000)
    expected = 100.0 * np.exp(0.01 * 20)
    assert abs(paths[:, -1].mean() - expected) / expected < 0.02


def test_summary_fields_are_consistent():
    eng = MonteCarloEngine(seed=5)
    paths = eng.simulate_gbm(100.0, 0.0, 0.1, horizon=10, n_paths=5000)
    s = eng.summarize(paths, var_level=0.95)
    assert s.n_paths == 5000 and s.horizon == 10
    assert 0.0 <= s.prob_positive <= 1.0
    q = s.quantiles
    assert q["p05"] <= q["p25"] <= q["p50"] <= q["p75"] <= q["p95"]
    assert s.cvar_95 >= s.var_95  # expected shortfall is at least the VaR loss
    assert s.expected_mae <= 0.0 <= s.expected_mfe  # adverse <= 0 <= favorable
    assert s.mean_standard_error > 0.0


def test_var_cvar_match_known_normal():
    # Build degenerate 1-step "paths" whose terminal returns are standard-normal.
    rng = np.random.default_rng(0)
    r = rng.standard_normal(200000)
    paths = np.column_stack([np.ones_like(r), 1.0 + r])  # return = r
    s = MonteCarloEngine(seed=0).summarize(paths, var_level=0.95)
    assert abs(s.var_95 - 1.645) < 0.05       # 95% VaR of N(0,1) ~ 1.645
    assert abs(s.cvar_95 - 2.063) < 0.06      # 95% CVaR of N(0,1) ~ 2.063


def test_block_bootstrap_preserves_mean_and_is_reproducible():
    rng = np.random.default_rng(0)
    hist = rng.normal(0.001, 0.01, size=500)
    eng = MonteCarloEngine(seed=9)
    p1 = eng.block_bootstrap_paths(hist, horizon=20, n_paths=2000, block_size=5)
    eng2 = MonteCarloEngine(seed=9)
    p2 = eng2.block_bootstrap_paths(hist, horizon=20, n_paths=2000, block_size=5)
    assert np.array_equal(p1, p2) and p1.shape == (2000, 21)
    # bootstrap terminal mean return ~ horizon * hist.mean()
    term = p1[:, -1] / p1[:, 0] - 1.0
    assert abs(term.mean() - 20 * hist.mean()) < 0.01


def test_prob_positive_reflects_drift():
    eng = MonteCarloEngine(seed=2)
    up = eng.summarize(eng.simulate_gbm(100.0, 0.02, 0.05, 20, 5000)).prob_positive
    down = eng.summarize(eng.simulate_gbm(100.0, -0.02, 0.05, 20, 5000)).prob_positive
    assert up > 0.8 and down < 0.2
