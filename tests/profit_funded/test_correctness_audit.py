"""§2 pre-PF8 correctness audit — regression tests for the seven mandated invariants."""
from __future__ import annotations

import pytest

from cengine.profit_funded import (
    MONEY_SCALE,
    ActionType,
    CounterfactualEvaluator,
    DecisionContext,
    Fill,
    PositionLedger,
    ProfitProtectionPolicy,
    ProposedAction,
)
from cengine.profit_funded.counterfactual import COUNTERFACTUAL_ID_PREFIX
from cengine.profit_funded.ledger import CounterfactualOnAuthoritativeLedger
from cengine.quantity import Quantity


def _ticks(d):
    return int(round(d * MONEY_SCALE))


def _led(shares=10, price=10):
    led = PositionLedger("AAPL")
    led.apply(Fill("b1", 1, "buy", Quantity.from_shares(shares), _ticks(price)))
    return led


# 1. Mandatory risk reduction / liquidation cannot be vetoed by CTE expected-return estimates.
def test_mandatory_protective_exit_not_vetoed_by_cte():
    cte = CounterfactualEvaluator()
    pol = ProfitProtectionPolicy(cte)
    led = _led()
    # Context where the CTE would strongly PREFER to hold (big positive expected return, no tail).
    ctx = DecisionContext(mark_price_ticks=_ticks(10), expected_return_per_share_ticks=_ticks(100),
                          tail_loss_fraction=0.0)
    rec = pol.mandatory_protective_exit(led, ctx, reason="daily_loss_limit")
    assert rec.accept and rec.action is ActionType.LIQUIDATE
    assert "mandatory" in " ".join(rec.reasons).lower()


# 3. Executable break-even accounts for fixed AND proportional costs plus spread.
def test_executable_break_even_includes_fixed_and_proportional_and_spread():
    led = _led(shares=10, price=10)           # theoretical avg $10
    cte = CounterfactualEvaluator()
    prop_only = cte.evaluate(led, DecisionContext(mark_price_ticks=_ticks(10), exit_cost_bps=100),
                             ProposedAction(ActionType.HOLD)).hold.executable_break_even_ticks
    with_fixed = cte.evaluate(
        led, DecisionContext(mark_price_ticks=_ticks(10), exit_cost_bps=100,
                             fixed_cost_ticks=_ticks(1), spread_ticks=_ticks(0.05)),
        ProposedAction(ActionType.HOLD)).hold.executable_break_even_ticks
    assert with_fixed > prop_only   # fixed cost + spread push executable break-even higher


# 4. Counterfactual fills cannot mutate actual portfolio state (all action types).
@pytest.mark.parametrize("action", [ActionType.ADD, ActionType.TRIM, ActionType.LIQUIDATE,
                                    ActionType.RELOAD, ActionType.REPLACE])
def test_counterfactual_never_mutates_original(action):
    led = _led()
    before = led.state_snapshot()
    cte = CounterfactualEvaluator()
    ctx = DecisionContext(mark_price_ticks=_ticks(12), available_cash_ticks=_ticks(10_000),
                          challenger_price_ticks=_ticks(50),
                          challenger_quantity=Quantity.from_shares(1))
    qty = Quantity.from_shares(2) if action in (ActionType.ADD, ActionType.TRIM,
                                                ActionType.RELOAD) else None
    cte.evaluate(led, ctx, ProposedAction(action, qty))
    assert led.state_snapshot() == before


# 5. Hypothetical fills are distinguishable from confirmed executions and cannot hit a live ledger.
def test_counterfactual_fill_rejected_on_authoritative_ledger():
    led = _led()
    assert led._authoritative  # a real lifecycle ledger is authoritative
    cf_id = f"{COUNTERFACTUAL_ID_PREFIX}x"
    with pytest.raises(CounterfactualOnAuthoritativeLedger):
        led.apply(Fill(cf_id, 99, "buy", Quantity.from_shares(1), _ticks(10)))
    # but a clone (used by the CTE) is non-authoritative and accepts them
    assert not led.clone()._authoritative


# 6. REPLACE evaluates challenger acquisition + capital availability, not just the liquidation leg.
def test_replace_infeasible_when_freed_capital_cannot_fund_challenger():
    led = _led(shares=10, price=10)   # liquidation frees ~$100
    cte = CounterfactualEvaluator()
    ctx = DecisionContext(mark_price_ticks=_ticks(10), available_cash_ticks=0,
                          challenger_price_ticks=_ticks(500),
                          challenger_quantity=Quantity.from_shares(1),   # needs $500, ~$100 freed
                          challenger_expected_return_ticks=_ticks(50))
    res = cte.evaluate(led, ctx, ProposedAction(ActionType.REPLACE))
    assert not res.projected.feasible
    assert not res.improves   # an infeasible replacement can never be an improvement


def test_replace_feasible_counts_challenger_cost_and_benefit():
    led = _led(shares=10, price=10)   # frees ~$100
    cte = CounterfactualEvaluator()
    ctx = DecisionContext(mark_price_ticks=_ticks(10), available_cash_ticks=0,
                          challenger_price_ticks=_ticks(20),
                          challenger_quantity=Quantity.from_shares(4),   # $80, affordable
                          challenger_expected_return_ticks=_ticks(30),
                          expected_return_per_share_ticks=0)
    res = cte.evaluate(led, ctx, ProposedAction(ActionType.REPLACE))
    assert res.projected.feasible
    assert res.improves   # challenger expected return beats holding a zero-edge incumbent


# 7. Counterfactual accounting does not double-count transaction costs or realized profit.
def test_no_double_count_of_cost_in_projection():
    led = _led(shares=10, price=10)
    cte = CounterfactualEvaluator()
    # TRIM 5 @ $12 with exit_cost_bps=100 -> fee 1% of $60 = $0.60, counted exactly once.
    ctx = DecisionContext(mark_price_ticks=_ticks(12), exit_cost_bps=100, available_cash_ticks=0)
    res = cte.evaluate(led, ctx, ProposedAction(ActionType.TRIM, Quantity.from_shares(5)))
    # gross proceeds 5*$12 = $60; fee = 1% = $0.60; the fee appears exactly once in net proceeds.
    assert res.projected.transaction_cost_ticks == _ticks(0.60)
    # realized reflects (net proceeds - basis removed), fee counted once: 60 - 0.60 - 50 = 9.40
    assert res.projected.realized_ticks == _ticks(9.40)
