"""M9.9 — ATPI shadow inference contract + abstention + fail-closed safety (directive §29/§33/§56).

ATPI is advisory/shadow-only: it produces recommendations with explicit dispositions and NEVER emits
broker orders (it has no order/broker dependency by construction). Disposition logic is tested with
injected dummy predictors (no MLX needed).
"""
from __future__ import annotations

import numpy as np

from cengine.alpha.temporal.shadow_inference import (
    ATPIRecommendation,
    ATPIShadowModel,
    Disposition,
)


class _DummyClf:
    def __init__(self, p=0.3):
        self._p = p

    def predict(self, X):
        return np.full(len(X), self._p, dtype=np.float32)


class _DummyQuant:
    def __init__(self, med=-0.0005):
        self._med = med

    def predict(self, X):
        return np.full(len(X), self._med, dtype=np.float32)

    def predict_with_uncertainty(self, X):
        return self.predict(X), np.full(len(X), 0.004, dtype=np.float32)

    def predict_downside(self, X):
        return np.full(len(X), self._med - 0.004, dtype=np.float32)


def _bars(n=200, last_ns=1_000_000_000_000):
    rng = np.random.default_rng(0)
    c = 100 + np.cumsum(rng.normal(0, 0.1, n))
    o = c + rng.normal(0, 0.02, n)
    h = np.maximum(o, c) + np.abs(rng.normal(0, 0.05, n))
    low = np.minimum(o, c) - np.abs(rng.normal(0, 0.05, n))
    ts = (np.arange(n, dtype=np.int64) * 300_000_000_000) + last_ns - n * 300_000_000_000
    return {"o": o, "h": h, "l": low, "c": c, "v": np.abs(rng.normal(1e5, 1e4, n)),
            "ts": ts, "avail_ts": ts + 300_000_000_000, "symbol": "TEST", "timeframe": "5Min"}


def _model(**kw):
    return ATPIShadowModel(classifier=_DummyClf(kw.pop("p", 0.3)),
                           quantile=_DummyQuant(kw.pop("med", -0.0005)),
                           model_id="atpi_shadow", model_version="test-1",
                           horizon_bars=12, **kw)


def test_recommendation_contract_fields():
    m = _model()
    b = _bars()
    rec = m.recommend(b, now_ns=int(b["avail_ts"][-1]))
    assert isinstance(rec, ATPIRecommendation)
    for f in ("recommendation_id", "symbol", "decision_timestamp", "model_id", "model_version",
              "feature_version", "prediction_horizon", "reference_price", "expected_return",
              "return_quantiles", "favorable_barrier_probability", "expected_net_utility",
              "uncertainty", "recommendation", "expiration_timestamp", "data_quality"):
        assert hasattr(rec, f), f
    assert rec.recommendation in {d.value for d in Disposition}


def test_abstains_when_utility_negative():
    # negative expected return + cost => negative utility => ABSTAIN (NO_TRADE)
    rec = _model(med=-0.001).recommend(_bars(), now_ns=int(_bars()["avail_ts"][-1]))
    assert rec.recommendation == Disposition.ABSTAIN.value
    assert rec.expected_net_utility < 0


def test_recommends_only_when_utility_positive():
    # strongly positive expected return beats cost+risk => RECOMMEND
    b = _bars()
    rec = _model(med=0.02, p=0.9).recommend(b, now_ns=int(b["avail_ts"][-1]))
    assert rec.recommendation == Disposition.RECOMMEND.value
    assert rec.expected_net_utility > 0


def test_insufficient_data_short_history():
    b = _bars(n=30)
    rec = _model().recommend(b, now_ns=int(b["avail_ts"][-1]))
    assert rec.recommendation == Disposition.INSUFFICIENT_DATA.value


def test_stale_feed():
    b = _bars()
    # now far after the last bar's availability
    rec = _model(max_age_ns=60_000_000_000).recommend(b, now_ns=int(b["avail_ts"][-1]) + 10 * 3600 * 1_000_000_000)
    assert rec.recommendation == Disposition.STALE.value


def test_model_unavailable_fails_closed():
    m = ATPIShadowModel(classifier=None, quantile=None, model_id="x", model_version="v", horizon_bars=12)
    rec = m.recommend(_bars(), now_ns=int(_bars()["avail_ts"][-1]))
    assert rec.recommendation == Disposition.MODEL_UNAVAILABLE.value


def test_never_exposes_order_submission():
    # structural safety: the shadow model has no order/broker submission surface
    m = _model()
    for attr in ("submit", "submit_order", "place_order", "execute", "broker", "order_manager"):
        assert not hasattr(m, attr)


def test_journal_is_append_only(tmp_path):
    from cengine.alpha.temporal.shadow_inference import journal_recommendation
    jp = tmp_path / "atpi_predictions.jsonl"
    b = _bars()
    r1 = _model().recommend(b, now_ns=int(b["avail_ts"][-1]))
    journal_recommendation(r1, jp)
    journal_recommendation(r1, jp)
    lines = jp.read_text().strip().splitlines()
    assert len(lines) == 2                      # append-only, never overwrites
    import json
    rec = json.loads(lines[0])
    assert rec["model_id"] == "atpi_shadow"
