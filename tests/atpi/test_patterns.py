"""M9.1 — deterministic candlestick pattern recognizers (directive §6).

Patterns are deterministic REFERENCE labels, non-exclusive, with versioned thresholds. Shape is
distinguished from contextual interpretation (hammer vs hanging man share a shape, differ by prior
trend). No pattern is presumed to be a source of alpha. Pure math on constructed bars.
"""
from __future__ import annotations

import numpy as np

from cengine.alpha.temporal.patterns import (
    PATTERN_NAMES,
    PATTERN_PARAMS_VERSION,
    detect_patterns,
)


def _bars(o, h, low, c):
    return {"o": np.asarray(o, float), "h": np.asarray(h, float),
            "l": np.asarray(low, float), "c": np.asarray(c, float),
            "v": np.ones(len(o)), "ts": np.arange(len(o), dtype=np.int64)}


def _warm(n=16):
    # non-zero-range flat-ish warmup so ATR(14) is defined (~1.0) before the bars under test
    return ([10.0] * n, [10.5] * n, [9.5] * n, [10.0] * n)


def _append(warm, o, h, low, c):
    wo, wh, wl, wc = warm
    return _bars(wo + o, wh + h, wl + low, wc + c)


def test_version_and_names():
    assert isinstance(PATTERN_PARAMS_VERSION, str) and PATTERN_PARAMS_VERSION
    assert set(PATTERN_NAMES)  # non-empty
    for name in ("doji", "hammer", "hanging_man", "shooting_star", "inverted_hammer",
                 "marubozu", "spinning_top", "bullish_engulfing", "bearish_engulfing",
                 "bullish_harami", "bearish_harami", "inside_bar", "outside_bar",
                 "morning_star", "evening_star", "three_white_soldiers", "three_black_crows",
                 "tweezer_top", "tweezer_bottom", "volatility_compression", "volatility_expansion"):
        assert name in PATTERN_NAMES, name


def test_all_patterns_return_bool_arrays_same_length():
    b = _bars([10, 10], [11, 11], [9, 9], [10.5, 10.5])
    p = detect_patterns(b)
    for name in PATTERN_NAMES:
        assert name in p
        assert p[name].dtype == bool
        assert len(p[name]) == 2


def test_doji():
    # tiny body, real range
    b = _bars([10.0], [11.0], [9.0], [10.02])
    assert bool(detect_patterns(b)["doji"][0]) is True
    # clearly not a doji
    b2 = _bars([9.1], [11.0], [9.0], [10.9])
    assert bool(detect_patterns(b2)["doji"][0]) is False


def test_marubozu_no_wicks():
    b = _bars([10.0], [11.0], [10.0], [11.0])     # bullish marubozu, no wicks
    assert bool(detect_patterns(b)["marubozu"][0]) is True


def test_hammer_shape_vs_hanging_man_context():
    # hammer shape: small body at top, long lower wick, tiny upper
    hb = ([10.70], [10.95], [9.00], [10.80])
    # preceded by a DOWNTREND -> hammer True, hanging_man False
    down = ([float(20 - i) for i in range(16)],      # o descending
            [float(20 - i) + 0.4 for i in range(16)],
            [float(20 - i) - 0.4 for i in range(16)],
            [float(20 - i) for i in range(16)])
    p = detect_patterns(_append(down, *hb))
    assert bool(p["hammer"][-1]) is True
    assert bool(p["hanging_man"][-1]) is False
    # same shape preceded by an UPTREND -> hanging_man True, hammer False
    up = ([float(5 + i) for i in range(16)],
          [float(5 + i) + 0.4 for i in range(16)],
          [float(5 + i) - 0.4 for i in range(16)],
          [float(5 + i) for i in range(16)])
    # shift the hammer bar up near the uptrend level so it's a plausible continuation shape
    hb2 = ([20.70], [20.95], [19.00], [20.80])
    p2 = detect_patterns(_append(up, *hb2))
    assert bool(p2["hanging_man"][-1]) is True
    assert bool(p2["hammer"][-1]) is False


def test_shooting_star_vs_inverted_hammer_context():
    # inverted shape: long upper wick, tiny lower, small body at bottom
    up = ([float(5 + i) for i in range(16)],
          [float(5 + i) + 0.4 for i in range(16)],
          [float(5 + i) - 0.4 for i in range(16)],
          [float(5 + i) for i in range(16)])
    star = ([20.20], [22.00], [20.05], [20.30])   # after uptrend -> shooting star
    p = detect_patterns(_append(up, *star))
    assert bool(p["shooting_star"][-1]) is True
    assert bool(p["inverted_hammer"][-1]) is False


def test_spinning_top():
    b = _bars([10.30], [11.30], [9.70], [10.70])   # small body, both wicks substantial
    assert bool(detect_patterns(b)["spinning_top"][0]) is True


def test_bullish_and_bearish_engulfing():
    # bar0 bearish, bar1 bullish body engulfs bar0 body
    b = _bars([10.0, 9.4], [10.1, 10.3], [9.4, 9.3], [9.5, 10.2])
    p = detect_patterns(b)
    assert bool(p["bullish_engulfing"][1]) is True
    assert bool(p["bearish_engulfing"][1]) is False
    # mirror: bar0 bullish, bar1 bearish engulfs
    b2 = _bars([9.5, 10.6], [10.1, 10.7], [9.4, 9.3], [10.0, 9.4])
    p2 = detect_patterns(b2)
    assert bool(p2["bearish_engulfing"][1]) is True


def test_harami():
    # bar0 big bearish, bar1 small bullish inside bar0 body
    b = _bars([11.0, 9.5], [11.1, 10.6], [8.9, 9.4], [9.0, 10.5])
    p = detect_patterns(b)
    assert bool(p["bullish_harami"][1]) is True
    # bar0 big bullish, bar1 small bearish inside
    b2 = _bars([9.0, 10.5], [11.1, 10.6], [8.9, 9.4], [11.0, 9.5])
    p2 = detect_patterns(b2)
    assert bool(p2["bearish_harami"][1]) is True


def test_inside_and_outside_bar():
    inside = _bars([10, 10], [12, 11], [8, 9], [11, 10])
    assert bool(detect_patterns(inside)["inside_bar"][1]) is True
    outside = _bars([10, 10], [11, 12], [9, 8], [10, 11])
    assert bool(detect_patterns(outside)["outside_bar"][1]) is True


def test_tweezer_top_and_bottom():
    # tweezer top: near-equal highs, up then down
    top = _bars([10.0, 10.9], [11.0, 11.0], [9.8, 10.0], [10.9, 10.1])
    assert bool(detect_patterns(top)["tweezer_top"][1]) is True
    # tweezer bottom: near-equal lows, down then up
    bot = _bars([10.0, 9.1], [10.2, 10.0], [9.0, 9.0], [9.1, 9.9])
    assert bool(detect_patterns(bot)["tweezer_bottom"][1]) is True


def test_three_white_soldiers_and_black_crows():
    soldiers = _bars([10.0, 10.6, 11.2], [10.7, 11.3, 11.9],
                     [9.9, 10.5, 11.1], [10.6, 11.2, 11.8])
    assert bool(detect_patterns(soldiers)["three_white_soldiers"][2]) is True
    crows = _bars([11.8, 11.2, 10.6], [11.9, 11.3, 10.7],
                  [11.1, 10.5, 9.9], [11.2, 10.6, 10.0])
    assert bool(detect_patterns(crows)["three_black_crows"][2]) is True


def test_morning_and_evening_star():
    # morning star: big bear, small star, big bull closing into first body
    morning = _bars([12.0, 9.9, 10.1], [12.1, 10.1, 11.6],
                    [9.9, 9.8, 10.0], [10.0, 10.0, 11.5])
    assert bool(detect_patterns(morning)["morning_star"][2]) is True
    evening = _bars([10.0, 12.1, 11.9], [12.1, 12.3, 12.0],
                    [9.9, 11.9, 10.4], [12.0, 12.0, 10.5])
    assert bool(detect_patterns(evening)["evening_star"][2]) is True


def test_volatility_compression_and_expansion():
    warm = _warm(16)
    comp = _append(warm, [10.0], [10.15], [9.85], [10.0])   # range 0.3 vs atr ~1 -> compression
    assert bool(detect_patterns(comp)["volatility_compression"][-1]) is True
    exp = _append(warm, [10.0], [11.6], [8.4], [10.0])      # range 3.2 vs atr ~1 -> expansion
    assert bool(detect_patterns(exp)["volatility_expansion"][-1]) is True


def test_patterns_non_exclusive():
    # a single bar may satisfy multiple labels (doji is also spinning-top-like family)
    b = _bars([10.0], [11.0], [9.0], [10.01])
    p = detect_patterns(b)
    flags = sum(int(bool(p[name][0])) for name in PATTERN_NAMES)
    assert flags >= 1  # at least doji; overlapping labels are permitted, never forced-exclusive


def test_invalid_bar_has_no_patterns():
    b = _bars([10.0], [8.0], [9.0], [8.5])   # invalid OHLC
    p = detect_patterns(b)
    for name in PATTERN_NAMES:
        assert bool(p[name][0]) is False
