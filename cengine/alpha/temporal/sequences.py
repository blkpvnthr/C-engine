"""ATPI per-bar feature matrix + temporal sequence tensors (M9.2, directive §7/§8).

The per-bar feature vector unions the deterministic candle geometry (M9.1) with the existing
look-ahead-free entry features (``cengine.alpha.features.compute_features``). Every feature uses only
information through the close of its own bar. Sequences are TRAILING windows ending at the decision
bar (indices ``e-window+1 .. e`` inclusive) — a window never contains a future bar, preserving the
point-in-time contract for the temporal encoder.
"""
from __future__ import annotations

import numpy as np

from cengine.alpha.features import compute_features
from cengine.alpha.temporal.geometry import candle_geometry

ATPI_FEATURE_VERSION = "atpi-bar-features-1.0.0"

# geometry (M9.1) + existing entry features (alpha/features.py). All look-ahead-free; NaN during warmup.
_GEOMETRY_COLS = (
    "body_ratio", "upper_wick_ratio", "lower_wick_ratio", "signed_body_ratio",
    "close_location", "wick_asymmetry", "range_rel_atr", "body_rel_atr",
    "opening_gap", "closing_displacement",
)
_ENTRY_COLS = (
    "mom5", "mom_accel", "rel_volume", "disp_sma20", "disp_atr", "bb_width",
    "htf_trend_15", "htf_trend_60", "trend_persist", "dir_separation", "atr_frac",
)
ATPI_FEATURE_NAMES = _GEOMETRY_COLS + _ENTRY_COLS


def atpi_bar_features(bars: dict) -> tuple:
    """Return ``(ATPI_FEATURE_NAMES, X)`` where X is ``[n_bars, n_features]`` (float64, NaN in warmup)."""
    g = candle_geometry(bars)
    f = compute_features(bars)
    n = len(bars["c"])
    cols = []
    for name in ATPI_FEATURE_NAMES:
        src = g if name in _GEOMETRY_COLS else f
        arr = np.asarray(src[name], dtype=np.float64)
        if len(arr) != n:
            arr = np.full(n, np.nan)
        cols.append(arr)
    X = np.column_stack(cols)
    return ATPI_FEATURE_NAMES, X


def build_sequences(feat_matrix: np.ndarray, window: int, end_indices=None) -> tuple:
    """Return ``(seq, end_idx, valid)`` of trailing windows.

    ``seq`` has shape ``[M, window, F]`` where row ``k`` is ``feat_matrix[e-window+1 : e+1]`` for the
    k-th end index ``e``. ``valid[k]`` is True iff that window is entirely finite. With no explicit
    ``end_indices``, every end index from ``window-1 .. n-1`` is used (M = n - window + 1).
    """
    feat = np.asarray(feat_matrix, dtype=np.float64)
    n, F = feat.shape
    if end_indices is None:
        ends = np.arange(window - 1, n, dtype=np.int64)
    else:
        ends = np.asarray([int(e) for e in end_indices], dtype=np.int64)
    M = len(ends)
    seq = np.empty((M, window, F), dtype=np.float64)
    valid = np.zeros(M, dtype=bool)
    for k, e in enumerate(ends):
        s = e - window + 1
        if s < 0 or e >= n:
            seq[k] = np.nan
            continue
        w = feat[s:e + 1]
        seq[k] = w
        valid[k] = bool(np.all(np.isfinite(w)))
    return seq, ends, valid
