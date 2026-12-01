"""M9.11 — in-session ATPI shadow runtime service (directive §53/§54/§56).

The service runs one bounded shadow-inference pass over a symbol set, journaling an immutable
prediction per symbol. It never submits orders and is fail-isolated per symbol. Tested with a fake
bar loader + dummy model so no live data or MLX is required.
"""
from __future__ import annotations

import json

import numpy as np

from cengine.alpha.temporal.runtime_service import ATPIRuntimeService


class _DummyModel:
    model_id = "atpi_shadow"
    model_version = "test-1"

    def recommend(self, bars, *, now_ns):
        from cengine.alpha.temporal.shadow_inference import ATPIRecommendation, Disposition
        return ATPIRecommendation(
            recommendation_id="r", symbol=bars.get("symbol", "?"), decision_timestamp=now_ns,
            event_timestamp=now_ns, availability_timestamp=now_ns, model_id=self.model_id,
            model_version=self.model_version, feature_version="v", prediction_horizon=12,
            reference_price=float(bars["c"][-1]), expected_return=-0.0005, return_quantiles={},
            favorable_barrier_probability=0.2, adverse_or_timeout_probability=0.8,
            expected_cost=0.0008, expected_net_utility=-0.0013, uncertainty=0.004,
            recommendation=Disposition.ABSTAIN.value, abstention_reason="neg_utility",
            expiration_timestamp=now_ns + 1, data_quality={})


def _fake_loader(symbol, timeframe="5Min", **kw):
    n = 200
    ts = np.arange(n, dtype=np.int64) * 300_000_000_000
    c = 100 + np.cumsum(np.random.default_rng(abs(hash(symbol)) % 1000).normal(0, 0.1, n))
    return {"o": c, "h": c + 0.1, "l": c - 0.1, "c": c, "v": np.ones(n), "ts": ts,
            "avail_ts": ts + 300_000_000_000, "symbol": symbol, "timeframe": timeframe}


def test_run_once_journals_one_prediction_per_symbol(tmp_path):
    jp = tmp_path / "pred.jsonl"
    svc = ATPIRuntimeService(symbols=["AAA", "BBB", "CCC"], model=_DummyModel(),
                             journal_path=jp, loader=_fake_loader, now_ns_fn=lambda: 10**15)
    summary = svc.run_once()
    assert summary["journaled"] == 3
    assert summary["by_disposition"].get("ABSTAIN") == 3
    assert summary["orders_submitted"] == 0           # ATPI NEVER submits orders
    lines = jp.read_text().strip().splitlines()
    assert len(lines) == 3
    assert json.loads(lines[0])["shadow_only"] is True


def test_per_symbol_failure_is_isolated(tmp_path):
    def _bad_loader(symbol, timeframe="5Min", **kw):
        if symbol == "BBB":
            raise RuntimeError("loader blew up for BBB")
        return _fake_loader(symbol, timeframe)
    svc = ATPIRuntimeService(symbols=["AAA", "BBB", "CCC"], model=_DummyModel(),
                             journal_path=tmp_path / "p.jsonl", loader=_bad_loader,
                             now_ns_fn=lambda: 10**15)
    summary = svc.run_once()                            # must not raise
    assert summary["journaled"] == 2                    # AAA, CCC succeed; BBB isolated
    assert summary["errors"] == 1


def test_symbol_cap_bounds_work(tmp_path):
    svc = ATPIRuntimeService(symbols=[f"S{i}" for i in range(100)], model=_DummyModel(),
                             journal_path=tmp_path / "p.jsonl", loader=_fake_loader,
                             now_ns_fn=lambda: 10**15, max_symbols=10)
    summary = svc.run_once()
    assert summary["journaled"] == 10                   # capped


def test_no_order_surface():
    svc = ATPIRuntimeService(symbols=["AAA"], model=_DummyModel(), journal_path="/tmp/x.jsonl",
                             loader=_fake_loader)
    for attr in ("submit", "submit_order", "execute", "broker", "order_manager", "router"):
        assert not hasattr(svc, attr)
