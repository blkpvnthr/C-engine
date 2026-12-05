"""CASPI.3 — Gaussian HMM baseline (directive §6).

Numerically stable (log-space) multivariate Gaussian HMM: forward-backward, Baum-Welch,
Viterbi, causal filtering + prediction, log-likelihood, covariance regularization, seeds,
convergence diagnostics, persistence. State interpretation is NOT hardcoded — states are
statistical. Smoothed/full-sequence outputs are research-only; only causal filtering/
prediction are intended as prospective features.
"""

from __future__ import annotations

import numpy as np
import pytest

from cengine.learning.regime_models.gaussian_hmm import GaussianHMM


def _two_regime_data(seed: int = 7, n: int = 300):
    rng = np.random.default_rng(seed)
    # Two well-separated 2-D regimes with persistence.
    means = [np.array([0.0, 0.0]), np.array([6.0, 6.0])]
    states, obs = [], []
    s = 0
    for _ in range(n):
        s = s if rng.random() < 0.95 else 1 - s  # persistent switching
        states.append(s)
        obs.append(rng.normal(means[s], 0.5))
    return np.array(obs), np.array(states)


def test_fit_converges_and_loglik_is_monotonic():
    X, _ = _two_regime_data()
    hmm = GaussianHMM(n_states=2, n_features=2, seed=0)
    hmm.fit(X, n_iter=50, tol=1e-4)
    info = hmm.fit_info_
    lls = info["log_likelihoods"]
    assert info["converged"] in (True, False)
    # Baum-Welch must never decrease the log-likelihood (allow tiny numerical slack).
    assert all(b >= a - 1e-6 for a, b in zip(lls, lls[1:], strict=False))
    assert np.isfinite(hmm.score(X))


def test_filter_posteriors_are_valid_and_separate_regimes():
    X, states = _two_regime_data()
    hmm = GaussianHMM(n_states=2, n_features=2, seed=0).fit(X, n_iter=50)
    post = hmm.filter(X)
    assert post.shape == (len(X), 2)
    assert np.allclose(post.sum(axis=1), 1.0, atol=1e-8)
    # The filtered MAP state should agree with the true regime up to label-swap.
    pred = post.argmax(axis=1)
    agree = max((pred == states).mean(), (pred == (1 - states)).mean())
    assert agree > 0.9


def test_viterbi_decodes_full_length_path():
    X, states = _two_regime_data()
    hmm = GaussianHMM(n_states=2, n_features=2, seed=0).fit(X, n_iter=50)
    path, logprob = hmm.decode(X)
    assert path.shape == (len(X),) and np.isfinite(logprob)
    agree = max((path == states).mean(), (path == (1 - states)).mean())
    assert agree > 0.9


def test_predict_next_state_is_a_distribution():
    X, _ = _two_regime_data()
    hmm = GaussianHMM(n_states=2, n_features=2, seed=0).fit(X, n_iter=30)
    nxt = hmm.predict_next_state(X)
    assert nxt.shape == (2,) and abs(nxt.sum() - 1.0) < 1e-8 and (nxt >= 0).all()


def test_causal_prefix_invariance():
    """filter(X[:k])[-1] must equal filter(X)[k-1] — causal features never see the future."""
    X, _ = _two_regime_data()
    hmm = GaussianHMM(n_states=2, n_features=2, seed=0).fit(X, n_iter=30)
    full = hmm.filter(X)
    for k in (10, 50, 150):
        prefix_last = hmm.filter(X[:k])[-1]
        assert np.allclose(prefix_last, full[k - 1], atol=1e-8)


def test_persistence_round_trip():
    X, _ = _two_regime_data()
    hmm = GaussianHMM(n_states=2, n_features=2, seed=0).fit(X, n_iter=20)
    restored = GaussianHMM.from_dict(hmm.to_dict())
    assert np.isclose(restored.score(X), hmm.score(X))
    assert np.allclose(restored.transmat_, hmm.transmat_)


def test_determinism_same_seed():
    X, _ = _two_regime_data()
    a = GaussianHMM(n_states=2, n_features=2, seed=42).fit(X, n_iter=20).score(X)
    b = GaussianHMM(n_states=2, n_features=2, seed=42).fit(X, n_iter=20).score(X)
    assert np.isclose(a, b)


def test_covariances_stay_positive_definite():
    X, _ = _two_regime_data()
    hmm = GaussianHMM(n_states=2, n_features=2, seed=0).fit(X, n_iter=50)
    for k in range(hmm.n_states):
        eigvals = np.linalg.eigvalsh(hmm.covars_[k])
        assert (eigvals > 0).all()


def test_rejects_bad_dimensions():
    with pytest.raises(ValueError):
        GaussianHMM(n_states=0, n_features=2)
    hmm = GaussianHMM(n_states=2, n_features=3, seed=0)
    with pytest.raises(ValueError):
        hmm.fit(np.zeros((10, 2)))  # feature-count mismatch
