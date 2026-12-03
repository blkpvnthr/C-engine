"""CASPI §8 — integrated analytical vertical slice.

Demonstrates real component interoperability (NOT isolated unit tests):
MarketObservation -> FeatureVector -> causal HMM RegimePosterior -> Monte Carlo
SimulationResult -> persisted & reconstructed analytical result. Point-in-time correctness,
missing-modality handling, model-version tracking, reproducible replay, persistence +
reconstruction, failure isolation, and zero brokerage execution.
"""

from __future__ import annotations

import numpy as np

from cengine.caspi.contracts import (
    MarketObservation,
    ObservationMeta,
    SentimentObservation,
    assert_no_future_leakage,
)
from cengine.caspi.monte_carlo import MonteCarloEngine
from cengine.caspi.pipeline import AnalyticalPipeline, AnalyticalResult
from cengine.learning.regime_models.gaussian_hmm import GaussianHMM
from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.trading_db import TradingDatabase


def _prices(seed=0, n=120):
    rng = np.random.default_rng(seed)
    # Two regimes: calm then volatile, as a tick price series.
    calm = 100.0 * np.cumprod(1.0 + rng.normal(0.0, 0.002, n // 2))
    vol = calm[-1] * np.cumprod(1.0 + rng.normal(0.0, 0.02, n - n // 2))
    return np.concatenate([calm, vol])


def _market_obs(prices, *, start_ns=1000, step=10):
    obs = []
    for i, p in enumerate(prices):
        t = start_ns + i * step
        obs.append(MarketObservation(
            meta=ObservationMeta(event_ts_ns=t, available_ts_ns=t,
                                 instrument_id="AAPL", asset_class="us_equity", feed="sip"),
            price_ticks=int(p * 100), size=1))
    return obs


def _fitted_hmm(prices, n_features=2):
    rets = np.diff(np.log(prices))
    cols = [rets, np.abs(rets), np.square(rets)][:n_features]
    X = np.column_stack(cols)
    return GaussianHMM(n_states=2, n_features=n_features, seed=0).fit(X, n_iter=40)


def _pipeline(prices):
    return AnalyticalPipeline(_fitted_hmm(prices), MonteCarloEngine(seed=1),
                              model_version="vslice-1.0.0")


def test_pipeline_produces_regime_and_scenario():
    prices = _prices()
    obs = _market_obs(prices)
    result = _pipeline(prices).run(obs, as_of_ns=obs[-1].meta.available_ts_ns)
    assert isinstance(result, AnalyticalResult)
    assert result.regime is not None and abs(sum(result.regime.state_probabilities) - 1.0) < 1e-8
    assert result.scenario is not None and result.scenario.n_paths > 0
    assert result.meta.model_version == "vslice-1.0.0"
    assert result.degraded == ()


def test_point_in_time_excludes_future_observations():
    prices = _prices()
    obs = _market_obs(prices)
    cutoff = obs[60].meta.available_ts_ns
    result = _pipeline(prices).run(obs, as_of_ns=cutoff)
    # feature rows derive from visible prices only (<= cutoff) -> never the full series
    assert result.n_observations_used <= 61
    assert_no_future_leakage(result.meta, as_of_ns=cutoff)


def test_missing_sentiment_modality_is_handled():
    prices = _prices()
    obs = _market_obs(prices)
    result = _pipeline(prices).run(obs, as_of_ns=obs[-1].meta.available_ts_ns, sentiment_obs=None)
    assert result.sentiment_available is False
    assert result.regime is not None and result.scenario is not None  # still produced


def test_sentiment_available_flag_when_provided():
    prices = _prices()
    obs = _market_obs(prices)
    sent = [SentimentObservation(
        meta=ObservationMeta(event_ts_ns=1000, available_ts_ns=1050, instrument_id="AAPL"),
        score=0.4, label="bullish")]
    result = _pipeline(prices).run(obs, as_of_ns=obs[-1].meta.available_ts_ns, sentiment_obs=sent)
    assert result.sentiment_available is True


def test_reproducible_replay():
    prices = _prices()
    obs = _market_obs(prices)
    r1 = _pipeline(prices).run(obs, as_of_ns=obs[-1].meta.available_ts_ns)
    r2 = _pipeline(prices).run(obs, as_of_ns=obs[-1].meta.available_ts_ns)
    assert r1.regime.state_probabilities == r2.regime.state_probabilities
    assert r1.scenario.var_95 == r2.scenario.var_95


def test_persist_and_reconstruct(tmp_path):
    prices = _prices()
    obs = _market_obs(prices)
    result = _pipeline(prices).run(obs, as_of_ns=obs[-1].meta.available_ts_ns)
    identity = DatabaseIdentity(account_key="PKOF", brokerage_account_id="A1",
                               environment="paper", owner="o")
    db = TradingDatabase.open(AccountDatabase(root=tmp_path, expected=identity), now_ns=1)
    AnalyticalPipeline.persist(result, db, key="vslice-AAPL")
    loaded = AnalyticalPipeline.load(db, account_key="PKOF", key="vslice-AAPL")
    db.close()
    assert loaded.regime.state_probabilities == result.regime.state_probabilities
    assert loaded.scenario.var_95 == result.scenario.var_95


def test_failure_isolation_degrades_not_crashes():
    prices = _prices()
    obs = _market_obs(prices)
    # HMM expects 3 features but the pipeline builds 2 -> regime stage fails, isolated.
    bad = AnalyticalPipeline(_fitted_hmm(prices, n_features=3), MonteCarloEngine(seed=1),
                             model_version="v")
    result = bad.run(obs, as_of_ns=obs[-1].meta.available_ts_ns)
    assert "regime" in result.degraded
    assert result.regime is None
    assert result.scenario is not None  # independent stage still succeeds


def test_zero_execution_surface():
    # Structural: the analytical pipeline exposes no order/venue/execution attributes.
    p = _pipeline(_prices())
    assert not any(hasattr(p, a) for a in ("order_manager", "venue", "submit", "execute"))
