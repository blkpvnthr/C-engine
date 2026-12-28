"""PF1 — corporate actions: forward/reverse splits, cash-in-lieu, dividends, and quarantine."""
from __future__ import annotations

from fractions import Fraction

import pytest

from cengine.profit_funded import (
    MONEY_SCALE,
    CorporateActionError,
    Dividend,
    Fill,
    PositionLedger,
    QuarantinedLedger,
    ResolveQuarantine,
    Split,
    UnsupportedCorporateAction,
)
from cengine.quantity import Quantity


def _buy(seq, shares, dollars, fee_ticks=0, eid=None):
    return Fill(event_id=eid or f"b{seq}", sequence=seq, side="buy",
                quantity=Quantity.from_shares(shares),
                price_ticks=dollars * MONEY_SCALE, fee_ticks=fee_ticks)


def _conservation_ok(led):
    return (led.remaining_cost_basis_ticks - led.cumulative_net_realized_ticks
            == led.total_purchase_expenditure_ticks - led.total_net_sale_proceeds_ticks)


def test_forward_split_preserves_aggregate_basis_and_scales_quantity():
    led = PositionLedger("AAPL")
    led.apply(_buy(1, 10, 12))                                  # basis $120, B=$12
    led.apply(Split(event_id="sp", sequence=2, numerator=2, denominator=1))  # 2:1 forward

    assert led.remaining_quantity == Quantity.from_shares(20)
    assert led.remaining_cost_basis_ticks == 1_200_000         # aggregate basis preserved
    assert led.theoretical_average == Fraction(60_000)         # $6.00 per share
    assert led.cumulative_net_realized_ticks == 0
    assert _conservation_ok(led)


def test_reverse_split_exact_preserves_basis():
    led = PositionLedger("AAPL")
    led.apply(_buy(1, 10, 12))
    # 1:2 reverse -> 5 shares
    led.apply(Split(event_id="sp", sequence=2, numerator=1, denominator=2))

    assert led.remaining_quantity == Quantity.from_shares(5)
    assert led.remaining_cost_basis_ticks == 1_200_000
    assert led.theoretical_average == Fraction(240_000)        # $24.00 per share
    assert _conservation_ok(led)


def test_reverse_split_fractional_requires_cash_in_lieu():
    led = PositionLedger("AAPL")
    led.apply(_buy(1, 10, 12))
    with pytest.raises(CorporateActionError):
        # 1:3 of 10 shares -> 3.333... shares, not representable, no CIL provided.
        led.apply(Split(event_id="sp", sequence=2, numerator=1, denominator=3))


def test_reverse_split_with_cash_in_lieu():
    led = PositionLedger("AAPL")
    led.apply(_buy(1, 10, 12))  # basis $120
    # 1:3 reverse -> 3 whole shares + cash-in-lieu for the 1/3 share @ $45
    led.apply(Split(event_id="sp", sequence=2, numerator=1, denominator=3,
                    cash_in_lieu_price_ticks=45 * MONEY_SCALE))

    assert led.remaining_quantity == Quantity.from_shares(3)
    assert led.remaining_cost_basis_ticks == 1_080_000         # $36/share retained basis
    # B = (1_080_000 - 30_000) / 3
    assert led.theoretical_average == Fraction(360_000) - Fraction(30_000, 3)
    assert led.cumulative_net_realized_ticks == 30_000  # CIL $15 - basis $12 on the 1/3 share
    assert led.total_net_sale_proceeds_ticks == 150_000
    assert _conservation_ok(led)


def test_cash_dividend_accrues_as_receivable_not_buying_power():
    led = PositionLedger("AAPL")
    led.apply(_buy(1, 10, 10))                                 # B = $10
    led.apply(Dividend(event_id="d1", sequence=2, dividend_id="2026Q1",
                       per_share_ticks=5_000, action="accrue"))  # $0.50/share * 10 = $5

    assert led.dividends_receivable_ticks == 50_000
    assert led.dividends_paid_ticks == 0
    assert led.entitled_dividends_ticks == 50_000
    assert led.dividend_cash_available_ticks == 0              # unpaid is NOT buying power
    # Trading theoretical average unchanged; economic break-even incorporates the dividend.
    assert led.theoretical_average == Fraction(100_000)
    assert led.economic_break_even == Fraction(95_000)         # $10.00 - $0.50/share
    assert _conservation_ok(led)                               # dividends don't touch trading flows


def test_cash_dividend_payment_moves_receivable_to_paid():
    led = PositionLedger("AAPL")
    led.apply(_buy(1, 10, 10))
    led.apply(Dividend(event_id="d1", sequence=2, dividend_id="2026Q1",
                       per_share_ticks=5_000, action="accrue"))
    led.apply(Dividend(event_id="d2", sequence=3, dividend_id="2026Q1",
                       per_share_ticks=5_000, action="pay"))

    assert led.dividends_receivable_ticks == 0
    assert led.dividends_paid_ticks == 50_000
    assert led.entitled_dividends_ticks == 50_000
    assert led.dividend_cash_available_ticks == 50_000        # now buying-power eligible
    assert led.economic_break_even == Fraction(95_000)


def test_unsupported_corporate_action_quarantines_and_blocks_exposure_increase():
    led = PositionLedger("AAPL")
    led.apply(_buy(1, 10, 10))
    led.apply(UnsupportedCorporateAction(event_id="ca", sequence=2,
                                         action_type="merger", reason="cash+stock merger"))
    assert led.quarantined
    # Exposure increase blocked while quarantined.
    with pytest.raises(QuarantinedLedger):
        led.apply(_buy(3, 5, 10))
    # Risk-reducing sell is still permitted while quarantined.
    led.apply(Fill(event_id="s", sequence=4, side="sell", quantity=Quantity.from_shares(2),
                   price_ticks=10 * MONEY_SCALE))
    assert led.remaining_quantity == Quantity.from_shares(8)


def test_resolve_quarantine_restores_normal_operation():
    led = PositionLedger("AAPL")
    led.apply(_buy(1, 10, 10))
    led.apply(UnsupportedCorporateAction(event_id="ca", sequence=2,
                                         action_type="spinoff", reason="needs manual basis split"))
    led.apply(ResolveQuarantine(event_id="rq", sequence=3, resolution="basis adjusted manually"))
    assert not led.quarantined
    led.apply(_buy(4, 5, 10))                                  # exposure increase allowed again
    assert led.remaining_quantity == Quantity.from_shares(15)
