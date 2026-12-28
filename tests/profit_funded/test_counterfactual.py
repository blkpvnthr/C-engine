"""PF4-PF7 backbone — Counterfactual Transaction Evaluator (non-mutating action-vs-HOLD sim)."""
from __future__ import annotations

from cengine.profit_funded import MONEY_SCALE, Fill, PositionLedger
from cengine.profit_funded.counterfactual import (
    ActionType,
    CounterfactualEvaluator,
    DecisionContext,
    ProposedAction,
)
from cengine.quantity import Quantity


def _ticks(d):
    return int(round(d * MONEY_SCALE))


def _ledger_10_at_10():
    led = PositionLedger("AAPL")
    led.apply(Fill("b1", 1, "buy", Quantity.from_shares(10), _ticks(10)))
    return led


def test_ledger_clone_is_independent():
    led = _ledger_10_at_10()
    clone = led.clone()
    clone.apply(Fill("s1", 2, "sell", Quantity.from_shares(5), _ticks(20)))
    assert led.remaining_quantity == Quantity.from_shares(10)   # original untouched
    assert clone.remaining_quantity == Quantity.from_shares(5)


def test_evaluate_does_not_mutate_the_original_ledger():
    led = _ledger_10_at_10()
    snap = led.state_snapshot()
    cte = CounterfactualEvaluator()
    ctx = DecisionContext(mark_price_ticks=_ticks(12), available_cash_ticks=_ticks(10_000))
    cte.evaluate(led, ctx, ProposedAction(ActionType.LIQUIDATE))
    assert led.state_snapshot() == snap


def test_liquidate_projection_realizes_everything():
    led = _ledger_10_at_10()
    cte = CounterfactualEvaluator()
    ctx = DecisionContext(mark_price_ticks=_ticks(12), available_cash_ticks=_ticks(10_000))
    res = cte.evaluate(led, ctx, ProposedAction(ActionType.LIQUIDATE))
    assert res.hold.remaining_quantity == Quantity.from_shares(10)
    assert res.projected.remaining_quantity == Quantity.from_shares(0)
    assert res.projected.market_exposure_ticks == 0
    assert res.projected.theoretical_average_ticks is None


def test_add_projection_changes_exposure_and_break_even():
    led = _ledger_10_at_10()
    cte = CounterfactualEvaluator()
    ctx = DecisionContext(mark_price_ticks=_ticks(20), available_cash_ticks=_ticks(10_000))
    action = ProposedAction(ActionType.ADD, quantity=Quantity.from_shares(10))
    res = cte.evaluate(led, ctx, action)
    # Adding 10 @ $20 to 10 @ $10 -> 20 shares, ordinary avg $15 -> theoretical avg $15.
    assert res.projected.remaining_quantity == Quantity.from_shares(20)
    assert res.projected.theoretical_average_ticks == _ticks(15)
    assert res.projected.market_exposure_ticks > res.hold.market_exposure_ticks
    assert res.projected.cash_after_ticks < res.hold.cash_after_ticks


def test_executable_break_even_includes_exit_cost():
    led = _ledger_10_at_10()                       # theoretical avg $10
    cte = CounterfactualEvaluator()
    ctx = DecisionContext(mark_price_ticks=_ticks(10), exit_cost_bps=100)  # 1% exit cost
    res = cte.evaluate(led, ctx, ProposedAction(ActionType.HOLD))
    # executable break-even = B / (1 - 0.01) > B
    assert res.hold.executable_break_even_ticks > res.hold.theoretical_average_ticks


def test_add_with_no_expected_edge_does_not_improve_over_hold():
    """PF4 discipline: adding merely moves the accounting average; with zero expected net edge and a
    real transaction cost it must NOT be judged an improvement."""
    led = _ledger_10_at_10()
    cte = CounterfactualEvaluator()
    ctx = DecisionContext(mark_price_ticks=_ticks(10), available_cash_ticks=_ticks(10_000),
                          entry_cost_bps=10, expected_return_per_share_ticks=0)
    res = cte.evaluate(led, ctx, ProposedAction(ActionType.ADD, quantity=Quantity.from_shares(10)))
    assert not res.improves


def test_add_with_expected_edge_improves_over_hold():
    led = _ledger_10_at_10()
    cte = CounterfactualEvaluator()
    ctx = DecisionContext(mark_price_ticks=_ticks(10), available_cash_ticks=_ticks(10_000),
                          entry_cost_bps=1, expected_return_per_share_ticks=_ticks(1))
    res = cte.evaluate(led, ctx, ProposedAction(ActionType.ADD, quantity=Quantity.from_shares(10)))
    assert res.improves
    assert res.projected.expected_net_pnl_ticks > res.hold.expected_net_pnl_ticks


def test_liquidate_improves_when_forward_expectation_is_negative():
    led = _ledger_10_at_10()
    cte = CounterfactualEvaluator()
    ctx = DecisionContext(mark_price_ticks=_ticks(10), available_cash_ticks=_ticks(0),
                          expected_return_per_share_ticks=-_ticks(1))  # expected to fall
    res = cte.evaluate(led, ctx, ProposedAction(ActionType.LIQUIDATE))
    assert res.improves  # exiting a negative-expectation position beats holding it


def test_negative_theoretical_average_does_not_zero_exposure_or_risk():
    led = PositionLedger("AAPL")
    led.apply(Fill("b1", 1, "buy", Quantity.from_shares(10), _ticks(10)))
    led.apply(Fill("s1", 2, "sell", Quantity.from_shares(9), _ticks(100)))  # B goes very negative
    cte = CounterfactualEvaluator()
    ctx = DecisionContext(mark_price_ticks=_ticks(100), tail_loss_fraction=0.2)
    res = cte.evaluate(led, ctx, ProposedAction(ActionType.HOLD))
    assert res.hold.theoretical_average_ticks < 0
    assert res.hold.market_exposure_ticks == _ticks(100)    # 1 share * $100, still fully at risk
    assert res.hold.tail_loss_ticks > 0                     # risk is non-zero despite negative B


def test_trim_reduces_exposure_and_tail_risk():
    led = _ledger_10_at_10()
    cte = CounterfactualEvaluator()
    ctx = DecisionContext(mark_price_ticks=_ticks(20), tail_loss_fraction=0.2,
                          available_cash_ticks=0)
    res = cte.evaluate(led, ctx, ProposedAction(ActionType.TRIM, quantity=Quantity.from_shares(5)))
    assert res.projected.market_exposure_ticks < res.hold.market_exposure_ticks
    assert res.projected.tail_loss_ticks < res.hold.tail_loss_ticks
    assert res.projected.cash_after_ticks > res.hold.cash_after_ticks  # trim frees cash
