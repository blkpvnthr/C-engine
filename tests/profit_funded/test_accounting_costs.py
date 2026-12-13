"""PF1 — transaction costs (fees), gross vs net realized, and partial fills."""
from __future__ import annotations

from fractions import Fraction

from cengine.profit_funded import MONEY_SCALE, Fill, PositionLedger
from cengine.quantity import Quantity


def _fill(seq, side, shares, dollars, fee_ticks=0, eid=None):
    return Fill(
        event_id=eid or f"{side}{seq}",
        sequence=seq,
        side=side,
        quantity=Quantity.from_shares(shares),
        price_ticks=dollars * MONEY_SCALE,
        fee_ticks=fee_ticks,
    )


def test_buy_fee_is_part_of_cost_basis_and_break_even():
    led = PositionLedger(symbol="AAPL")
    led.apply(_fill(1, "buy", shares=10, dollars=10, fee_ticks=10_000))  # $1.00 commission

    # All-in cost basis = $100 notional + $1 fee = $101 = 1_010_000 ticks.
    assert led.remaining_cost_basis_ticks == 1_010_000
    assert led.total_purchase_expenditure_ticks == 1_010_000
    # Theoretical average reflects the entry commission: $10.10/share.
    assert led.theoretical_average == Fraction(101_000)
    assert led.net_unrecovered_capital_ticks == 1_010_000


def test_sell_fee_splits_gross_and_net_realized():
    led = PositionLedger(symbol="AAPL")
    led.apply(_fill(1, "buy", shares=10, dollars=10))                     # basis $100, no fee
    led.apply(_fill(2, "sell", shares=10, dollars=12, fee_ticks=30_000))  # $3.00 commission

    # gross proceeds $120 = 1_200_000; basis removed 1_000_000.
    assert led.cumulative_gross_realized_ticks == 200_000      # $20 gross
    assert led.cumulative_net_realized_ticks == 170_000        # $20 - $3 fee
    assert led.total_net_sale_proceeds_ticks == 1_170_000      # $120 - $3
    assert led.is_closed
    assert led.closed_net_realized_ticks == 170_000


def test_conservation_holds_with_fees_on_both_sides():
    led = PositionLedger(symbol="AAPL")
    led.apply(_fill(1, "buy", shares=10, dollars=10, fee_ticks=10_000))
    led.apply(_fill(2, "buy", shares=10, dollars=20, fee_ticks=20_000))
    led.apply(_fill(3, "sell", shares=8, dollars=25, fee_ticks=15_000))

    # Conservation: accounting numerator == cash-flow numerator, exactly (asserted internally too).
    acct = led.remaining_cost_basis_ticks - led.cumulative_net_realized_ticks
    cash = led.total_purchase_expenditure_ticks - led.total_net_sale_proceeds_ticks
    assert acct == cash
    # Both break-even definitions therefore agree exactly.
    units = led.remaining_quantity.units
    assert led.theoretical_average == Fraction(acct * 1_000_000_000, units)


def test_partial_fills_of_one_order_aggregate_like_additions():
    """Two partial fills (distinct fill ids) of one intended order aggregate into one position."""
    one_shot = PositionLedger(symbol="AAPL")
    one_shot.apply(_fill(1, "buy", shares=10, dollars=10))

    partial = PositionLedger(symbol="AAPL")
    partial.apply(_fill(1, "buy", shares=4, dollars=10, eid="ord1:fill1"))
    partial.apply(_fill(2, "buy", shares=6, dollars=10, eid="ord1:fill2"))

    assert partial.remaining_quantity == one_shot.remaining_quantity
    assert partial.remaining_cost_basis_ticks == one_shot.remaining_cost_basis_ticks
    assert partial.theoretical_average == one_shot.theoretical_average


def test_partial_fills_at_different_prices_weighted_correctly():
    led = PositionLedger(symbol="AAPL")
    led.apply(_fill(1, "buy", shares=3, dollars=10, eid="o:1"))
    led.apply(_fill(2, "buy", shares=7, dollars=20, eid="o:2"))
    # basis = 3*$10 + 7*$20 = $170 = 1_700_000; avg = $17.
    assert led.remaining_cost_basis_ticks == 1_700_000
    assert led.theoretical_average == Fraction(170_000)
