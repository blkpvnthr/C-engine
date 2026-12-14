"""PF10 §1 — native RiskEngine simulation integration: the mandated verification checklist."""
from __future__ import annotations

import time

import pytest

from cengine.backtesting.risk_gate import SimulatedRiskGate

native = pytest.importorskip("_cengine_native")  # these tests require the compiled native extension
P = 1_000_000  # $100 in money-ticks (scale 10_000)


def _gate():
    g = SimulatedRiskGate()
    assert g.available
    return g


def _now():
    return time.time_ns()


def test_valid_order_accepted():
    d = _gate().evaluate(symbol="AAPL", side="buy", quantity_shares=10, mark_price_ticks=P,
                         now_ns=_now(), cash_ticks=100 * P, buying_power_ticks=100 * P,
                         equity_ticks=100 * P)
    assert d.accepted and d.source == "native"


def test_buying_power_restriction_rejects():
    d = _gate().evaluate(symbol="AAPL", side="buy", quantity_shares=10, mark_price_ticks=P,
                         now_ns=_now(), cash_ticks=0, buying_power_ticks=0, equity_ticks=0)
    assert not d.accepted and "buying power" in d.reason.lower()


def test_long_only_oversell_rejected_structurally():
    # native permits shorts; the gate enforces the program's long-only invariant before delegating
    d = _gate().evaluate(symbol="AAPL", side="sell", quantity_shares=20, mark_price_ticks=P,
                         now_ns=_now(), cash_ticks=100 * P, buying_power_ticks=100 * P,
                         equity_ticks=100 * P, holdings={"AAPL": (10, P)})
    assert not d.accepted and d.source == "structural_long_only"


def test_valid_reducing_sell_accepted():
    d = _gate().evaluate(symbol="AAPL", side="sell", quantity_shares=5, mark_price_ticks=P,
                         now_ns=_now(), cash_ticks=100 * P, buying_power_ticks=100 * P,
                         equity_ticks=100 * P, holdings={"AAPL": (10, P)})
    assert d.accepted and d.source == "native"


def test_stale_market_data_rejected():
    # A quote lagging the decision clock by 10s must be rejected by the native max-age check.
    d = _gate().evaluate(symbol="AAPL", side="buy", quantity_shares=10, mark_price_ticks=P,
                         now_ns=_now(), cash_ticks=100 * P, buying_power_ticks=100 * P,
                         equity_ticks=100 * P, quote_age_ns=10_000_000_000)
    assert not d.accepted and "age" in d.reason.lower()


def test_fresh_quote_not_stale():
    d = _gate().evaluate(symbol="AAPL", side="buy", quantity_shares=10, mark_price_ticks=P,
                         now_ns=_now(), cash_ticks=100 * P, buying_power_ticks=100 * P,
                         equity_ticks=100 * P, quote_age_ns=0)
    assert d.accepted


def test_deterministic_decisions():
    kw = dict(symbol="AAPL", side="buy", quantity_shares=7, mark_price_ticks=P, now_ns=_now(),
              cash_ticks=100 * P, buying_power_ticks=100 * P, equity_ticks=100 * P)
    a = _gate().evaluate(**kw)
    b = _gate().evaluate(**kw)
    assert (a.accepted, a.reason, a.source) == (b.accepted, b.reason, b.source)


def test_fail_closed_when_native_unavailable():
    g = SimulatedRiskGate()
    object.__setattr__(g, "available", False)  # simulate missing native authority
    d = g.evaluate(symbol="AAPL", side="buy", quantity_shares=1, mark_price_ticks=P, now_ns=_now(),
                   cash_ticks=100 * P, buying_power_ticks=100 * P, equity_ticks=100 * P)
    assert not d.accepted and d.source == "native_unavailable"
