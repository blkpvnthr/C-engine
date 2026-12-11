"""PEAO-M2 equity-conditioned policy (directive §5).

The directive forbids hardcoded account-size categories and requires a *continuous* mapping
``policy = f(equity, ...)`` bounded by the existing mandatory risk constraints. These tests
pin the structural invariants of that mapping — they make NO performance claim (the mapping's
coefficients are optimized out-of-sample in M4; here we only prove the machinery is continuous,
monotone where economically unambiguous, hard-clamped to mandatory limits, and grounded in the
verified M1 whole-share mechanism). Every fixture is hand-verifiable.
"""

from __future__ import annotations

import pytest

from cengine.peao.policy import (
    EquityConditionedPolicy,
    MandatoryConstraints,
    PolicyCoefficients,
)


def _policy(**mand) -> EquityConditionedPolicy:
    return EquityConditionedPolicy(
        account_id="account01",
        version=1,
        created_ns=0,
        coefficients=PolicyCoefficients(),
        constraints=MandatoryConstraints(**mand),
    )


def test_mapping_is_continuous_in_equity() -> None:
    # A $1 change in equity must not jump the continuous parameters (no tier cliffs).
    p = _policy()
    a = p.resolve(821.0)
    b = p.resolve(822.0)
    assert abs(a.max_position_weight - b.max_position_weight) < 1e-3
    assert abs(a.target_capital_utilization - b.target_capital_utilization) < 1e-3
    assert abs(a.cash_reserve_fraction - b.cash_reserve_fraction) < 1e-3


def test_position_count_is_monotone_nondecreasing_in_equity() -> None:
    # More capital can feasibly support >= as many concurrent positions, never fewer.
    p = _policy()
    counts = [p.resolve(e).max_concurrent_positions for e in (100, 500, 821, 2500, 10_000, 100_000)]
    assert counts == sorted(counts)
    assert counts[0] >= 1  # never zero-able


def test_position_weight_is_monotone_nonincreasing_in_equity() -> None:
    # Small accounts are FORCED to concentrate (fewer feasible names); weight cap falls as
    # equity grows. Never rises with equity.
    p = _policy()
    weights = [p.resolve(e).max_position_weight for e in (100, 821, 2500, 10_000, 100_000)]
    assert weights == sorted(weights, reverse=True)


def test_resolved_weight_never_exceeds_mandatory_cap() -> None:
    # A tighter injected mandatory cap always wins over the mapping's preference.
    p = _policy(max_position_weight=0.10)
    for e in (100, 821, 1_000, 10_000, 100_000):
        assert p.resolve(e).max_position_weight <= 0.10 + 1e-12


def test_resolved_utilization_never_exceeds_mandatory_gross_cap() -> None:
    p = _policy(max_gross_exposure=0.5)
    for e in (100, 821, 10_000, 100_000):
        assert p.resolve(e).target_capital_utilization <= 0.5 + 1e-12


def test_fractional_recommended_for_small_account_on_high_priced_name() -> None:
    # $821 into a $500 name at the resolved weight incurs severe whole-share drag (M1) ->
    # fractional is recommended. A $100k account has no drag -> not required.
    p = _policy()
    assert p.recommends_fractional(equity=821.0, typical_price=500.0) is True
    assert p.recommends_fractional(equity=100_000.0, typical_price=500.0) is False


def test_resolve_is_deterministic() -> None:
    p = _policy()
    assert p.resolve(821.0) == p.resolve(821.0)
