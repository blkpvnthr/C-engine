"""PF1 — deterministic theoretical-average accounting: basic lifecycle behavior."""
from __future__ import annotations

from decimal import ROUND_HALF_UP
from fractions import Fraction

import pytest

from cengine.profit_funded import (
    MONEY_SCALE,
    Fill,
    LifecycleClosed,
    OversellError,
    PositionLedger,
)
from cengine.quantity import Quantity


def _buy(seq, shares, dollars, fee_ticks=0, eid=None):
    return Fill(
        event_id=eid or f"b{seq}",
        sequence=seq,
        side="buy",
        quantity=Quantity.from_shares(shares),
        price_ticks=int(round(dollars * MONEY_SCALE)),
        fee_ticks=fee_ticks,
    )


def _sell(seq, shares, dollars, fee_ticks=0, eid=None):
    return Fill(
        event_id=eid or f"s{seq}",
        sequence=seq,
        side="sell",
        quantity=Quantity.from_shares(shares),
        price_ticks=int(round(dollars * MONEY_SCALE)),
        fee_ticks=fee_ticks,
    )


def test_single_entry_sets_theoretical_average_to_entry_price():
    led = PositionLedger(symbol="AAPL")
    led.apply(_buy(1, shares=10, dollars=10.00))

    assert led.remaining_quantity == Quantity.from_shares(10)
    # 10 shares @ $10 = $100 = 1_000_000 money-ticks of cost basis.
    assert led.remaining_cost_basis_ticks == 1_000_000
    assert led.cumulative_net_realized_ticks == 0
    assert led.total_purchase_expenditure_ticks == 1_000_000
    assert led.total_net_sale_proceeds_ticks == 0
    # B = (basis - realized) / qty = $10.00 = 100_000 ticks/share, exact.
    assert led.theoretical_average == Fraction(100_000)
    assert led.theoretical_average_ticks(rounding=ROUND_HALF_UP) == 100_000
    assert led.net_unrecovered_capital_ticks == 1_000_000
    assert led.capital_recovery_fraction == Fraction(0)
    assert not led.is_closed


def test_multiple_additions_weighted_average():
    led = PositionLedger(symbol="AAPL")
    led.apply(_buy(1, shares=10, dollars=10.00))
    led.apply(_buy(2, shares=10, dollars=20.00))  # avg cost now $15

    assert led.remaining_quantity == Quantity.from_shares(20)
    assert led.remaining_cost_basis_ticks == 3_000_000  # $300
    assert led.theoretical_average == Fraction(150_000)  # $15.00
    assert led.cumulative_net_realized_ticks == 0


def test_profitable_partial_sell_lowers_theoretical_average():
    led = PositionLedger(symbol="AAPL")
    led.apply(_buy(1, shares=10, dollars=10.00))   # basis $100, avg $10
    led.apply(_sell(2, shares=5, dollars=20.00))   # realize profit on half

    # basis removed = 1_000_000 * 5/10 = 500_000; proceeds = 5*$20 = $100 = 1_000_000
    assert led.remaining_quantity == Quantity.from_shares(5)
    assert led.remaining_cost_basis_ticks == 500_000
    assert led.cumulative_net_realized_ticks == 500_000   # $50 profit
    assert led.total_net_sale_proceeds_ticks == 1_000_000
    # B = (500_000 - 500_000)/5 = 0  -> capital fully recovered on the remainder
    assert led.theoretical_average == Fraction(0)
    assert led.net_unrecovered_capital_ticks == 0          # $100 out, $100 back
    assert led.capital_recovery_fraction == Fraction(1)


def test_unprofitable_partial_sell_raises_theoretical_average():
    led = PositionLedger(symbol="AAPL")
    led.apply(_buy(1, shares=10, dollars=10.00))   # avg $10
    led.apply(_sell(2, shares=5, dollars=6.00))    # sell half at a loss

    # basis removed 500_000; proceeds 5*$6 = $30 = 300_000; realized = -200_000
    assert led.cumulative_net_realized_ticks == -200_000
    assert led.remaining_cost_basis_ticks == 500_000
    # B = (500_000 - (-200_000))/5 = 700_000/5 = 140_000 = $14.00 (break-even raised)
    assert led.theoretical_average == Fraction(140_000)


def test_complete_liquidation_finalizes_and_reconciles():
    led = PositionLedger(symbol="AAPL")
    led.apply(_buy(1, shares=10, dollars=10.00))
    led.apply(_sell(2, shares=10, dollars=12.00))

    assert led.is_closed
    assert led.remaining_quantity == Quantity.from_shares(0)
    assert led.theoretical_average is None
    assert led.theoretical_average_ticks() is None
    # Total realized = proceeds $120 - basis $100 = $20 = 200_000 ticks.
    assert led.closed_net_realized_ticks == 200_000
    assert led.cumulative_net_realized_ticks == 200_000


def test_negative_theoretical_average_is_valid_but_not_risk_free():
    led = PositionLedger(symbol="AAPL")
    led.apply(_buy(1, shares=10, dollars=10.00))    # basis $100
    led.apply(_sell(2, shares=9, dollars=100.00))   # harvest huge profit, keep 1 share

    # realized = 9*$100 - (1_000_000*9/10) = 9_000_000 - 900_000 = 8_100_000
    assert led.cumulative_net_realized_ticks == 8_100_000
    # B = (remaining basis 100_000 - realized 8_100_000)/1 = -8_000_000 ticks = -$800
    assert led.theoretical_average == Fraction(-8_000_000)
    # NOT risk-free: 1 share of real market exposure remains.
    mark = 100 * MONEY_SCALE  # $100
    assert led.market_exposure_ticks(mark) == 1_000_000      # 1 share * $100
    assert led.unrealized_ticks(mark) > 0
    assert led.net_unrecovered_capital_ticks == -8_000_000   # over-recovered


def test_oversell_rejected_long_only():
    led = PositionLedger(symbol="AAPL")
    led.apply(_buy(1, shares=5, dollars=10.00))
    with pytest.raises(OversellError):
        led.apply(_sell(2, shares=6, dollars=10.00))


def test_closed_lifecycle_rejects_further_fills_no_carryover():
    led = PositionLedger(symbol="AAPL")
    led.apply(_buy(1, shares=10, dollars=10.00))
    led.apply(_sell(2, shares=10, dollars=20.00))  # closed, realized $100
    assert led.is_closed
    with pytest.raises(LifecycleClosed):
        led.apply(_buy(3, shares=5, dollars=10.00))

    # A NEW lifecycle for the same symbol starts clean — no realized carryover.
    fresh = PositionLedger(symbol="AAPL")
    fresh.apply(_buy(1, shares=5, dollars=10.00))
    assert fresh.cumulative_net_realized_ticks == 0
    assert fresh.theoretical_average == Fraction(100_000)  # $10, not lowered by the prior lifecycle

