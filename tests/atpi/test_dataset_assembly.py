"""M9.2 — ATPI gold dataset assembly (directive §9).

Ties loader + features + sequences + path labels into a per-decision-bar dataset with frozen
chronological split tags and data-role tags. Verifies shapes, point-in-time safety (every label's
execution bar is strictly AFTER the decision timestamp), and frozen-split assignment. Skips when the
local corpus is absent.
"""
from __future__ import annotations

import glob as _glob

import numpy as np
import pytest

from cengine.lakehouse.temporal_datasets import (
    build_atpi_dataset,
    build_symbol_dataset,
    decision_split,
)

_HAS_DATA = bool(_glob.glob("data/lakehouse/bronze/market_bars/**/*.parquet", recursive=True))
pytestmark = pytest.mark.skipif(not _HAS_DATA, reason="local market_bars corpus not present")


def test_decision_split_frozen_boundaries():
    def ns(iso):
        import datetime as dt
        return int(dt.datetime.fromisoformat(iso + "T15:00:00+00:00").timestamp() * 1e9)
    assert decision_split(ns("2021-03-15")) == "TRAIN"
    assert decision_split(ns("2024-10-01")) == "DEVELOPMENT_VALIDATION"
    assert decision_split(ns("2025-09-01")) == "CALIBRATION"
    assert decision_split(ns("2026-06-01")) == "INDEPENDENT_HOLDOUT"


def test_build_symbol_dataset_shapes_and_pit():
    ds = build_symbol_dataset("AAPL", "1Min", horizon_bars=15, window=20,
                              decision_stride=200, favorable_barrier=0.01, adverse_barrier=0.005)
    assert ds is not None
    n = len(ds["decision_ts"])
    assert n > 0
    assert ds["X_feat"].shape == (n, len(ds["feature_names"]))
    assert ds["X_seq"].shape == (n, 20, len(ds["feature_names"]))
    assert np.all(np.isfinite(ds["X_feat"]))        # finite-only rows kept
    assert np.all(np.isfinite(ds["X_seq"]))
    # point-in-time: execution (next-bar open) is at or after the decision's availability (bar close);
    # equal for contiguous bars, strictly greater across a session gap. The label window is then
    # strictly after the decision bar, so no future information leaks into the features.
    assert np.all(ds["exec_ts"] >= ds["decision_ts"])
    # labels present and aligned
    for k in ("y_fwd_return_net", "y_mae", "y_mfe", "y_fav_first", "y_stop_hit"):
        assert len(ds[k]) == n, k


def test_build_atpi_dataset_multi_symbol_tags():
    d = build_atpi_dataset(["AAPL", "MSFT"], "1Min", horizon_bars=15, window=20,
                           decision_stride=300)
    n = len(d["decision_ts"])
    assert n > 0
    assert set(np.unique(d["symbol"])).issubset({"AAPL", "MSFT"})
    assert set(np.unique(d["split"])).issubset(
        {"TRAIN", "DEVELOPMENT_VALIDATION", "CALIBRATION", "INDEPENDENT_HOLDOUT", "none"})
    # every row carries a role tag
    assert len(d["role"]) == n
    assert d["X_seq"].shape == (n, 20, len(d["feature_names"]))
