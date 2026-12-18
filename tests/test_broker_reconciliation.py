import pytest

from cengine.portfolio import BrokerOrder, BrokerPosition, PositionBook
from order_manager import (
    ExecutionUpdate,
    ManagedOrder,
    OrderIntent,
    OrderStatus,
    OrderType,
    Side,
    TimeInForce,
)


def test_unknown_broker_order_blocks_startup():
    book = PositionBook()
    book.replace_from_broker(
        (BrokerPosition("AAPL", 2, 100),),
        (BrokerOrder("unknown", "venue-1", "AAPL", Side.BUY, 2, 0, "new"),),
        1,
    )
    with pytest.raises(RuntimeError, match="unowned broker open orders"):
        book.assert_consistent()


def test_unattributed_position_lost_externally_reconciles():
    # M11.1: a purely-UNATTRIBUTED position (no strategy owns it) that the broker drops was closed
    # externally — reconcile it to flat, do NOT reject (the old defect rejected this legitimately).
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("AAPL", 2, 100),), (), 1)
    book.replace_from_broker((), (), 2)  # broker lost it -> reconciles cleanly
    assert book.quantity("AAPL") == 0


def test_attributed_position_lost_at_broker_is_rejected():
    # M11.1: but a STRATEGY-ATTRIBUTED position (hard fill evidence) vanishing at the broker is an
    # UNEXPLAINED discrepancy -> rejected (never silently absorbed), with the prior state unchanged.
    book = PositionBook()
    intent = OrderIntent("AAPL", Side.BUY, 2, OrderType.MARKET, TimeInForce.DAY,
                         strategy_id="turtle", client_order_id="c1", created_ns=1)
    managed = ManagedOrder(intent, "c1", status=OrderStatus.FILLED, approved_quantity=2,
                           venue_order_id="v1")
    book.apply_execution(managed, ExecutionUpdate(
        "c1", "v1", OrderStatus.FILLED, 1, cumulative_filled_quantity=2,
        last_fill_quantity=2, last_fill_price_ticks=100))
    with pytest.raises(RuntimeError, match="unexplained ownership discrepancy"):
        book.replace_from_broker((), (), 2)
    assert book.quantity("AAPL", "turtle") == 2  # prior state unchanged (atomic)


def test_in_flight_unacked_order_does_not_trip_consistency():
    # An order submitted internally but NOT yet acked by the venue (no venue_order_id) is in-flight:
    # the broker legitimately has no record of it yet. A periodic reconcile landing in the
    # submit->ack window MUST NOT fail-close the engine. Regression: it raised "internal open order
    # absent at broker", crash-looping the running engine during order submission.
    book = PositionBook()
    intent = OrderIntent("XLE", Side.BUY, 37, OrderType.MARKET, TimeInForce.DAY,
                         strategy_id="protective_exit", client_order_id="inflight1", created_ns=1)
    managed = ManagedOrder(intent, "inflight1", status=OrderStatus.SUBMITTING, approved_quantity=37)
    assert not managed.venue_order_id  # not yet acked by the venue
    book.track_order(managed)
    book.replace_from_broker((), (), 1)  # broker has no record of the in-flight order yet
    book.assert_consistent()  # must NOT raise


def test_acked_order_absent_at_broker_still_rejected():
    # Regression guard: once an order HAS a venue identity, its absence at the broker IS a real
    # divergence and must still fail-close (the fix only skips un-acked, in-flight orders).
    book = PositionBook()
    intent = OrderIntent("XLE", Side.BUY, 1, OrderType.MARKET, TimeInForce.DAY,
                         strategy_id="turtle", client_order_id="acked1", created_ns=1)
    managed = ManagedOrder(intent, "acked1", status=OrderStatus.SUBMITTED, approved_quantity=1,
                           venue_order_id="v-acked1")
    book.track_order(managed)
    book.replace_from_broker((), (), 1)  # broker lacks the ACKED order -> real divergence
    with pytest.raises(RuntimeError, match="internal open order absent at broker"):
        book.assert_consistent()
