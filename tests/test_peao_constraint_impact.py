"""PEAO-M1 execution-constraint impact (directive §4; reconciliation gaps G5/G6).

The engine is effectively whole-share (fractional capability is dead data) and enforces an
ABSOLUTE ``min_trade_notional_ticks`` floor and account-size-agnostic risk caps. This models
the purely-mechanical consequence of those constraints at different equity levels — no live
data needed — to quantify how structurally disadvantaged a small ($821) account is versus a
large ($10,000) one on the SAME target allocation. Every fixture is hand-verifiable.
"""

from __future__ import annotations

import pytest

from cengine.peao.constraint_impact import quantize_allocation


def test_small_account_cannot_afford_one_whole_share_of_a_high_priced_name() -> None:
    # $821 account, 20% target in a $500 stock -> intended $164.20, but floor(164.2/500) = 0
    # shares: the position is effectively EXCLUDED by whole-share rounding alone.
    r = quantize_allocation(equity=821.0, price=500.0, target_weight=0.20,
                            min_notional=0.0, fractionable=False)
    assert r.intended_notional == pytest.approx(164.20)
    assert r.shares == 0
    assert r.deployed_notional == pytest.approx(0.0)
    assert r.excluded is True
    assert r.cash_drag == pytest.approx(1.0)  # 100% of the intended allocation lost


def test_large_account_deploys_the_same_allocation_cleanly() -> None:
    # $10,000 account, same 20% target in the $500 stock -> 4 whole shares = $2,000, no drag.
    r = quantize_allocation(equity=10_000.0, price=500.0, target_weight=0.20,
                            min_notional=0.0, fractionable=False)
    assert r.intended_notional == pytest.approx(2_000.0)
    assert r.shares == 4
    assert r.deployed_notional == pytest.approx(2_000.0)
    assert r.excluded is False
    assert r.cash_drag == pytest.approx(0.0)


def test_min_notional_floor_excludes_small_allocations() -> None:
    # $821 account, 1% target -> intended $8.21, below a $1,000 absolute min-notional floor.
    r = quantize_allocation(equity=821.0, price=50.0, target_weight=0.01,
                            min_notional=1_000.0, fractionable=False)
    assert r.excluded is True
    assert r.exclusion_reason == "below_min_notional"
    assert r.deployed_notional == pytest.approx(0.0)


def test_near_integer_share_count_does_not_lose_a_whole_share_to_float_error() -> None:
    # A float-epsilon shortfall below an exact share boundary (e.g. 0.04999999999999999 weight
    # that should be 0.05) must not drop a whole share: 9.9999999998 shares -> 10, not 9.
    weight = 0.2 + (0.05 - 0.2) * 1.0  # == 0.04999999999999999 in IEEE-754, not exactly 0.05
    r = quantize_allocation(equity=100_000.0, price=500.0, target_weight=weight,
                            min_notional=0.10, fractionable=False)
    assert r.shares == 10
    assert r.cash_drag == pytest.approx(0.0, abs=1e-9)


def test_fractional_capability_removes_the_small_account_penalty() -> None:
    # Same $821 / $500 / 20% case but WITH fractional orders: full $164.20 deployed, no drag.
    r = quantize_allocation(equity=821.0, price=500.0, target_weight=0.20,
                            min_notional=0.0, fractionable=True)
    assert r.shares == pytest.approx(164.20 / 500.0)
    assert r.deployed_notional == pytest.approx(164.20)
    assert r.excluded is False
    assert r.cash_drag == pytest.approx(0.0)
