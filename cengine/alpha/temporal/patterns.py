"""Deterministic candlestick pattern recognizers (M9.1, directive §6).

Conventional patterns are deterministic REFERENCE labels — not presumed sources of alpha. Thresholds
are parameterized and versioned (``PatternParams`` / ``PATTERN_PARAMS_VERSION``). Labels are
**non-exclusive**: a bar may satisfy several (e.g. a doji is also a spinning-top family member).

Geometry (shape) is separated from contextual interpretation: ``hammer`` and ``hanging_man`` share a
hammer *shape* and differ only by the prior trend; likewise ``inverted_hammer`` vs ``shooting_star``.
Prior trend context = ``sign(close[t-1] - close[t-1-ctx_lookback])``; where context is unavailable
(insufficient history) the context-dependent labels are conservatively False.

Vectorized over the whole series; invalid bars (bad OHLC / non-finite) carry no pattern.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from cengine.alpha.temporal.geometry import candle_geometry

PATTERN_PARAMS_VERSION = "atpi-pattern-params-1.0.0"

PATTERN_NAMES = (
    "doji", "hammer", "hanging_man", "inverted_hammer", "shooting_star",
    "marubozu", "spinning_top",
    "bullish_engulfing", "bearish_engulfing", "bullish_harami", "bearish_harami",
    "inside_bar", "outside_bar", "tweezer_top", "tweezer_bottom",
    "three_white_soldiers", "three_black_crows", "morning_star", "evening_star",
    "volatility_compression", "volatility_expansion",
)


@dataclass(frozen=True)
class PatternParams:
    version: str = PATTERN_PARAMS_VERSION
    doji_body_max: float = 0.10            # body/range below this => doji
    long_wick_min: float = 0.55            # dominant wick fraction (hammer / star)
    small_wick_max: float = 0.15           # opposite (small) wick fraction cap
    shape_body_max: float = 0.40           # small-body cap for hammer/star shapes
    marubozu_body_min: float = 0.90
    marubozu_wick_max: float = 0.05
    spin_body_max: float = 0.30
    spin_wick_min: float = 0.25
    body_strong_min: float = 0.50          # "decent body" for soldiers/crows/stars
    star_body_max: float = 0.40            # small middle candle for morning/evening star
    equal_tol_frac: float = 0.002          # tweezer equal high/low tolerance (fraction of price)
    compress_max: float = 0.50             # range/ATR below this => compression
    expand_min: float = 2.00               # range/ATR above this => expansion
    ctx_lookback: int = 10                 # bars used to infer prior trend context


def detect_patterns(bars: dict, *, params: PatternParams | None = None, geom: dict | None = None) -> dict:
    """Return {pattern_name: bool-array} for the whole bar series. See module docstring."""
    p = params or PatternParams()
    g = geom if geom is not None else candle_geometry(bars)
    o = np.asarray(bars["o"], float); h = np.asarray(bars["h"], float)
    low = np.asarray(bars["l"], float); c = np.asarray(bars["c"], float)
    n = len(c)

    valid = g["valid"].astype(bool)
    br = g["body_ratio"]; ur = g["upper_wick_ratio"]; lr = g["lower_wick_ratio"]
    body_abs = g["body"]; rra = g["range_rel_atr"]
    d = np.where(valid, np.sign(c - o), 0.0)       # direction, 0 for invalid/doji-body

    def z(): return np.zeros(n, dtype=bool)

    # --- prior-trend context: sign(c[t-1] - c[t-1-L]) --------------------------------------------
    L = p.ctx_lookback
    ctx = np.zeros(n)
    if n > L + 1:
        ctx[L + 1:] = np.sign(c[1:n - L] - c[: n - L - 1])   # ctx[t] uses c[t-1], c[t-1-L]

    out: dict[str, np.ndarray] = {}

    # ---- single-bar shapes ----------------------------------------------------------------------
    with np.errstate(invalid="ignore"):
        doji = valid & (br <= p.doji_body_max) & (g["range"] > 0)
        hammer_shape = valid & (lr >= p.long_wick_min) & (ur <= p.small_wick_max) & (br <= p.shape_body_max)
        invh_shape = valid & (ur >= p.long_wick_min) & (lr <= p.small_wick_max) & (br <= p.shape_body_max)
        marubozu = valid & (br >= p.marubozu_body_min) & (ur <= p.marubozu_wick_max) & (lr <= p.marubozu_wick_max)
        spinning_top = valid & (br <= p.spin_body_max) & (ur >= p.spin_wick_min) & (lr >= p.spin_wick_min)

    out["doji"] = doji
    out["marubozu"] = marubozu
    out["spinning_top"] = spinning_top
    # context-conditioned single-bar labels (shape + prior trend)
    out["hammer"] = hammer_shape & (ctx < 0)          # bullish reversal shape after a downtrend
    out["hanging_man"] = hammer_shape & (ctx > 0)     # same shape after an uptrend
    out["inverted_hammer"] = invh_shape & (ctx < 0)   # after a downtrend
    out["shooting_star"] = invh_shape & (ctx > 0)     # after an uptrend

    # ---- two-bar patterns -----------------------------------------------------------------------
    two_ok = z()
    two_ok[1:] = valid[1:] & valid[:-1]
    d0 = np.concatenate(([0.0], d[:-1]))              # direction[t-1]
    o0 = np.concatenate(([np.nan], o[:-1])); c0 = np.concatenate(([np.nan], c[:-1]))
    h0 = np.concatenate(([np.nan], h[:-1])); l0 = np.concatenate(([np.nan], low[:-1]))
    body0 = np.concatenate(([np.nan], body_abs[:-1]))
    top = np.maximum(o, c); bot = np.minimum(o, c)
    top0 = np.maximum(o0, c0); bot0 = np.minimum(o0, c0)

    with np.errstate(invalid="ignore"):
        out["bullish_engulfing"] = two_ok & (d0 < 0) & (d > 0) & (o <= c0) & (c >= o0)
        out["bearish_engulfing"] = two_ok & (d0 > 0) & (d < 0) & (o >= c0) & (c <= o0)
        inside_body = (top <= top0) & (bot >= bot0) & (body0 >= body_abs)
        out["bullish_harami"] = two_ok & (d0 < 0) & (d > 0) & inside_body
        out["bearish_harami"] = two_ok & (d0 > 0) & (d < 0) & inside_body
        out["inside_bar"] = two_ok & (h <= h0) & (low >= l0)
        out["outside_bar"] = two_ok & (h >= h0) & (low <= l0)
        eq_ref = p.equal_tol_frac * 0.5 * (np.abs(h) + np.abs(h0))
        out["tweezer_top"] = two_ok & (np.abs(h - h0) <= eq_ref) & (d0 > 0) & (d < 0)
        eq_ref_l = p.equal_tol_frac * 0.5 * (np.abs(low) + np.abs(l0))
        out["tweezer_bottom"] = two_ok & (np.abs(low - l0) <= eq_ref_l) & (d0 < 0) & (d > 0)

    # ---- three-bar patterns ---------------------------------------------------------------------
    three_ok = z()
    three_ok[2:] = valid[2:] & valid[1:-1] & valid[:-2]
    d1 = np.concatenate(([0.0, 0.0], d[:-2]))        # direction[t-2]
    dm = np.concatenate(([0.0], d[:-1]))             # direction[t-1] (middle)
    c1 = np.concatenate(([np.nan, np.nan], c[:-2])); o1 = np.concatenate(([np.nan, np.nan], o[:-2]))
    c2 = np.concatenate(([np.nan], c[:-1]))          # close[t-1]
    c3 = np.concatenate(([np.nan, np.nan], c[:-2]))  # close[t-2]
    br1 = np.concatenate(([np.nan, np.nan], br[:-2]))  # body_ratio[t-2]
    brm = np.concatenate(([np.nan], br[:-1]))          # body_ratio[t-1]
    prevc = np.concatenate(([np.nan], c[:-1]))         # close[t-1]
    prevc2 = np.concatenate(([np.nan, np.nan], c[:-2]))  # close[t-2]
    mid_first = (o1 + c1) / 2.0

    with np.errstate(invalid="ignore"):
        rising = (c > prevc) & (prevc > prevc2)
        falling = (c < prevc) & (prevc < prevc2)
        strong3 = (br >= p.body_strong_min) & (brm >= p.body_strong_min) & (br1 >= p.body_strong_min)
        out["three_white_soldiers"] = three_ok & (d > 0) & (dm > 0) & (d1 > 0) & rising & strong3
        out["three_black_crows"] = three_ok & (d < 0) & (dm < 0) & (d1 < 0) & falling & strong3
        out["morning_star"] = (three_ok & (d1 < 0) & (br1 >= p.body_strong_min)
                               & (brm <= p.star_body_max) & (d > 0)
                               & (br >= p.body_strong_min) & (c > mid_first))
        out["evening_star"] = (three_ok & (d1 > 0) & (br1 >= p.body_strong_min)
                               & (brm <= p.star_body_max) & (d < 0)
                               & (br >= p.body_strong_min) & (c < mid_first))

    # ---- volatility (ATR-relative) --------------------------------------------------------------
    with np.errstate(invalid="ignore"):
        out["volatility_compression"] = valid & np.isfinite(rra) & (rra <= p.compress_max)
        out["volatility_expansion"] = valid & np.isfinite(rra) & (rra >= p.expand_min)

    return {name: np.asarray(out[name], dtype=bool) for name in PATTERN_NAMES}
