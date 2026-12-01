"""M9.2 — ATPI per-bar feature matrix + temporal sequence tensors (directive §7/§8).

The per-bar feature set unions deterministic geometry (M9.1) with the existing look-ahead-free
entry features; sequences are trailing windows ending at the decision bar (never future bars).
"""
from __future__ import annotations

import numpy as np

from cengine.alpha.temporal.sequences import (
    ATPI_FEATURE_NAMES,
    ATPI_FEATURE_VERSION,
    atpi_bar_features,
    build_sequences,
)


def _series(n=200, seed=0):
    rng = np.random.default_rng(seed)
    c = 100 + np.cumsum(rng.normal(0, 0.1, n))
    o = c + rng.normal(0, 0.02, n)
    h = np.maximum(o, c) + np.abs(rng.normal(0, 0.05, n))
    low = np.minimum(o, c) - np.abs(rng.normal(0, 0.05, n))
    v = np.abs(rng.normal(1e5, 1e4, n))
    return {"o": o, "h": h, "l": low, "c": c, "v": v,
            "ts": np.arange(n, dtype=np.int64) * 60_000_000_000}


def test_feature_version_and_names():
    assert isinstance(ATPI_FEATURE_VERSION, str) and ATPI_FEATURE_VERSION
    assert len(ATPI_FEATURE_NAMES) >= 15
    assert len(set(ATPI_FEATURE_NAMES)) == len(ATPI_FEATURE_NAMES)   # unique


def test_bar_features_shape_and_finite_after_warmup():
    b = _series(200)
    names, X = atpi_bar_features(b)
    assert names == ATPI_FEATURE_NAMES
    assert X.shape == (200, len(ATPI_FEATURE_NAMES))
    # late rows are finite (warmup consumed)
    assert np.all(np.isfinite(X[150]))


def test_build_sequences_shapes_and_content():
    feat = np.arange(10 * 3, dtype=float).reshape(10, 3)
    seq, end_idx, valid = build_sequences(feat, window=4)
    assert seq.shape == (7, 4, 3)         # N - window + 1
    assert end_idx[0] == 3 and end_idx[-1] == 9
    # first sequence is rows 0..3, last is rows 6..9
    assert np.array_equal(seq[0], feat[0:4])
    assert np.array_equal(seq[-1], feat[6:10])
    assert valid.all()


def test_build_sequences_validity_with_nan():
    feat = np.ones((8, 2), dtype=float)
    feat[5, 0] = np.nan               # a NaN taints any window containing row 5
    seq, end_idx, valid = build_sequences(feat, window=3)
    # windows ending at 5,6,7 include row 5 -> invalid; others valid
    inval = {int(end_idx[i]) for i in range(len(end_idx)) if not valid[i]}
    assert inval == {5, 6, 7}


def test_build_sequences_only_uses_past_and_current():
    # the window ending at index e must be exactly feat[e-w+1 : e+1] (no future rows)
    feat = np.arange(20).reshape(20, 1).astype(float)
    seq, end_idx, valid = build_sequences(feat, window=5, end_indices=[10, 15])
    assert np.array_equal(end_idx, np.array([10, 15]))
    assert np.array_equal(seq[0, :, 0], np.arange(6, 11))     # rows 6..10
    assert np.array_equal(seq[1, :, 0], np.arange(11, 16))    # rows 11..15
