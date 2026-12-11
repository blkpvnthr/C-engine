"""PEAO-M3 multi-equity simulation lab (directive §6).

Wraps the mature ``cengine.alpha.portfolio_replay`` across an initial-equity grid and runs the
mandatory A/B/C/D controlled experiment ($821/$10k x paper/live). These unit tests use small
synthetic bars to exercise the HARNESS MECHANICS only — they make no performance claim; the
genuine-data run is a separate reported artifact. The fixtures are priced so the verified M1
whole-share self-exclusion appears in-sim, and so the M2 fractional policy is shown to relieve
it — the M1 -> M2 -> M3 thread, end to end.
"""

from __future__ import annotations

import numpy as np

from cengine.peao.policy import (
    EquityConditionedPolicy,
    MandatoryConstraints,
    PolicyCoefficients,
)
from cengine.peao.simulation_lab import (
    LIVE_SMALL_PROFILE,
    PAPER_PROFILE,
    run_controlled_experiment,
    run_equity_sweep,
)


def _flat_bars(price: float, n: int = 200) -> dict:
    ts = np.arange(n, dtype=np.int64) * 60_000_000_000 + 1_700_000_000_000_000_000
    arr = np.full(n, price, dtype=np.float64)
    return {"ts": ts, "o": arr.copy(), "h": arr.copy(), "l": arr.copy(), "c": arr.copy()}


def _fixture(price: float = 500.0):
    bars = {"XYZ": _flat_bars(price)}
    entries = {"XYZ": [10, 30, 50, 70, 90, 110, 130]}
    return bars, entries


def _policy() -> EquityConditionedPolicy:
    return EquityConditionedPolicy(
        account_id="account01", version=1, created_ns=0,
        coefficients=PolicyCoefficients(), constraints=MandatoryConstraints(),
    )


def test_sweep_returns_one_point_per_equity_with_matching_initial_capital() -> None:
    bars, entries = _fixture()
    pts = run_equity_sweep(bars, entries, equities=[821.0, 10_000.0, 100_000.0],
                           profile=PAPER_PROFILE)
    assert [p.equity for p in pts] == [821.0, 10_000.0, 100_000.0]
    assert all(p.config_initial_capital == p.equity for p in pts)


def test_baseline_uses_whole_share_and_engine_default_sizing() -> None:
    bars, entries = _fixture()
    pts = run_equity_sweep(bars, entries, equities=[10_000.0], profile=PAPER_PROFILE)
    assert pts[0].allow_fractional is False
    assert pts[0].capital_fraction_per_position == 0.10  # engine default


def test_small_account_whole_share_self_exclusion_appears_in_sim() -> None:
    # $500 names, baseline whole-share. At $821 every entry rounds to 0 shares -> all skipped.
    # At $10,000 the same entries are affordable -> trades taken. This is the M1 mechanism in-sim.
    bars, entries = _fixture(price=500.0)
    small = run_equity_sweep(bars, entries, equities=[821.0], profile=PAPER_PROFILE)[0]
    large = run_equity_sweep(bars, entries, equities=[10_000.0], profile=PAPER_PROFILE)[0]
    assert small.n_trades_taken == 0
    assert small.n_skipped_no_capital == small.n_entry_signals
    assert large.n_trades_taken > 0


def test_optimized_fractional_policy_relieves_small_account_exclusion() -> None:
    # Same $821 account, but the M2 policy recommends fractional at $821/$500 -> trades taken
    # where the whole-share baseline took none.
    bars, entries = _fixture(price=500.0)
    baseline = run_equity_sweep(bars, entries, equities=[821.0], profile=PAPER_PROFILE)[0]
    optimized = run_equity_sweep(bars, entries, equities=[821.0], profile=PAPER_PROFILE,
                                 policy=_policy(), typical_price=500.0)[0]
    assert baseline.n_trades_taken == 0
    assert optimized.allow_fractional is True
    assert optimized.n_trades_taken > 0


def test_controlled_experiment_abcd_identical_data_and_scenarios() -> None:
    bars, entries = _fixture()
    exp = run_controlled_experiment(bars, entries, policy=_policy(), typical_price=500.0)
    assert set(exp.keys()) == {"A", "B", "C", "D"}
    assert exp["A"]["baseline"].equity == 821.0 and exp["A"]["baseline"].execution_profile == "paper"
    assert exp["B"]["baseline"].equity == 821.0 and exp["B"]["baseline"].execution_profile == "live"
    assert exp["C"]["baseline"].equity == 10_000.0 and exp["C"]["baseline"].execution_profile == "paper"
    assert exp["D"]["baseline"].equity == 10_000.0 and exp["D"]["baseline"].execution_profile == "live"
    # Each cell carries both a baseline and an independently-optimized result.
    assert all("optimized" in cell for cell in exp.values())


def test_live_profile_costs_at_least_as_much_as_paper() -> None:
    assert LIVE_SMALL_PROFILE.cost_frac >= PAPER_PROFILE.cost_frac


def test_sweep_is_deterministic() -> None:
    bars, entries = _fixture()
    a = run_equity_sweep(bars, entries, equities=[10_000.0], profile=PAPER_PROFILE)[0]
    b = run_equity_sweep(bars, entries, equities=[10_000.0], profile=PAPER_PROFILE)[0]
    assert a == b
