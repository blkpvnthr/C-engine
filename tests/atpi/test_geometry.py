"""M9.1 — deterministic OHLCV candle geometry (directive §6).

Behavioural + randomized-property tests for cengine.alpha.temporal.geometry. Every feature has a
deterministic definition with explicit behaviour on zero-range / invalid / non-finite / warmup bars.
No external market data; pure math on constructed bars.
"""
from __future__ import annotations

import numpy as np

from cengine.alpha.temporal.geometry import GEOMETRY_VERSION, candle_geometry


def _bars(o, h, low, c, v=None):
    o = np.asarray(o, float); h = np.asarray(h, float)
    low = np.asarray(low, float); c = np.asarray(c, float)
    return {"o": o, "h": h, "l": low, "c": c,
            "v": np.ones_like(o) if v is None else np.asarray(v, float),
            "ts": np.arange(len(o), dtype=np.int64)}


def test_version_present():
    assert isinstance(GEOMETRY_VERSION, str) and GEOMETRY_VERSION


def test_body_wick_range_decomposition():
    # single up bar: o=10 h=12 l=9 c=11  -> body=1, upper=1, lower=1, range=3
    g = candle_geometry(_bars([10], [12], [9], [11]))
    assert g["body"][0] == 1.0
    assert g["upper_wick"][0] == 1.0
    assert g["lower_wick"][0] == 1.0
    assert g["range"][0] == 3.0
    # decomposition identity
    assert g["body"][0] + g["upper_wick"][0] + g["lower_wick"][0] == g["range"][0]


def test_direction_sign():
    g = candle_geometry(_bars([10, 10, 10], [12, 12, 12], [9, 9, 9], [11, 9, 10]))
    assert g["direction"][0] == 1.0    # up
    assert g["direction"][1] == -1.0   # down
    assert g["direction"][2] == 0.0    # o == c (doji body)


def test_close_location_bounds():
    # close at high -> 1.0 ; at low -> 0.0 ; mid -> 0.5
    g = candle_geometry(_bars([10, 10, 10], [12, 12, 12], [9, 9, 9], [12, 9, 10.5]))
    assert g["close_location"][0] == 1.0
    assert g["close_location"][1] == 0.0
    assert abs(g["close_location"][2] - 0.5) < 1e-12


def test_ratios_in_unit_interval():
    g = candle_geometry(_bars([10], [12], [9], [11]))
    for k in ("body_ratio", "upper_wick_ratio", "lower_wick_ratio"):
        assert 0.0 <= g[k][0] <= 1.0
    # ratios sum to 1 for a valid non-zero-range bar
    s = g["body_ratio"][0] + g["upper_wick_ratio"][0] + g["lower_wick_ratio"][0]
    assert abs(s - 1.0) < 1e-12


def test_signed_body_ratio():
    g = candle_geometry(_bars([10, 10], [12, 12], [9, 9], [11, 9]))
    assert g["signed_body_ratio"][0] == g["body_ratio"][0]        # up -> positive
    assert g["signed_body_ratio"][1] == -g["body_ratio"][1]       # down -> negative


def test_zero_range_candle_defined():
    # o=h=l=c=10 : zero range, must be VALID but flagged, with neutral/zero ratios
    g = candle_geometry(_bars([10], [10], [10], [10]))
    assert bool(g["valid"][0]) is True
    assert bool(g["zero_range"][0]) is True
    assert g["range"][0] == 0.0
    assert g["body_ratio"][0] == 0.0
    assert g["upper_wick_ratio"][0] == 0.0
    assert g["lower_wick_ratio"][0] == 0.0
    assert g["close_location"][0] == 0.5          # neutral when undefined
    assert g["wick_asymmetry"][0] == 0.0


def test_invalid_ohlc_marked_invalid():
    # high < low is impossible -> invalid, features NaN
    g = candle_geometry(_bars([10], [8], [9], [8.5]))
    assert bool(g["valid"][0]) is False
    assert np.isnan(g["body_ratio"][0])
    assert np.isnan(g["close_location"][0])


def test_high_below_body_marked_invalid():
    # high (10.5) below close (11) violates OHLC ordering -> invalid
    g = candle_geometry(_bars([10], [10.5], [9], [11]))
    assert bool(g["valid"][0]) is False


def test_nonfinite_marked_invalid():
    g = candle_geometry(_bars([10, np.nan], [12, 12], [9, 9], [11, 11]))
    assert bool(g["valid"][0]) is True
    assert bool(g["valid"][1]) is False
    assert np.isnan(g["body_ratio"][1])


def test_atr_normalized_geometry_and_warmup():
    # constant-range series; after ATR(14) warmup, range_rel_atr ~ 1.0; NaN during warmup
    n = 40
    o = np.full(n, 10.0); h = np.full(n, 11.0); low = np.full(n, 9.0); c = np.full(n, 10.0)
    g = candle_geometry(_bars(o, h, low, c))
    assert np.isnan(g["range_rel_atr"][0])          # warmup
    assert not np.isnan(g["range_rel_atr"][-1])     # available later
    assert g["range_rel_atr"][-1] > 0.0


def test_opening_gap_and_closing_displacement():
    # bar1 prev_close=10 ; bar2 open=10.5 close=10.2 -> gap +5%, disp +2%
    g = candle_geometry(_bars([9.5, 10.5], [10.2, 11.0], [9.4, 10.0], [10.0, 10.2]))
    assert np.isnan(g["opening_gap"][0])            # first bar has no prev close
    assert abs(g["opening_gap"][1] - (10.5 / 10.0 - 1.0)) < 1e-12
    assert abs(g["closing_displacement"][1] - (10.2 / 10.0 - 1.0)) < 1e-12


def test_randomized_properties_hold():
    # randomized valid OHLC: body+wicks==range, ratios in [0,1], close_location in [0,1]
    rng = np.random.default_rng(12345)
    n = 2000
    low = rng.uniform(1.0, 100.0, n)
    rng_span = rng.uniform(0.0, 20.0, n)
    high = low + rng_span
    o = low + rng.uniform(0, 1, n) * rng_span
    c = low + rng.uniform(0, 1, n) * rng_span
    g = candle_geometry(_bars(o, high, low, c))
    valid = g["valid"].astype(bool)
    assert valid.all()
    nz = valid & ~g["zero_range"].astype(bool)
    # decomposition identity
    recon = g["body"] + g["upper_wick"] + g["lower_wick"]
    assert np.allclose(recon[nz], g["range"][nz], atol=1e-9)
    for k in ("body_ratio", "upper_wick_ratio", "lower_wick_ratio", "close_location"):
        assert np.all(g[k][nz] >= -1e-9) and np.all(g[k][nz] <= 1.0 + 1e-9)
    # ratios sum to 1 on non-zero-range bars
    rsum = g["body_ratio"][nz] + g["upper_wick_ratio"][nz] + g["lower_wick_ratio"][nz]
    assert np.allclose(rsum, 1.0, atol=1e-9)


def test_output_arrays_same_length_as_input():
    n = 7
    o = np.full(n, 10.0); h = np.full(n, 11.0); low = np.full(n, 9.0); c = np.full(n, 10.5)
    g = candle_geometry(_bars(o, h, low, c))
    for key, arr in g.items():
        assert len(arr) == n, key
