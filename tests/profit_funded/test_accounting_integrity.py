"""PF1 — event integrity: idempotency, conflict detection, ordering, replay, reconciliation."""
from __future__ import annotations

from fractions import Fraction

import pytest

from cengine.profit_funded import (
    MONEY_SCALE,
    ConflictingDuplicateEvent,
    Fill,
    NonMonotonicSequence,
    PositionLedger,
)
from cengine.quantity import Quantity


def _fill(seq, side, shares, dollars, fee_ticks=0, eid=None):
    return Fill(event_id=eid or f"{side}{seq}", sequence=seq, side=side,
                quantity=Quantity.from_shares(shares),
                price_ticks=dollars * MONEY_SCALE, fee_ticks=fee_ticks)


def test_money_scale_matches_canonical_engine_scale():
    from market_data.alpaca_stream import DEFAULT_PRICE_SCALE
    assert MONEY_SCALE == DEFAULT_PRICE_SCALE


def test_duplicate_event_is_idempotent_noop():
    events = [_fill(1, "buy", 10, 10), _fill(2, "buy", 5, 12)]
    once = PositionLedger.from_events("AAPL", events)

    twice = PositionLedger("AAPL")
    for ev in events:
        twice.apply(ev)
        twice.apply(ev)  # apply each a second time — must be a no-op
    assert twice.state_snapshot() == once.state_snapshot()


def test_conflicting_duplicate_event_id_is_rejected():
    led = PositionLedger("AAPL")
    led.apply(_fill(1, "buy", 10, 10, eid="dup"))
    with pytest.raises(ConflictingDuplicateEvent):
        # Same event_id, different content (price) — a conflicting duplicate.
        led.apply(Fill(event_id="dup", sequence=2, side="buy",
                       quantity=Quantity.from_shares(10), price_ticks=99 * MONEY_SCALE))


def test_out_of_order_sequence_is_rejected():
    led = PositionLedger("AAPL")
    led.apply(_fill(5, "buy", 10, 10))
    with pytest.raises(NonMonotonicSequence):
        led.apply(_fill(3, "buy", 5, 10))


def test_journal_replay_reconstructs_identical_state():
    events = [
        _fill(1, "buy", 10, 10, fee_ticks=5_000),
        _fill(2, "buy", 10, 20, fee_ticks=5_000),
        _fill(3, "sell", 7, 25, fee_ticks=7_000),
        _fill(4, "buy", 3, 18),
        _fill(5, "sell", 4, 30, fee_ticks=2_000),
    ]
    incremental = PositionLedger("AAPL")
    for ev in events:
        incremental.apply(ev)
    replayed = PositionLedger.from_events("AAPL", events)
    assert replayed.state_snapshot() == incremental.state_snapshot()


def test_reconcile_against_broker_matching():
    led = PositionLedger("AAPL")
    led.apply(_fill(1, "buy", 10, 10))   # avg cost $10, no fee
    result = led.reconcile_against_broker(
        broker_quantity=Quantity.from_shares(10),
        broker_avg_entry_price_ticks=10 * MONEY_SCALE,
        price_tolerance_ticks=10,
    )
    assert result.reconciled
    assert result.quantity_matches
    assert result.price_within_tolerance


def test_reconcile_quantity_mismatch_is_flagged_not_overwritten():
    led = PositionLedger("AAPL")
    led.apply(_fill(1, "buy", 10, 10))
    result = led.reconcile_against_broker(
        broker_quantity=Quantity.from_shares(9),         # broker disagrees on qty
        broker_avg_entry_price_ticks=10 * MONEY_SCALE,
        price_tolerance_ticks=10,
    )
    assert not result.reconciled
    assert not result.quantity_matches
    # History is NOT silently overwritten to force agreement.
    assert led.remaining_quantity == Quantity.from_shares(10)
    assert led.remaining_cost_basis_ticks == 1_000_000


def test_reconcile_price_divergence_beyond_tolerance_flagged():
    led = PositionLedger("AAPL")
    led.apply(_fill(1, "buy", 10, 10))
    result = led.reconcile_against_broker(
        broker_quantity=Quantity.from_shares(10),
        broker_avg_entry_price_ticks=11 * MONEY_SCALE,   # $11 vs internal $10
        price_tolerance_ticks=10,
    )
    assert result.quantity_matches
    assert not result.price_within_tolerance
    assert not result.reconciled
    assert led.remaining_cost_basis_ticks == 1_000_000   # unchanged


def test_ordinary_average_cost_distinct_from_theoretical_average():
    led = PositionLedger("AAPL")
    led.apply(_fill(1, "buy", 10, 10))
    led.apply(_fill(2, "sell", 5, 20))
    # Ordinary avg cost (broker-reported) stays $10; theoretical average is profit-funded to $0.
    assert led.ordinary_average_cost_ticks == Fraction(100_000)
    assert led.theoretical_average == Fraction(0)
