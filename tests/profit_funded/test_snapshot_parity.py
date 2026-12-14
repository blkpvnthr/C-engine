"""OPT1 — immutable economic snapshot: exact parity with the deepcopy clone+apply oracle."""
from __future__ import annotations

import random
from dataclasses import asdict

from cengine.profit_funded import (
    MONEY_SCALE,
    ActionType,
    CounterfactualEvaluator,
    DecisionContext,
    Fill,
    PositionLedger,
    ProposedAction,
    Split,
)
from cengine.profit_funded.snapshot import LedgerSnapshot
from cengine.quantity import Quantity

SEED = 20261213


def _t(d):
    return int(round(d * MONEY_SCALE))


def test_snapshot_captures_ledger_economic_state():
    led = PositionLedger("AAPL")
    led.apply(Fill("b1", 1, "buy", Quantity.from_shares(10), _t(10), fee_ticks=_t(0.5)))
    led.apply(Fill("s1", 2, "sell", Quantity.from_shares(3), _t(12)))
    snap = led.economic_snapshot()
    assert snap.remaining_quantity == led.remaining_quantity
    assert snap.remaining_cost_basis_ticks == led.remaining_cost_basis_ticks
    assert snap.cumulative_net_realized_ticks == led.cumulative_net_realized_ticks
    assert snap.theoretical_average == led.theoretical_average
    assert snap.net_unrecovered_capital_ticks == led.net_unrecovered_capital_ticks


def test_snapshot_with_fill_matches_clone_apply_oracle():
    led = PositionLedger("AAPL")
    led.apply(Fill("b1", 1, "buy", Quantity.from_shares(10), _t(10)))
    # oracle: deepcopy clone + apply
    oracle = led.clone()
    oracle.apply(Fill("__cf__x", 2, "buy", Quantity.from_shares(5), _t(20)))
    # snapshot path
    snap = led.economic_snapshot().with_fill("buy", Quantity.from_shares(5), _t(20), 0)
    assert snap.remaining_quantity == oracle.remaining_quantity
    assert snap.remaining_cost_basis_ticks == oracle.remaining_cost_basis_ticks
    assert snap.theoretical_average == oracle.theoretical_average


def _random_ledger(rng, with_corporate_action=False):
    led = PositionLedger("SIM")
    seq = 0
    held = 0
    for _ in range(rng.randint(1, 10)):
        seq += 1
        if held > 0 and rng.random() < 0.4:
            units = rng.randint(1, held)
            led.apply(Fill(f"s{seq}", seq, "sell", Quantity.from_units(units),
                           rng.randint(1, 5_000_000)))
            held -= units
            if held == 0:
                break
        else:
            units = rng.randint(1, 40_000_000_000)
            led.apply(Fill(f"b{seq}", seq, "buy", Quantity.from_units(units),
                           rng.randint(1, 5_000_000), fee_ticks=rng.randint(0, 3_000)))
            held += units
    if with_corporate_action and held > 0:
        seq += 1
        led.apply(Split(f"sp{seq}", seq, numerator=2, denominator=1))
    return led


def test_cte_snapshot_path_exactly_matches_oracle_randomized():
    rng = random.Random(SEED)
    fast = CounterfactualEvaluator(use_snapshot=True)
    oracle = CounterfactualEvaluator(use_snapshot=False)
    actions = [
        ProposedAction(ActionType.ADD, Quantity.from_shares(2)),
        ProposedAction(ActionType.TRIM, Quantity.from_shares(1)),
        ProposedAction(ActionType.LIQUIDATE),
        ProposedAction(ActionType.REPLACE),
    ]
    for _ in range(300):
        led = _random_ledger(rng, with_corporate_action=rng.random() < 0.3)
        if led.is_closed or led.remaining_quantity.units == 0:
            continue
        mark = rng.randint(1, 6_000_000)
        ctx = DecisionContext(
            mark_price_ticks=mark, available_cash_ticks=rng.randint(0, 5_000_000),
            entry_cost_bps=rng.choice([0, 1, 5]), exit_cost_bps=rng.choice([0, 1, 5]),
            fixed_cost_ticks=rng.choice([0, 10_000]), spread_ticks=rng.choice([0, 500]),
            tail_loss_fraction=rng.choice([0.0, 0.1, 0.2]),
            expected_return_per_share_ticks=rng.randint(-20_000, 20_000),
            challenger_price_ticks=rng.randint(1, 3_000_000),
            challenger_quantity=Quantity.from_shares(rng.randint(1, 3)),
            challenger_expected_return_ticks=rng.randint(0, 50_000))
        for act in actions:
            # TRIM qty must not exceed holdings; clamp for validity
            if act.action is ActionType.TRIM and act.quantity.units > led.remaining_quantity.units:
                continue
            f = fast.evaluate(led, ctx, act)
            o = oracle.evaluate(led, ctx, act)
            assert asdict(f.projected) == asdict(o.projected), (act.action, f.rationale)
            assert asdict(f.hold) == asdict(o.hold)
            assert f.improves == o.improves


def test_snapshot_path_does_not_mutate_authoritative_ledger():
    led = PositionLedger("AAPL")
    led.apply(Fill("b1", 1, "buy", Quantity.from_shares(10), _t(10)))
    before = led.state_snapshot()
    CounterfactualEvaluator(use_snapshot=True).evaluate(
        led, DecisionContext(mark_price_ticks=_t(12), available_cash_ticks=_t(10_000)),
        ProposedAction(ActionType.ADD, Quantity.from_shares(5)))
    assert led.state_snapshot() == before


def test_snapshot_is_immutable():
    import dataclasses

    import pytest
    snap = LedgerSnapshot.from_ledger(_random_ledger(random.Random(1)))
    with pytest.raises(dataclasses.FrozenInstanceError):
        snap.qty_units = 123  # frozen
