"""P0 regression: pre-existing unattributed broker holdings in PositionBook.

Reproduces the DIA ownership defect that blocked the live runtime: the broker holds
a pre-existing position that no C-Engine strategy owns (e.g. a holding established
before C-Engine assumed execution authority). When a strategy later trades the same
symbol, the next broker reconcile compared the *strategy-attributed* total against the
*full broker-authoritative* total and falsely raised "strategy ownership diverged from
broker".

The correct invariant is::

    attributed (verified strategy ownership) + unattributed (pre-existing) == broker total

These tests also lock the two adjacent requirements: genuine unexplained discrepancies
must still be rejected, and a rejected reconciliation must not partially mutate state.
"""

from __future__ import annotations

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


def _strategy_buy(book, symbol, strategy, qty, price_ticks, coid, void, ns):
    """Apply a real strategy BUY fill through the actual apply_execution path."""
    intent = OrderIntent(
        symbol,
        Side.BUY,
        qty,
        OrderType.MARKET,
        TimeInForce.DAY,
        strategy_id=strategy,
        client_order_id=coid,
        created_ns=ns,
    )
    managed = ManagedOrder(
        intent, coid, status=OrderStatus.FILLED, approved_quantity=qty, venue_order_id=void
    )
    update = ExecutionUpdate(
        coid,
        void,
        OrderStatus.FILLED,
        ns,
        cumulative_filled_quantity=qty,
        last_fill_quantity=qty,
        last_fill_price_ticks=price_ticks,
    )
    book.apply_execution(managed, update)


def test_pure_preexisting_holding_is_tracked_as_unattributed():
    """A broker holding no strategy owns is recorded as unattributed, not fabricated."""
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("DIA", 100, 3_500_000),), (), 1)
    assert book.quantity("DIA") == 100
    assert book.quantity("DIA", "momentum") == 0
    assert book.unattributed_quantity("DIA") == 100


def test_preexisting_unattributed_holding_plus_strategy_add_reconciles():
    """DIA P0 defect: 100 pre-existing + strategy buys 10 -> reconcile(110) must NOT raise."""
    book = PositionBook()
    # (1) Startup reconcile: 100 pre-existing DIA, no strategy ownership.
    book.replace_from_broker((BrokerPosition("DIA", 100, 3_500_000),), (), 1)
    # (2) A C-Engine strategy buys 10 DIA.
    _strategy_buy(book, "DIA", "momentum", 10, 3_600_000, "c-dia-1", "v-dia-1", 2)
    # (3) Next broker reconcile: authoritative total 110 (100 pre-existing + 10 bought).
    book.replace_from_broker((BrokerPosition("DIA", 110, 3_520_000),), (), 3)
    assert book.quantity("DIA") == 110  # broker-authoritative exposure preserved
    assert book.quantity("DIA", "momentum") == 10  # verified ownership, not fabricated
    assert book.unattributed_quantity("DIA") == 100  # pre-existing baseline held fixed


def test_unexplained_broker_change_is_rejected():
    """After the baseline is fixed, an unexplained broker total is a genuine discrepancy."""
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("DIA", 100, 3_500_000),), (), 1)
    _strategy_buy(book, "DIA", "momentum", 10, 3_600_000, "c-dia-1", "v-dia-1", 2)
    book.replace_from_broker((BrokerPosition("DIA", 110, 3_520_000),), (), 3)
    # Broker now reports 130 with no strategy fill explaining the extra 20.
    with pytest.raises(RuntimeError, match="diverged from broker"):
        book.replace_from_broker((BrokerPosition("DIA", 130, 3_520_000),), (), 4)


def test_failed_reconciliation_is_atomic():
    """A rejected reconcile must not partially apply earlier symbols or orders."""
    book = PositionBook()
    book.replace_from_broker(
        (BrokerPosition("AAPL", 50, 2_000_000), BrokerPosition("DIA", 100, 3_500_000)),
        (),
        1,
    )
    _strategy_buy(book, "DIA", "momentum", 10, 3_600_000, "c-dia-1", "v-dia-1", 2)
    assert book.quantity("AAPL") == 50
    assert book.quantity("DIA") == 110 and book.quantity("DIA", "momentum") == 10
    orders_before = book.broker_orders()
    # AAPL (50->70) would be committed by a non-atomic reconcile before DIA (->200) diverges.
    with pytest.raises(RuntimeError, match="diverged from broker"):
        book.replace_from_broker(
            (BrokerPosition("AAPL", 70, 2_000_000), BrokerPosition("DIA", 200, 3_500_000)),
            (BrokerOrder("o2", "v2", "AAPL", Side.BUY, 1, 0, "new"),),
            3,
        )
    # Nothing moved: positions, ownership and broker orders are exactly as before.
    assert book.quantity("AAPL") == 50
    assert book.quantity("DIA") == 110 and book.quantity("DIA", "momentum") == 10
    assert book.broker_orders() == orders_before


def test_unattributed_quantity_defaults_to_zero_for_unknown_symbol():
    book = PositionBook()
    assert book.unattributed_quantity("NONE") == 0
