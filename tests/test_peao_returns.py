"""PEAO-M1 returns primitives — time-weighted and cash-flow-adjusted return.

The engine has no time-weighted or cash-flow-adjusted return anywhere (reconciliation gap
G3); all equity figures are raw point-in-time snapshots that conflate P&L with capital flows.
These primitives close that gap. Every fixture here is hand-constructed so the expected value
can be verified by hand, and every honesty gate (non-positive capital base, empty series,
unusable flows) is asserted explicitly — missing/ill-defined is never silently a zero return.

Pure numpy/CPU math; there are no GPU paths to guard.
"""

from __future__ import annotations

import math

import pytest

from cengine.peao.returns import (
    CashFlow,
    linked_time_weighted_return,
    modified_dietz_return,
)


# --------------------------------------------------------------------------------------
# modified_dietz_return
# --------------------------------------------------------------------------------------

def test_modified_dietz_no_flows_is_simple_return() -> None:
    # $10,000 -> $11,000 with no external flow is a plain +10%.
    r = modified_dietz_return(begin_value=10_000.0, end_value=11_000.0, flows=[])
    assert r == pytest.approx(0.10)


def test_modified_dietz_midperiod_flow_is_weighted_out() -> None:
    # BMV 1000, EMV 1100, a +100 deposit halfway through (weight 0.5).
    # r = (1100 - 1000 - 100) / (1000 + 100*0.5) = 0 / 1050 = 0.0 exactly.
    r = modified_dietz_return(
        begin_value=1_000.0,
        end_value=1_100.0,
        flows=[CashFlow(weight=0.5, amount=100.0)],
    )
    assert r == pytest.approx(0.0, abs=1e-12)


def test_modified_dietz_end_of_period_flow_has_zero_weight_in_denominator() -> None:
    # A deposit at the very end (weight 0) adds to EMV but contributes nothing to the
    # average capital base: r = (1100 - 1000 - 100) / (1000 + 0) = 0 / 1000 = 0.
    r = modified_dietz_return(
        begin_value=1_000.0,
        end_value=1_100.0,
        flows=[CashFlow(weight=0.0, amount=100.0)],
    )
    assert r == pytest.approx(0.0, abs=1e-12)


def test_modified_dietz_withdrawal_is_signed() -> None:
    # BMV 1000, a -200 withdrawal at mid period, EMV 850 => the account actually MADE money.
    # r = (850 - 1000 - (-200)) / (1000 + (-200)*0.5) = 50 / 900 = 0.055555...
    r = modified_dietz_return(
        begin_value=1_000.0,
        end_value=850.0,
        flows=[CashFlow(weight=0.5, amount=-200.0)],
    )
    assert r == pytest.approx(50.0 / 900.0)


def test_modified_dietz_nonpositive_base_returns_none_not_zero() -> None:
    # A zero/negative average capital base is undefined, never a silent 0% return.
    assert modified_dietz_return(begin_value=0.0, end_value=100.0, flows=[]) is None
    assert (
        modified_dietz_return(
            begin_value=100.0,
            end_value=50.0,
            flows=[CashFlow(weight=1.0, amount=-200.0)],
        )
        is None
    )


# --------------------------------------------------------------------------------------
# linked_time_weighted_return
# --------------------------------------------------------------------------------------

def test_twr_no_flows_chains_to_total_return() -> None:
    # Monotonic equity path, no flows => TWR equals the simple end/begin - 1.
    equities = [100.0, 105.0, 110.0, 121.0]
    r = linked_time_weighted_return(equities=equities, flows=[])
    assert r == pytest.approx(0.21)


def test_twr_neutralizes_a_large_deposit() -> None:
    # Canonical example: +10% on $100 -> $110, then a +$900 deposit -> $1010,
    # then +10% -> $1111. A naive (end-begin)/begin would read +1011%; TWR reads the
    # true manager performance: 1.10 * 1.10 - 1 = 0.21.
    # Equity series is sampled once per sub-period boundary; the deposit occurs between
    # index 1 (pre-flow $110) and the start of the next sub-period ($1010).
    equities = [100.0, 110.0, 1010.0, 1111.0]
    flows = [CashFlow(index=2, amount=900.0)]  # +900 applied entering sample index 2
    r = linked_time_weighted_return(equities=equities, flows=flows)
    assert r == pytest.approx(0.21, rel=1e-9)


def test_twr_handles_withdrawal_between_subperiods() -> None:
    # $100 -> $110 (+10%), withdraw $60 -> $50, $50 -> $55 (+10%). TWR = 1.1*1.1 - 1 = 0.21.
    equities = [100.0, 110.0, 50.0, 55.0]
    flows = [CashFlow(index=2, amount=-60.0)]
    r = linked_time_weighted_return(equities=equities, flows=flows)
    assert r == pytest.approx(0.21, rel=1e-9)


def test_twr_empty_or_singleton_series_is_none() -> None:
    assert linked_time_weighted_return(equities=[], flows=[]) is None
    assert linked_time_weighted_return(equities=[100.0], flows=[]) is None


def test_twr_nonpositive_subperiod_base_is_none() -> None:
    # A sub-period that begins at <= 0 capital is undefined, never silently dropped.
    assert linked_time_weighted_return(equities=[0.0, 100.0], flows=[]) is None
