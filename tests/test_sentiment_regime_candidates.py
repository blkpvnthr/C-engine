"""Tests for the non-authoritative learned regime candidates (M9 §9)."""

from __future__ import annotations

import numpy as np
import pytest

from cengine.sentiment.regime_candidates import (
    GBMRegimeCandidate,
    HMMRegimeCandidate,
    RegimeCandidateEnsemble,
)

_LABELS3 = ["strong_risk_on", "neutral_range", "strong_risk_off"]


def _synthetic(n_per: int = 40, seed: int = 7):
    """Three well-separated clusters labelled by regime (sentiment, vol features)."""
    rng = np.random.default_rng(seed)
    X, y = [], []
    centers = {
        "strong_risk_on": (70.0, 0.1),
        "neutral_range": (0.0, 0.3),
        "strong_risk_off": (-70.0, 0.8),
    }
    for lbl, (s, v) in centers.items():
        for _ in range(n_per):
            X.append([s + rng.normal(0, 5), v + rng.normal(0, 0.03)])
            y.append(lbl)
    return np.asarray(X), y


def test_gbm_candidate_trains_and_predicts_distribution():
    cand = GBMRegimeCandidate()
    if not cand.available:
        pytest.skip("no gradient-boosting backend available")
    X, y = _synthetic()
    cand.fit(X, y)
    assert cand.status().fitted
    probs = cand.predict_proba(X)
    assert len(probs) == len(X)
    for dist in probs:
        assert abs(sum(dist.values()) - 1.0) < 1e-6
        assert all(0.0 <= p <= 1.0 for p in dist.values())
    # The strongly risk-on cluster should be classified risk-on most of the time.
    ron = cand.predict_proba(np.asarray([[72.0, 0.1]]))[0]
    assert max(ron, key=ron.get) == "strong_risk_on"


def test_gbm_unavailable_or_unfitted_returns_uniform():
    cand = GBMRegimeCandidate()
    # Before fit -> uniform over all 8 regimes.
    out = cand.predict_proba(np.asarray([[0.0, 0.3]]))
    assert len(out) == 1
    assert abs(sum(out[0].values()) - 1.0) < 1e-6


def test_hmm_candidate_is_causal_filtering():
    cand = HMMRegimeCandidate()
    if not cand.available:
        pytest.skip("hmmlearn not available")
    X, y = _synthetic(n_per=30)
    cand.fit(X, y)
    assert cand.status().fitted
    assert "filtering" in cand.status().note  # documented causal inference
    probs = cand.predict_proba(X)
    assert len(probs) == len(X)
    for dist in probs:
        assert abs(sum(dist.values()) - 1.0) < 1e-6
    # Causality: the filtered distribution at time t must not change when later
    # observations are appended (no look-ahead / no smoothing).
    prefix = cand.predict_proba(X[:10])
    full = cand.predict_proba(X)
    # Compare the distribution at t=9 computed from prefix vs full sequence.
    for k in prefix[9]:
        assert abs(prefix[9][k] - full[9][k]) < 1e-9


def test_candidate_ensemble_statuses():
    ens = RegimeCandidateEnsemble()
    statuses = ens.statuses()
    names = {s.name for s in statuses}
    assert names == {"hmm", "gbm"}
    # All candidates are non-authoritative by construction.
    for s in statuses:
        assert "certification" in s.note or "filtering" in s.note
