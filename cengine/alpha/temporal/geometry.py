"""Deterministic OHLCV candle geometry (M9.1, directive §6).

Pure, vectorized, look-ahead-free geometry on a single bar series. Every feature has a written
definition, a valid domain and explicit behaviour on degenerate bars. This is the deterministic
CPU reference; a Metal kernel (if later added) must match it bit-for-bit on the integer path and
within tolerance on the float path (parity template: ``cengine/metal_validation.py``).

Definitions (per bar ``t``; all intrabar, no future information):

    range   = high - low
    body    = |close - open|
    upper_wick = high - max(open, close)
    lower_wick = min(open, close) - low
    direction  = sign(close - open)            in {-1, 0, +1}

    body_ratio        = body / range                 (0 if range == 0)
    upper_wick_ratio  = upper_wick / range           (0 if range == 0)
    lower_wick_ratio  = lower_wick / range           (0 if range == 0)
    signed_body_ratio = direction * body_ratio
    close_location    = (close - low) / range        (0.5 if range == 0)   # 0=at low, 1=at high
    wick_asymmetry    = (upper_wick - lower_wick) / range   (0 if range == 0)
    range_rel_atr     = range / ATR(14)              (NaN until ATR warm / ATR<=0)
    body_rel_atr      = body  / ATR(14)
    opening_gap          = open  / prev_close - 1    (NaN for first bar / prev_close<=0)
    closing_displacement = close / prev_close - 1

For a valid, non-zero-range bar the decomposition identity holds exactly:
    body + upper_wick + lower_wick == range  and  body_ratio + upper_wick_ratio + lower_wick_ratio == 1.

Validity:
    finite_ok = open, high, low, close all finite
    ohlc_ok   = high >= open, high >= close, low <= open, low <= close, high >= low
    valid     = finite_ok and ohlc_ok           (invalid -> all float features NaN)
    zero_range = valid and range == 0           (flagged; ratios defined as above)
"""
from __future__ import annotations

import numpy as np

GEOMETRY_VERSION = "atpi-geometry-1.0.0"
_ATR_WIN = 14


def _rolling_mean(x: np.ndarray, win: int) -> np.ndarray:
    """Trailing mean of the previous ``win`` values (excludes the current bar), NaN during warmup.

    Matches ``cengine.alpha.features._rolling_mean`` semantics so ATR aligns across the codebase.
    """
    cs = np.cumsum(np.insert(x, 0, 0.0))
    out = np.full(len(x), np.nan)
    if len(x) > win:
        out[win:] = (cs[win:-1] - cs[: -win - 1]) / win
    return out


def _atr14(h: np.ndarray, low: np.ndarray, c: np.ndarray) -> np.ndarray:
    prev_c = np.concatenate(([c[0]], c[:-1]))
    tr = np.maximum(h - low, np.maximum(np.abs(h - prev_c), np.abs(low - prev_c)))
    return _rolling_mean(tr, _ATR_WIN)


def candle_geometry(bars: dict) -> dict:
    """Return per-bar geometry feature arrays + validity masks. See module docstring for definitions."""
    o = np.asarray(bars["o"], dtype=np.float64)
    h = np.asarray(bars["h"], dtype=np.float64)
    low = np.asarray(bars["l"], dtype=np.float64)
    c = np.asarray(bars["c"], dtype=np.float64)
    n = len(c)

    finite_ok = np.isfinite(o) & np.isfinite(h) & np.isfinite(low) & np.isfinite(c)
    # Evaluate ordering only where finite (NaN comparisons are False anyway, but guard explicitly).
    with np.errstate(invalid="ignore"):
        ohlc_ok = (h >= o) & (h >= c) & (low <= o) & (low <= c) & (h >= low)
    valid = finite_ok & ohlc_ok

    rng = np.where(valid, h - low, np.nan)
    body = np.where(valid, np.abs(c - o), np.nan)
    upper = np.where(valid, h - np.maximum(o, c), np.nan)
    lower = np.where(valid, np.minimum(o, c) - low, np.nan)
    with np.errstate(invalid="ignore"):
        direction = np.where(valid, np.sign(c - o), np.nan)

    zero_range = valid & (rng == 0.0)
    nzr = valid & (rng > 0.0)                     # valid, non-zero-range
    safe_rng = np.where(nzr, rng, np.nan)

    def _ratio(num, neutral):
        out = np.full(n, np.nan)
        out[nzr] = num[nzr] / safe_rng[nzr]
        out[zero_range] = neutral
        return out

    body_ratio = _ratio(body, 0.0)
    upper_ratio = _ratio(upper, 0.0)
    lower_ratio = _ratio(lower, 0.0)
    close_location = _ratio(c - low, 0.5)
    wick_asym = _ratio(upper - lower, 0.0)
    signed_body_ratio = direction * body_ratio

    atr = _atr14(h, low, c)
    safe_atr = np.where(np.isfinite(atr) & (atr > 0), atr, np.nan)
    range_rel_atr = np.where(valid, rng, np.nan) / safe_atr
    body_rel_atr = np.where(valid, body, np.nan) / safe_atr

    prev_c = np.concatenate(([np.nan], c[:-1]))
    safe_prevc = np.where(np.isfinite(prev_c) & (prev_c > 0), prev_c, np.nan)
    opening_gap = np.where(valid, o, np.nan) / safe_prevc - 1.0
    closing_displacement = np.where(valid, c, np.nan) / safe_prevc - 1.0

    return {
        "valid": valid,
        "zero_range": zero_range,
        "range": rng,
        "body": body,
        "upper_wick": upper,
        "lower_wick": lower,
        "direction": direction,
        "body_ratio": body_ratio,
        "upper_wick_ratio": upper_ratio,
        "lower_wick_ratio": lower_ratio,
        "signed_body_ratio": signed_body_ratio,
        "close_location": close_location,
        "wick_asymmetry": wick_asym,
        "range_rel_atr": range_rel_atr,
        "body_rel_atr": body_rel_atr,
        "opening_gap": opening_gap,
        "closing_displacement": closing_displacement,
        "atr14": atr,
    }
