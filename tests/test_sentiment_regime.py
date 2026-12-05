"""Tests for the sentiment-first regime engine (M9 §9).

Verifies hysteresis, immediate vol-shock / uncertain transitions, the probability
distribution, and critically that the active feed is NOT an input to the regime
label (a feed transition is not a regime transition).
"""

from __future__ import annotations

from cengine.sentiment.regime import (
    Regime,
    RegimeConfig,
    SentimentRegimeEngine,
    detect_vol_environment,
)

CALM = detect_vol_environment(vix_level=14.0, term_structure=0.12, realized_vol=0.001)
SHOCK = detect_vol_environment(vix_level=42.0, term_structure=-0.08, realized_vol=0.006)


def _assess(eng, score, conf=0.8, cov=0.9, vol=CALM, feed="sip", ed=None):
    return eng.assess(
        composite_sentiment=score,
        confidence=conf,
        coverage=cov,
        dimension_scores={"technical": score, "breadth": score * 0.8},
        vol_env=vol,
        active_feed=feed,
        now_ns=0,
        existing_direction=ed,
    )


def test_hysteresis_requires_consecutive_votes():
    eng = SentimentRegimeEngine(RegimeConfig(min_persistence_updates=2))
    s1 = _assess(eng, 70)
    # First strong read does not immediately confirm (starts from UNCERTAIN).
    assert s1.regime != Regime.STRONG_RISK_ON
    s2 = _assess(eng, 72)
    assert s2.regime == Regime.STRONG_RISK_ON
    assert s2.transitioned is True


def test_vol_shock_transitions_immediately():
    eng = SentimentRegimeEngine()
    # Confirm a directional regime first.
    _assess(eng, 70)
    _assess(eng, 72)
    s = _assess(eng, 10, vol=SHOCK)
    assert s.regime == Regime.VOLATILITY_SHOCK
    assert s.transitioned is True
    assert s.vol_shock is True


def test_low_confidence_uncertain_immediate():
    eng = SentimentRegimeEngine()
    _assess(eng, 70)
    _assess(eng, 72)
    s = _assess(eng, 5, conf=0.1)
    assert s.regime == Regime.UNCERTAIN
    assert s.transitioned is True


def test_low_coverage_uncertain():
    eng = SentimentRegimeEngine()
    s = _assess(eng, 60, cov=0.1)
    assert s.regime == Regime.UNCERTAIN


def test_probabilities_sum_to_one():
    eng = SentimentRegimeEngine()
    s = _assess(eng, 40)
    assert abs(sum(s.probabilities.values()) - 1.0) < 1e-6
    assert len(s.probabilities) == len(Regime)


def test_feed_is_not_a_regime_input():
    # Identical sentiment on SIP vs IEX must yield the SAME regime label; only
    # degraded_mode differs (a feed transition is not a regime transition).
    eng_sip = SentimentRegimeEngine()
    eng_iex = SentimentRegimeEngine()
    for _ in range(3):
        s_sip = _assess(eng_sip, 65, feed="sip")
        s_iex = _assess(eng_iex, 65, feed="iex")
    assert s_sip.regime == s_iex.regime
    assert s_sip.degraded_mode is False
    assert s_iex.degraded_mode is True


def test_vol_shock_flag_separate_from_direction():
    eng = SentimentRegimeEngine()
    # A vol shock with mildly positive sentiment still raises the vol_shock flag.
    s = _assess(eng, 20, vol=SHOCK)
    assert s.vol_shock is True
    assert s.volatility_environment.stress >= 0.70


def test_risk_off_regime_reachable():
    eng = SentimentRegimeEngine()
    _assess(eng, -70)
    s2 = _assess(eng, -72, ed="BEARISH")
    assert s2.regime == Regime.STRONG_RISK_OFF


def test_strategy_recommendation_present():
    eng = SentimentRegimeEngine()
    s = _assess(eng, 40)
    assert isinstance(s.strategy_recommendation, str)
    assert s.strategy_recommendation
