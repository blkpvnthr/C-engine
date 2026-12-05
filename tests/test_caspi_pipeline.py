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
    # HMM expects 4 features but the pipeline builds at most 3 -> regime stage fails, isolated.
    rets = np.diff(np.log(prices))
    x4 = np.column_stack([rets, np.abs(rets), np.square(rets), np.cbrt(np.abs(rets))])
    hmm4 = GaussianHMM(n_states=2, n_features=4, seed=0).fit(x4, n_iter=30)
    bad = AnalyticalPipeline(hmm4, MonteCarloEngine(seed=1), model_version="v")
    result = bad.run(obs, as_of_ns=obs[-1].meta.available_ts_ns)
    assert "regime" in result.degraded
    assert result.regime is None
    assert result.scenario is not None  # independent stage still succeeds


def test_zero_execution_surface():
    # Structural: the analytical pipeline exposes no order/venue/execution attributes.
    p = _pipeline(_prices())
    assert not any(hasattr(p, a) for a in ("order_manager", "venue", "submit", "execute"))


# ---- sentiment-connected vertical slice (directive §2) -----------------------
def _sent(score, available_ts, *, obs_id="", source="", revision=0, event_ts=None, label=""):
    return SentimentObservation(
        meta=ObservationMeta(event_ts_ns=event_ts or available_ts, available_ts_ns=available_ts,
                             instrument_id="AAPL"),
        score=score, label=label, observation_id=obs_id, source=source, revision=revision)


def _sentiment_hmm(prices):
    """3-feature HMM whose third column is a (noisy) sentiment feature."""
    rng = np.random.default_rng(1)
    rets = np.diff(np.log(prices))
    X = np.column_stack([rets, np.abs(rets), rng.normal(0.0, 0.1, rets.size)])
    return GaussianHMM(n_states=2, n_features=3, seed=0).fit(X, n_iter=40)


def _spipeline(prices):
    return AnalyticalPipeline(_sentiment_hmm(prices), MonteCarloEngine(seed=1),
                              model_version="sv-1.0.0")


def test_sentiment_is_consumed_into_feature_vector():
    prices = _prices()
    obs = _market_obs(prices)
    as_of = obs[-1].meta.available_ts_ns
    t = obs[5].meta.available_ts_ns
    r_lo = _spipeline(prices).run(obs, as_of_ns=as_of, sentiment_obs=[_sent(-0.9, t)])
    r_hi = _spipeline(prices).run(obs, as_of_ns=as_of, sentiment_obs=[_sent(0.9, t)])
    assert r_lo.sentiment_feature_used and r_hi.sentiment_feature_used
    # changing the eligible sentiment changes the assembled feature vector + HMM input
    assert r_lo.features.values != r_hi.features.values
    assert r_lo.features.values[-1] < 0 < r_hi.features.values[-1]
    assert r_lo.regime is not None and r_hi.regime is not None  # flows into inference


def test_missing_sentiment_flagged_not_neutral():
    prices = _prices()
    obs = _market_obs(prices)
    as_of = obs[-1].meta.available_ts_ns
    r = _spipeline(prices).run(obs, as_of_ns=as_of, sentiment_obs=None)
    assert r.sentiment_available is False
    assert r.sentiment_missing is True      # explicitly missing, not a neutral observation
    assert r.regime is not None             # imputed-and-flagged; still runs


def test_revision_latest_wins_not_a_contradiction():
    # Same observation_id = revisions of ONE observation -> latest revision wins, no conflict.
    prices = _prices()
    obs = _market_obs(prices)
    as_of = obs[-1].meta.available_ts_ns
    t = obs[5].meta.available_ts_ns
    sents = [_sent(-0.8, t, obs_id="A", revision=0), _sent(0.8, t + 1, obs_id="A", revision=1)]
    r = _spipeline(prices).run(obs, as_of_ns=as_of, sentiment_obs=sents)
    assert r.features.values[-1] > 0        # latest revision used
    assert r.sentiment_disagreement == 0.0  # a revision is not a contradiction
    assert not r.sentiment_abstained


def test_independent_contradiction_quantified_and_abstains():
    prices = _prices()
    obs = _market_obs(prices)
    as_of = obs[-1].meta.available_ts_ns
    t = obs[5].meta.available_ts_ns
    # two INDEPENDENT sources, strongly opposite, both fresh -> conflict, not last-write-wins
    sents = [_sent(-0.9, t, obs_id="A", source="rssA"), _sent(0.9, t, obs_id="B", source="rssB")]
    r = _spipeline(prices).run(obs, as_of_ns=as_of, sentiment_obs=sents)
    assert r.sentiment_disagreement > 0.0
    assert r.sentiment_abstained
    assert r.meta.predictive_uncertainty is not None and r.meta.predictive_uncertainty > 0.0


def test_independent_agreement_does_not_abstain():
    prices = _prices()
    obs = _market_obs(prices)
    as_of = obs[-1].meta.available_ts_ns
    t = obs[5].meta.available_ts_ns
    sents = [_sent(0.6, t, obs_id="A", source="a"), _sent(0.8, t, obs_id="B", source="b")]
    r = _spipeline(prices).run(obs, as_of_ns=as_of, sentiment_obs=sents)
    assert not r.sentiment_abstained
    assert r.features.values[-1] > 0


def test_stale_independent_observation_is_down_weighted():
    prices = _prices()
    obs = _market_obs(prices)
    as_of = obs[-1].meta.available_ts_ns
    stale_t = obs[2].meta.available_ts_ns
    fresh_t = obs[115].meta.available_ts_ns
    sents = [_sent(-0.9, stale_t, obs_id="A", source="a"),
             _sent(0.3, fresh_t, obs_id="B", source="b")]
    r = _spipeline(prices).run(obs, as_of_ns=as_of, sentiment_obs=sents)
    assert r.features.values[-1] > 0        # freshness weighting -> the fresh signal dominates


def test_revised_article_sentiment_does_not_leak_backwards():
    prices = _prices()
    obs = _market_obs(prices)
    early = obs[10].meta.available_ts_ns
    revised = [_sent(0.9, available_ts=obs[50].meta.available_ts_ns)]  # available only later
    r = _spipeline(prices).run(obs, as_of_ns=early, sentiment_obs=revised)
    assert r.sentiment_available is False   # future revision invisible at the earlier decision


def test_sentiment_slice_deterministic_and_persists(tmp_path):
    prices = _prices()
    obs = _market_obs(prices)
    as_of = obs[-1].meta.available_ts_ns
    s = [_sent(0.5, obs[5].meta.available_ts_ns)]
    r1 = _spipeline(prices).run(obs, as_of_ns=as_of, sentiment_obs=s)
    r2 = _spipeline(prices).run(obs, as_of_ns=as_of, sentiment_obs=s)
    assert r1.features.values == r2.features.values
    identity = DatabaseIdentity(account_key="PKOF", brokerage_account_id="A1",
                               environment="paper", owner="o")
    db = TradingDatabase.open(AccountDatabase(root=tmp_path, expected=identity), now_ns=1)
    AnalyticalPipeline.persist(r1, db, key="sv-AAPL")
    loaded = AnalyticalPipeline.load(db, account_key="PKOF", key="sv-AAPL")
    db.close()
    assert loaded.sentiment_feature_used is True
    assert loaded.features.values == r1.features.values
