"""M9.10 — failure isolation (directive §36 / Gate H).

ATPI is advisory and must fail CLOSED: any inference error is contained and returns a safe disposition
rather than propagating. ATPI holds no order/broker/risk surface, so it cannot disable or delay the
native protective path.
"""
from __future__ import annotations

import numpy as np

from cengine.alpha.temporal.shadow_inference import ATPIShadowModel, Disposition


class _Raising:
    def predict(self, X):
        raise RuntimeError("simulated model blow-up")

    def predict_with_uncertainty(self, X):
        raise RuntimeError("boom")

    def predict_downside(self, X):
        raise RuntimeError("boom")


def _bars(n=200):
    rng = np.random.default_rng(0)
    c = 100 + np.cumsum(rng.normal(0, 0.1, n))
    o = c + rng.normal(0, 0.02, n)
    h = np.maximum(o, c) + 0.05
    low = np.minimum(o, c) - 0.05
    ts = np.arange(n, dtype=np.int64) * 300_000_000_000
    return {"o": o, "h": h, "l": low, "c": c, "v": np.ones(n), "ts": ts,
            "avail_ts": ts + 300_000_000_000, "symbol": "TEST", "timeframe": "5Min"}


def test_prediction_error_is_contained_not_raised():
    m = ATPIShadowModel(classifier=_Raising(), quantile=_Raising(),
                        model_id="x", model_version="v", horizon_bars=12)
    b = _bars()
    rec = m.recommend(b, now_ns=int(b["avail_ts"][-1]))   # must NOT raise
    assert rec.recommendation in (Disposition.MODEL_UNAVAILABLE.value, Disposition.INVALID.value)


def test_atpi_holds_no_execution_authority():
    import cengine.alpha.temporal.shadow_inference as mod
    # the module exposes no broker/order/risk-authority symbol
    for forbidden in ("OrderManager", "submit_order", "RiskEngine", "AlpacaExecutionVenue"):
        assert not hasattr(mod, forbidden)
    m = ATPIShadowModel(classifier=None, quantile=None, model_id="x", model_version="v", horizon_bars=12)
    for attr in ("submit", "execute", "broker", "order_manager", "risk_engine"):
        assert not hasattr(m, attr)
