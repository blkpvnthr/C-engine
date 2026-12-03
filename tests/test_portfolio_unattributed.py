"""M11.1 — portfolio ownership accounting: explicit unattributed exposure.

Converts the operator-reproduced DIA ownership-divergence defect into a permanent regression test,
plus the accounting invariants it must satisfy:
  * internal total == attributed (strategy-owned, from fills) + unattributed.
  * reconciled internal total == authoritative broker quantity.
  * strategy ownership derived only from accepted execution evidence (fills) — never fabricated.
  * unattributed established through broker import / verified reconciliation.
  * an UNEXPLAINED discrepancy (strategies claim exposure the broker does not hold) must FAIL —
    not be silently absorbed into unattributed.
"""

from __future__ import annotations

import pytest

from cengine.portfolio import BrokerPosition, PositionBook
from order_manager import (
    ExecutionUpdate,
    ManagedOrder,
    OrderIntent,
    OrderStatus,
    OrderType,
    Side,
    TimeInForce,
)


def _order(symbol, strategy, qty, side=Side.BUY, coid="c1", void="v1"):
    intent = OrderIntent(symbol, side, qty, OrderType.MARKET, TimeInForce.DAY,
                         strategy_id=strategy, client_order_id=coid, created_ns=1)
    return ManagedOrder(intent, coid, status=OrderStatus.FILLED, approved_quantity=qty,
                        venue_order_id=void)


def _fill(coid, void, qty, price, ns):
    return ExecutionUpdate(coid, void, OrderStatus.FILLED, ns, cumulative_filled_quantity=qty,
                           last_fill_quantity=qty, last_fill_price_ticks=price)


# --- the reproduced defect -------------------------------------------------
def test_dia_unattributed_import_then_strategy_fill_reconciles():
    """STARTUP total=2/owned=0 -> FILL total=3/owned=1 -> broker reconcile total=3.
    Previously raised 'strategy ownership diverged from broker for DIA'; must now reconcile."""
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("DIA", 2, 100),), (), 1)   # import 2 unattributed
    assert book.quantity("DIA") == 2
    assert book.quantity("DIA", "turtle") == 0
    assert book.unattributed("DIA") == 2

    book.apply_execution(_order("DIA", "turtle", 1), _fill("c1", "v1", 1, 100, 2))  # strategy +1
    assert book.quantity("DIA") == 3
    assert book.quantity("DIA", "turtle") == 1
    assert book.unattributed("DIA") == 2

    book.replace_from_broker((BrokerPosition("DIA", 3, 100),), (), 3)   # must NOT raise
    assert book.quantity("DIA") == 3
    assert book.quantity("DIA", "turtle") == 1
    assert book.unattributed("DIA") == 2


# --- core invariant --------------------------------------------------------
def test_total_equals_attributed_plus_unattributed_invariant():
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("SPY", 10, 50),), (), 1)   # 10 unattributed
    book.apply_execution(_order("SPY", "dual_ma", 4), _fill("c1", "v1", 4, 50, 2))  # +4 attributed
    pos = {p.symbol: p for p in book.positions()}["SPY"]
    assert pos.quantity == sum(pos.strategy_quantities.values()) + pos.unattributed
    assert pos.unattributed == 10 and pos.strategy_quantities["dual_ma"] == 4 and pos.quantity == 14
    book.replace_from_broker((BrokerPosition("SPY", 14, 50),), (), 3)   # broker agrees
    pos = {p.symbol: p for p in book.positions()}["SPY"]
    assert pos.quantity == sum(pos.strategy_quantities.values()) + pos.unattributed == 14


# --- unexplained discrepancy must fail (not absorbed) ----------------------
def test_attributed_exceeding_broker_is_unexplained_discrepancy():
    """A strategy owns 5 (hard fill evidence) but the broker shows only 3 -> the strategy's
    exposure is contradicted; reconciliation must FAIL, not hide it in negative unattributed."""
    book = PositionBook()
    book.apply_execution(_order("QQQ", "turtle", 5), _fill("c1", "v1", 5, 200, 1))
    assert book.quantity("QQQ", "turtle") == 5
    with pytest.raises(RuntimeError):
        book.replace_from_broker((BrokerPosition("QQQ", 3, 200),), (), 2)


def test_failed_reconciliation_leaves_state_unchanged():
    """M11.2 atomicity: a reconciliation that fails must not mutate the committed portfolio."""
    book = PositionBook()
    book.apply_execution(_order("QQQ", "turtle", 5), _fill("c1", "v1", 5, 200, 1))
    book.replace_from_broker((BrokerPosition("QQQ", 5, 200),), (), 2)   # consistent commit
    before = {p.symbol: (p.quantity, dict(p.strategy_quantities), p.unattributed)
              for p in book.positions()}
    with pytest.raises(RuntimeError):
        # QQQ ok (5), but IWM attributed 9 > broker 2 -> whole snapshot fails atomically
        book.apply_execution(_order("IWM", "apo", 9, coid="c2", void="v2"),
                             _fill("c2", "v2", 9, 10, 3))
        book.replace_from_broker(
            (BrokerPosition("QQQ", 5, 200), BrokerPosition("IWM", 2, 10)), (), 4)
    after = {p.symbol: (p.quantity, dict(p.strategy_quantities), p.unattributed)
             for p in book.positions()}
    assert after["QQQ"] == before["QQQ"]   # prior committed state intact


# --- short exposure --------------------------------------------------------
def test_short_unattributed_and_attributed_reconcile():
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("TLT", -6, 90),), (), 1)   # 6 short, unattributed
    assert book.quantity("TLT") == -6 and book.unattributed("TLT") == -6
    book.apply_execution(_order("TLT", "apo", 2, side=Side.SELL), _fill("c1", "v1", 2, 90, 2))  # -2
    assert book.quantity("TLT") == -8 and book.quantity("TLT", "apo") == -2
    book.replace_from_broker((BrokerPosition("TLT", -8, 90),), (), 3)   # broker agrees
    assert book.quantity("TLT") == -8 and book.unattributed("TLT") == -6


# --- partial + full liquidation of an unattributed position ----------------
def test_partial_then_full_liquidation_of_unattributed():
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("DIA", 4, 100),), (), 1)   # 4 unattributed
    book.replace_from_broker((BrokerPosition("DIA", 1, 100),), (), 2)   # external reduce 4 -> 1
    assert book.quantity("DIA") == 1 and book.unattributed("DIA") == 1
    book.replace_from_broker((), (), 3)                                 # fully gone at broker
    assert book.quantity("DIA") == 0


# --- M11.5 protective-exit / cross-strategy ownership ----------------------
def test_protective_exit_of_unattributed_reduces_not_negative_owns():
    """A protective exit closing an UNATTRIBUTED holding must zero the unattributed exposure, NOT
    book protective_exit = -N (artificial negative ownership), and must reconcile cleanly."""
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("DIA", 2, 100),), (), 1)   # 2 unattributed
    book.apply_execution(_order("DIA", "protective_exit", 2, side=Side.SELL),
                         _fill("c1", "v1", 2, 100, 2))                   # protective sells 2
    assert book.quantity("DIA") == 0
    assert book.quantity("DIA", "protective_exit") == 0                  # no artificial ownership
    assert book.unattributed("DIA") == 0
    book.replace_from_broker((), (), 3)                                  # broker dropped -> clean
    assert book.quantity("DIA") == 0


def test_strategy_closing_its_own_position_zeros_its_ownership():
    book = PositionBook()
    book.apply_execution(_order("AAPL", "turtle", 3), _fill("c1", "v1", 3, 150, 1))
    book.apply_execution(_order("AAPL", "turtle", 3, side=Side.SELL, coid="c2", void="v2"),
                         _fill("c2", "v2", 3, 150, 2))
    assert book.quantity("AAPL") == 0 and book.quantity("AAPL", "turtle") == 0


def test_protective_exit_reduces_unattributed_before_other_strategies():
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("SPY", 2, 50),), (), 1)     # 2 unattributed
    book.apply_execution(_order("SPY", "turtle", 1), _fill("c1", "v1", 1, 50, 2))  # +1 turtle -> 3
    book.apply_execution(_order("SPY", "protective_exit", 3, side=Side.SELL, coid="c2", void="v2"),
                         _fill("c2", "v2", 3, 50, 3))                    # protective closes all 3
    assert book.quantity("SPY") == 0
    assert book.quantity("SPY", "protective_exit") == 0
    assert book.quantity("SPY", "turtle") == 0                          # turtle reduced last
    assert book.unattributed("SPY") == 0


# --- restart recovery: a pure-attributed position survives a consistent reconcile ---
def test_attributed_position_survives_consistent_reconcile():
    book = PositionBook()
    book.apply_execution(_order("AAPL", "turtle", 3), _fill("c1", "v1", 3, 150, 1))
    book.replace_from_broker((BrokerPosition("AAPL", 3, 150),), (), 2)
    assert book.quantity("AAPL") == 3 and book.quantity("AAPL", "turtle") == 3
    assert book.unattributed("AAPL") == 0
