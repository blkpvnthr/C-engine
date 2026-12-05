"""Hardening regression (unified-runtime release): the M11-P0 unattributed drift guard must
survive a broker snapshot that OMITS a pre-existing unattributed symbol.

Alpaca's ``GET /v2/positions`` returns only non-zero positions, and ``replace_from_broker``
runs in the periodic reconciliation loop — so a symbol that is momentarily flat (or missing
from a transient/incomplete snapshot) is simply absent from the ``positions`` tuple. If the
fixed baseline were discarded on omission and re-captured on reappearance, a single incomplete
snapshot would silently disarm the guard and let an unexplained increase be absorbed as
"pre-existing" exposure. The baseline must be carried forward and keep rejecting unexplained
growth across omissions.
"""

from __future__ import annotations

import pytest

from cengine.portfolio import BrokerPosition, PositionBook


def test_drift_guard_survives_symbol_omission_then_reappearance():
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("DIA", 100, 3_500_000),), (), 1)  # baseline 100
    assert book.unattributed_quantity("DIA") == 100
    # A later snapshot omits DIA entirely (transient / non-zero-only /v2/positions).
    book.replace_from_broker((), (), 2)
    assert book.quantity("DIA") == 0
    # DIA reappears at a wildly larger, unexplained total — the guard must STILL reject it,
    # not re-capture a fresh 100000 baseline.
    with pytest.raises(RuntimeError, match="diverged from broker"):
        book.replace_from_broker((BrokerPosition("DIA", 100_000, 3_500_000),), (), 3)


def test_legitimate_reappearance_within_baseline_is_absorbed():
    """A reappearance WITHIN the carried baseline (<= historical unowned envelope) is benign."""
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("DIA", 100, 3_500_000),), (), 1)
    book.replace_from_broker((), (), 2)                                       # omitted
    book.replace_from_broker((BrokerPosition("DIA", 80, 3_500_000),), (), 3)  # <= baseline
    assert book.quantity("DIA") == 80
    assert book.unattributed_quantity("DIA") == 80


def test_strategy_reopen_after_omission_is_not_falsely_halted():
    """After omission, a position REOPENED by a strategy (attributed, residual 0) reconciles
    cleanly — the carried baseline only constrains the unowned residual, not strategy fills."""
    from order_manager import (
        ExecutionUpdate, ManagedOrder, OrderIntent, OrderStatus, OrderType, Side, TimeInForce,
    )
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("DIA", 100, 3_500_000),), (), 1)  # baseline 100
    book.replace_from_broker((), (), 2)                                        # omitted / flat
    # A strategy now buys 100 DIA (hard fill evidence).
    intent = OrderIntent("DIA", Side.BUY, 100, OrderType.MARKET, TimeInForce.DAY,
                         strategy_id="momentum", client_order_id="c1", created_ns=3)
    managed = ManagedOrder(intent, "c1", status=OrderStatus.FILLED, approved_quantity=100,
                           venue_order_id="v1")
    book.apply_execution(managed, ExecutionUpdate(
        "c1", "v1", OrderStatus.FILLED, 3, cumulative_filled_quantity=100,
        last_fill_quantity=100, last_fill_price_ticks=3_500_000))
    book.replace_from_broker((BrokerPosition("DIA", 100, 3_500_000),), (), 4)  # residual 0
    assert book.quantity("DIA") == 100
    assert book.quantity("DIA", "momentum") == 100
    assert book.unattributed_quantity("DIA") == 0
