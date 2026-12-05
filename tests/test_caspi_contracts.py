"""CASPI.1 — unified intelligence contracts (directive §4).

Versioned, serializable, validated contracts carrying full provenance/timing/version/
uncertainty metadata, explicit quantity + availability semantics (missing/unavailable are
NOT neutral/zero), point-in-time + causal-prefix guarantees, and adapters that wrap the
existing Gaussian HMM and Monte Carlo numerical implementations (not re-implementations).
"""

from __future__ import annotations

import numpy as np
import pytest

from cengine.caspi.contracts import (
    CONTRACT_SCHEMA_VERSION,
    Availability,
    CovarianceEstimate,
    MarketObservation,
    ObservationMeta,
    QuantityKind,
    RegimePosterior,
    ReturnDistribution,
    SentimentObservation,
    SimulationResult,
    assert_no_future_leakage,
    point_in_time,
    regime_posterior_from_hmm,
    simulation_result_from_summary,
)
from cengine.caspi.monte_carlo import MonteCarloEngine
from cengine.learning.regime_models.gaussian_hmm import GaussianHMM


def _meta(**over) -> ObservationMeta:
    base = dict(event_ts_ns=1000, available_ts_ns=1500, instrument_id="AAPL",
                asset_class="us_equity", feed="sip", session="regular", provenance="paper_fill")
    base.update(over)
    return ObservationMeta(**base)


def test_meta_round_trips_and_preserves_fields():
    m = _meta(receipt_ts_ns=1600, model_version="m1", confidence=0.8, predictive_uncertainty=0.2)
    r = ObservationMeta.from_dict(m.to_dict())
    assert r == m
    assert r.schema_version == CONTRACT_SCHEMA_VERSION


def test_meta_validate_rejects_bad_timestamps():
    with pytest.raises(ValueError):
        ObservationMeta(event_ts_ns=0, available_ts_ns=10).validate()
    with pytest.raises(ValueError):
        ObservationMeta(event_ts_ns=100, available_ts_ns=50).validate()  # info before event


def test_market_observation_round_trip():
    obs = MarketObservation(meta=_meta(), price_ticks=1234, size=10, kind=QuantityKind.OBSERVED)
    r = MarketObservation.from_dict(obs.to_dict())
    assert r == obs and r.meta.instrument_id == "AAPL"


def test_unavailable_is_not_neutral_zero():
    missing = SentimentObservation(meta=_meta(availability=Availability.UNAVAILABLE),
                                   score=None, kind=QuantityKind.UNAVAILABLE)
    neutral = SentimentObservation(meta=_meta(availability=Availability.AVAILABLE),
                                   score=0.0, kind=QuantityKind.OBSERVED)
    assert missing.score is None and missing.meta.availability is Availability.UNAVAILABLE
    assert neutral.score == 0.0 and neutral.meta.availability is Availability.AVAILABLE
    assert missing != neutral


def test_validate_rejects_wrong_schema_version():
    obs = MarketObservation(meta=_meta(schema_version="wrong-1.0.0"), price_ticks=1, size=1)
    with pytest.raises(ValueError):
        obs.validate()


def test_causal_no_future_leakage_guard():
    m = _meta(available_ts_ns=2000)
    assert_no_future_leakage(m, as_of_ns=2500)          # available before decision -> ok
    with pytest.raises(ValueError):
        assert_no_future_leakage(m, as_of_ns=1500)       # available AFTER decision -> leak


def test_point_in_time_excludes_future_available():
    obs = [
        MarketObservation(meta=_meta(available_ts_ns=1000), price_ticks=1, size=1),
        MarketObservation(meta=_meta(available_ts_ns=2000), price_ticks=2, size=1),
        MarketObservation(meta=_meta(available_ts_ns=3000), price_ticks=3, size=1),
    ]
    visible = point_in_time(obs, as_of_ns=2000)
    assert [o.price_ticks for o in visible] == [1, 2]  # 3000 excluded (future)


def test_return_distribution_and_covariance_round_trip_arrays():
    rd = ReturnDistribution(meta=_meta(), quantiles={"p50": 0.0, "p95": 0.1},
                            mean=0.01, std=0.05, kind=QuantityKind.MODEL_DERIVED)
    assert ReturnDistribution.from_dict(rd.to_dict()) == rd
    cov = CovarianceEstimate(meta=_meta(), symbols=("AAPL", "MSFT"),
                             matrix=[[1.0, 0.1], [0.1, 1.0]], estimator="ledoit_wolf")
    r = CovarianceEstimate.from_dict(cov.to_dict())
    assert r.symbols == ("AAPL", "MSFT") and r.matrix[0][1] == 0.1


def test_regime_posterior_adapter_from_hmm():
    rng = np.random.default_rng(0)
    X = np.vstack([rng.normal(0, 0.5, (100, 2)), rng.normal(5, 0.5, (100, 2))])
    hmm = GaussianHMM(n_states=2, n_features=2, seed=0).fit(X, n_iter=30)
    post = regime_posterior_from_hmm(hmm, X, _meta(model_version="hmm-1.0.0"))
    assert isinstance(post, RegimePosterior)
    assert abs(sum(post.state_probabilities) - 1.0) < 1e-8
    assert post.meta.model_version == "hmm-1.0.0"
    # adapter uses CAUSAL filter -> last filtered posterior
    assert len(post.state_probabilities) == 2


def test_simulation_result_adapter_from_summary():
    eng = MonteCarloEngine(seed=1)
    summary = eng.summarize(eng.simulate_gbm(100.0, 0.0, 0.1, 10, 1000))
    sim = simulation_result_from_summary(summary, _meta(model_version="mc-1.0.0"))
    assert isinstance(sim, SimulationResult)
    assert sim.var_95 == summary.var_95 and sim.n_paths == summary.n_paths
    assert SimulationResult.from_dict(sim.to_dict()).var_95 == sim.var_95
