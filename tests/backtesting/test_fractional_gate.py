"""§4 — fractional-share execution: the native RiskEngine (whole-share, integer intents) gates a
fractional order by its EXACT notional, never by reconstructing risk logic. A fractional buy whose
notional fits buying power is approved even when a single whole share would NOT — proving the gate
evaluates the true fractional notional, not a 1-share proxy."""
from __future__ import annotations

import time

import pytest

from cengine.backtesting.risk_gate import SimulatedRiskGate
from cengine.quantity import Quantity

pytest.importorskip("_cengine_native")
P = 1_000_000  # $100 in money-ticks


def _gate():
    g = SimulatedRiskGate()
    assert g.available
    return g


def _now():
    return time.time_ns()


def test_fractional_buy_gated_by_exact_notional_approves_subshare():
    # buying power $50; one whole share is $100 (would be rejected); 0.25 share = $25 fits.
    frac = Quantity.parse("0.25")
    d = _gate().evaluate(symbol="AAPL", side="buy", quantity_shares=1, mark_price_ticks=P,
                         now_ns=_now(), cash_ticks=50 * 10_000, buying_power_ticks=50 * 10_000,
                         equity_ticks=50 * 10_000, fractional_quantity=frac)
    assert d.accepted and d.source == "native"


def test_fractional_buy_rejected_when_even_fraction_exceeds_buying_power():
    # buying power $10; 0.25 share = $25 still does not fit -> native rejects on buying power.
    frac = Quantity.parse("0.25")
    d = _gate().evaluate(symbol="AAPL", side="buy", quantity_shares=1, mark_price_ticks=P,
                         now_ns=_now(), cash_ticks=10 * 10_000, buying_power_ticks=10 * 10_000,
                         equity_ticks=10 * 10_000, fractional_quantity=frac)
    assert not d.accepted and "buying power" in d.reason.lower()


def test_whole_quantity_path_unchanged_when_no_fractional():
    # Regression: omitting fractional_quantity preserves the existing whole-share behavior.
    d = _gate().evaluate(symbol="AAPL", side="buy", quantity_shares=10, mark_price_ticks=P,
                         now_ns=_now(), cash_ticks=100 * P, buying_power_ticks=100 * P,
                         equity_ticks=100 * P)
    assert d.accepted and d.source == "native"


def test_fractional_execution_keeps_small_account_active(tmp_path):
    """§4 remediation: a tiny natively-gated account that STARVED under whole-share sizing stays
    active with fractional execution — buys occur and 'not_viable: rounds_to_zero_shares' collapses."""
    import pandas as pd

    from cengine.backtesting.demo import run_integration_demo, synthetic_bars
    from cengine.backtesting.risk_gate import SimulatedRiskGate
    bars = {"EXP": synthetic_bars(40, 400, 20, 0.3, 0.0)}   # $400 stock, $300 account -> sub-share
    bench = synthetic_bars(40, 400, 20, 0.3, 0.0)

    def _funnel(frac):
        out = tmp_path / ("frac" if frac else "whole")
        run_integration_demo(str(out), account_id="T", starting_equity_dollars=300.0,
                             symbol_bars=bars, benchmark_bars=bench, git_commit="c", created_ns=1,
                             risk_gate=SimulatedRiskGate(), record_funnel=True,
                             allow_fractional=frac)
        return pd.read_parquet(out / "decision_funnel.parquet")

    whole = _funnel(False)
    frac = _funnel(True)
    # whole-share mode: every up-day floors to zero shares -> no buys
    assert (whole["outcome"] == "buy").sum() == 0
    assert (whole["outcome"] == "not_viable").sum() > 0
    # fractional mode: the account actually enters positions
    assert (frac["outcome"] == "buy").sum() > 0
