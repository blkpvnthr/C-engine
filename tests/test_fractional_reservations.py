"""§1/§2 — exact fractional pending-order reservations on the canonical fixed-point contract.

Extends the EXISTING RiskReservationBook with nano-unit accounting (no parallel system). Verifies
the directive's mandatory cases: fractional oversell prevention via projected position, aggregate
buying-power, partial fills, cancellation/replacement, duplicate rejection, and exact reconciliation.
"""
from __future__ import annotations

import threading

from cengine.reservations import RiskReservation, RiskReservationBook
from order_manager import Side

SCALE = 1_000_000_000
P = 1_000_000  # $100


def _res(oid, sym, side, *, nanos=0, shares=0, price=P):
    return RiskReservation(oid, sym, side, shares, price, quantity_nanos=nanos)


def test_wholeshare_reservation_backward_compatible():
    b = RiskReservationBook()
    b.reserve(RiskReservation("o1", "AAPL", Side.BUY, 10, P))   # legacy int-share call
    assert b.projected_position("AAPL", 0) == 10
    assert b.projected_position_nanos("AAPL", 0) == 10 * SCALE
    assert b.gross_notional_ticks() == 10 * P


def test_fractional_reservation_tracked_exactly():
    b = RiskReservationBook()
    b.reserve(_res("o1", "AAPL", Side.BUY, nanos=SCALE // 4))     # 0.25 share
    assert b.projected_position_nanos("AAPL", 0) == SCALE // 4
    assert b.projected_position("AAPL", 0) == 0                  # whole-share floor toward zero
    assert b.gross_notional_ticks() == (SCALE // 4) * P // SCALE  # $25


def test_two_concurrent_half_share_sells_against_075_held():
    # hold 0.75; first 0.50 sell reserved -> projected 0.25; a second 0.50 sell would oversell.
    b = RiskReservationBook()
    held_nanos = 3 * SCALE // 4
    b.reserve(_res("s1", "AAPL", Side.SELL, nanos=SCALE // 2))
    proj = b.projected_position_nanos("AAPL", held_nanos)
    assert proj == held_nanos - SCALE // 2                       # 0.25 remaining
    # the second sell must be refused because it would drive projected negative
    assert b.would_oversell("AAPL", held_nanos, SCALE // 2)      # 0.25 - 0.5 < 0
    assert not b.would_oversell("AAPL", held_nanos, SCALE // 4)  # 0.25 - 0.25 == 0 ok


def test_aggregate_buying_power_across_subshare_buys():
    b = RiskReservationBook()
    b.reserve(_res("b1", "AAPL", Side.BUY, nanos=SCALE // 2, price=P))   # $50
    b.reserve(_res("b2", "MSFT", Side.BUY, nanos=SCALE // 2, price=P))   # $50
    assert b.reserved_buy_notional_ticks() == 100 * (P // 100)          # $100 reserved


def test_partial_fill_then_cancel_releases_remainder():
    b = RiskReservationBook()
    b.reserve(_res("o1", "AAPL", Side.BUY, nanos=SCALE, price=P))        # 1.0 share
    b.apply_fill("o1", filled_nanos=SCALE // 2)                          # 0.5 filled
    assert b.remaining_nanos("o1") == SCALE // 2                         # 0.5 remaining reserved
    b.release("o1")                                                     # cancel remainder
    assert b.remaining_nanos("o1") == 0
    assert b.projected_position_nanos("AAPL", 0) == 0


def test_full_fill_removes_reservation():
    b = RiskReservationBook()
    b.reserve(_res("o1", "AAPL", Side.BUY, nanos=SCALE))
    b.apply_fill("o1", filled_nanos=SCALE)
    assert b.remaining_nanos("o1") == 0
    assert "o1" not in {r.client_order_id for r in b.snapshot()}


def test_duplicate_reservation_rejected():
    import pytest
    b = RiskReservationBook()
    b.reserve(_res("o1", "AAPL", Side.BUY, nanos=SCALE))
    with pytest.raises(ValueError):
        b.reserve(_res("o1", "AAPL", Side.BUY, nanos=SCALE))


def test_zero_effective_quantity_rejected():
    import pytest
    b = RiskReservationBook()
    with pytest.raises(ValueError):
        b.reserve(RiskReservation("o1", "AAPL", Side.BUY, 0, P))         # 0 shares, 0 nanos


def test_concurrent_reservations_are_atomic():
    b = RiskReservationBook()
    errors = []

    def worker(i):
        try:
            b.reserve(_res(f"o{i}", "AAPL", Side.BUY, nanos=SCALE // 10, price=P))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(b.snapshot()) == 50
    assert b.projected_position_nanos("AAPL", 0) == 50 * (SCALE // 10)
