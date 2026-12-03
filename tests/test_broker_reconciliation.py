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
