"""Broker-side fractional reconciliation (fractional increment 9).

``PositionBook.replace_from_broker`` must honour EXACT fractional broker quantities (nano-units)
rather than flooring to whole shares: the M11.1 attribution-containment invariant and the M11-P0
unattributed drift guard must both hold at sub-share precision, and a fractional broker position
must land in the nano ledger exactly. Whole-share brokers (``quantity_nanos == 0``, every existing
caller) stay byte-identical. The venue's position producer must map Alpaca's decimal ``qty`` into
exact nanos instead of truncating it to an int.
"""
import pytest

from cengine.portfolio import BrokerPosition, PositionBook
from cengine.quantity import Quantity
from order_manager import ManagedOrder, OrderIntent, OrderType, Side, TimeInForce

_STRAT = "turtle"


def _frac_order(symbol, side, frac, coid):
    intent = OrderIntent(symbol, side, 0, OrderType.MARKET, TimeInForce.DAY,
                         fractional_quantity=Quantity.parse(frac), strategy_id=_STRAT,
                         created_ns=10, client_order_id=coid)
    return ManagedOrder(intent=intent, client_order_id=coid, venue_order_id="v-" + coid,
                        approved_quantity_nanos=Quantity.parse(frac).units)


# ── exact fractional broker position ────────────────────────────────────────

def test_fractional_broker_position_lands_in_nano_ledger_exactly():
    book = PositionBook()
    book.replace_from_broker(
        (BrokerPosition("DIA", 2, 100, quantity_nanos=2_500_000_000),), (), 1)
    assert book.quantity_nanos("DIA") == 2_500_000_000     # exact 2.5 shares, not floored to 2e9
    assert book.quantity("DIA") == 2                        # whole-share floor view
    assert book.unattributed_quantity("DIA") == 2           # floor of 2.5 unowned residual


def test_whole_share_broker_is_byte_identical():
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("AAPL", 2, 100),), (), 1)   # no quantity_nanos
    assert book.quantity("AAPL") == 2
    assert book.quantity_nanos("AAPL") == 2_000_000_000     # == int * 1e9


# ── sub-share attribution containment ───────────────────────────────────────

def test_subshare_overclaim_fails_containment():
    book = PositionBook()
    # Strategy owns EXACTLY 2.5 shares (hard fill evidence).
    book.apply_accepted_fill(_frac_order("XLE", Side.BUY, "2.5", "b1"), 0, 1000, 10,
                             incremental_nanos=2_500_000_000)
    # Broker authoritatively holds only 2.1 shares -> strategy over-claims 0.4 share. A whole-share
    # floor (2 vs 2) would WRONGLY accept; the exact nano check must REJECT (diverged from broker).
    with pytest.raises(RuntimeError, match="diverged from broker"):
        book.replace_from_broker(
            (BrokerPosition("XLE", 2, 1000, quantity_nanos=2_100_000_000),), (), 20)


def test_subshare_containment_accepts_when_contained():
    book = PositionBook()
    book.apply_accepted_fill(_frac_order("XLE", Side.BUY, "2.1", "b1"), 0, 1000, 10,
                             incremental_nanos=2_100_000_000)
    # Broker holds 2.5 (>= 2.1 attributed, same direction) -> residual 0.4 share unattributed.
    book.replace_from_broker(
        (BrokerPosition("XLE", 2, 1000, quantity_nanos=2_500_000_000),), (), 20)
    assert book.quantity_nanos("XLE") == 2_500_000_000
    assert book.quantity_nanos("XLE", _STRAT) == 2_100_000_000    # exact attribution preserved
    # residual = total - attributed = 0.4e9 (unattributed nanos); whole-share floor view is 0.
    assert book.unattributed_quantity("XLE") == 0


# ── sub-share unattributed drift guard ──────────────────────────────────────

def test_subshare_unattributed_drift_guard():
    book = PositionBook()
    # First observation: 1.5 shares, no strategy owns any -> fixed baseline 1.5 unattributed.
    book.replace_from_broker((BrokerPosition("SPY", 1, 50, quantity_nanos=1_500_000_000),), (), 1)
    assert book.quantity_nanos("SPY") == 1_500_000_000
    # Unexplained GROWTH to 2.5 (no new fills) -> phantom exposure beyond the fixed baseline, reject.
    with pytest.raises(RuntimeError, match="diverged from broker"):
        book.replace_from_broker(
            (BrokerPosition("SPY", 2, 50, quantity_nanos=2_500_000_000),), (), 3)
    # Committed state untouched by the rejection (atomic): still 1.5.
    assert book.quantity_nanos("SPY") == 1_500_000_000
    # External SHRINK to 0.5 is allowed (unowned shares liquidated externally).
    book.replace_from_broker((BrokerPosition("SPY", 0, 50, quantity_nanos=500_000_000),), (), 4)
    assert book.quantity_nanos("SPY") == 500_000_000


# ── venue producer maps decimal qty to exact nanos ──────────────────────────

def test_venue_maps_fractional_qty_to_exact_nanos():
    from cengine.execution import AlpacaExecutionVenue
    bp = AlpacaExecutionVenue._broker_position(
        {"symbol": "aapl", "qty": "2.5", "avg_entry_price": "100.00"})
    assert isinstance(bp, BrokerPosition)
    assert bp.symbol == "AAPL"
    assert bp.quantity == 2
    assert bp.quantity_nanos == 2_500_000_000
    assert bp.average_entry_price_ticks == 1_000_000       # 100.00 * PRICE_SCALE(10_000)


def test_venue_maps_whole_qty_byte_identical():
    from cengine.execution import AlpacaExecutionVenue
    bp = AlpacaExecutionVenue._broker_position(
        {"symbol": "DIA", "qty": "3", "avg_entry_price": "50.00"})
    assert bp.quantity == 3
    assert bp.quantity_nanos == 3_000_000_000


def test_positions_copy_preserves_exact_nano_ledger():
    # PositionBook.positions() returns Position COPIES; it must carry the exact nano ledger, not
    # just the whole-share floor. A sub-1-share holding (floor 0) whose quantity_nanos was dropped
    # vanished from every nano-aware consumer (exposure, position counts) — diverging from the broker.
    book = PositionBook()
    book.replace_from_broker((
        BrokerPosition("XLF", 135, 5_488),                             # 135 whole shares
        BrokerPosition("XLV", 0, 17_754, quantity_nanos=714_435_000),  # 0.714435 shares, floor 0
    ), (), 1)
    copies = {p.symbol: p for p in book.positions()}
    assert copies["XLF"].quantity == 135
    assert copies["XLF"].quantity_nanos == 135 * 1_000_000_000      # effective nanos, not 0
    # the sub-1-share position survives in the copy with its EXACT nanos despite a whole-share floor 0
    assert copies["XLV"].quantity == 0
    assert copies["XLV"].quantity_nanos == 714_435_000
