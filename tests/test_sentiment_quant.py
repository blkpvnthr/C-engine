"""Tests for the quantitative sentiment dimensions + composite fusion (M9 §7).

Verifies each dimension is present with data and missing without, that missing
data stays explicitly missing (never neutral), that the composite renormalises
weights over present dimensions, and that an IEX feed flags degraded confidence.
"""

from __future__ import annotations

from cengine.sentiment.composite import CompositeSentimentEngine
from cengine.sentiment.quant import dimensions as dim


def _risk_on_snapshot() -> dict:
    snap = {
        s: {"price": 100, "sma20": 98, "sma50": 96, "sma200": 90, "ret_5d": 0.012}
        for s in ("SPY", "QQQ", "DIA", "IWM", "RSP", "QQQE")
    }
    snap.update(
        {
            "VIX": {"price": 13.0},
            "VIX3M": {"price": 16.0},
            "HYG": {"ret_5d": 0.004},
            "LQD": {"ret_5d": 0.001},
            "TLT": {"ret_5d": -0.005},
            "XLY": {"ret_5d": 0.02},
            "XLP": {"ret_5d": 0.002},
            "XLK": {"ret_5d": 0.021},
            "XLU": {"ret_5d": 0.001},
            "EFA": {"ret_5d": 0.009},
            "EEM": {"ret_5d": 0.013},
            "XLF": {"price": 50, "sma50": 48},
            "XLV": {"price": 150, "sma50": 148},
            "XLE": {"price": 90, "sma50": 88},
        }
    )
    return snap


def _risk_off_snapshot() -> dict:
    snap = {
        s: {"price": 90, "sma20": 96, "sma50": 98, "sma200": 110, "ret_5d": -0.015}
        for s in ("SPY", "QQQ", "DIA", "IWM", "RSP", "QQQE")
    }
    snap.update(
        {
            "VIX": {"price": 34.0},
            "VIX3M": {"price": 28.0},
            "HYG": {"ret_5d": -0.01},
            "LQD": {"ret_5d": -0.002},
            "TLT": {"ret_5d": 0.012},
            "EFA": {"ret_5d": -0.012},
            "EEM": {"ret_5d": -0.02},
            "XLF": {"price": 45, "sma50": 50},
            "XLV": {"price": 140, "sma50": 150},
            "XLE": {"price": 82, "sma50": 90},
        }
    )
    return snap


def test_all_dimensions_present_with_data():
    dims = dim.all_dimensions(_risk_on_snapshot(), news_score=30.0, news_confidence=0.5)
    for name in ("technical", "breadth", "cross_asset", "news", "volatility",
                 "fixed_income", "global_markets"):
        assert dims[name].present is True, name
        assert -100.0 <= dims[name].value <= 100.0


def test_missing_data_stays_missing_not_neutral():
    dims = dim.all_dimensions({}, news_score=None, news_confidence=None)
    for name, d in dims.items():
        assert d.present is False, name
        assert d.coverage == 0.0


def test_options_dimension_missing_without_put_call():
    dims = dim.all_dimensions(_risk_on_snapshot())
    assert dims["options"].present is False


def test_news_dimension_requires_confidence():
    assert dim.news_sentiment(None, None).present is False
    assert dim.news_sentiment(40.0, 0.0).present is False
    assert dim.news_sentiment(40.0, 0.5).present is True


def test_composite_risk_on_positive():
    eng = CompositeSentimentEngine()
    c = eng.compute(_risk_on_snapshot(), news_score=25.0, news_confidence=0.5, feed="sip")
    assert c.score > 0
    assert c.label == "risk_on"
    assert c.degraded is False


def test_composite_risk_off_negative():
    eng = CompositeSentimentEngine()
    c = eng.compute(_risk_off_snapshot(), news_score=-25.0, news_confidence=0.5, feed="sip")
    assert c.score < 0
    assert c.label == "risk_off"


def test_composite_weights_renormalize_over_present():
    eng = CompositeSentimentEngine()
    c = eng.compute(_risk_on_snapshot(), news_score=25.0, news_confidence=0.5, feed="sip")
    assert abs(sum(c.weights_used.values()) - 1.0) < 1e-6
    # options is absent -> excluded from the weight map
    assert "options" not in c.weights_used


def test_composite_iex_flags_degraded():
    eng = CompositeSentimentEngine()
    c = eng.compute(_risk_on_snapshot(), news_score=25.0, news_confidence=0.5, feed="iex")
    assert c.degraded is True


def test_composite_no_evidence_is_degraded_zero():
    eng = CompositeSentimentEngine()
    c = eng.compute({}, feed="sip")
    assert c.score == 0.0
    assert c.coverage == 0.0
    assert c.degraded is True
