"""Build a canonical OrderIntent from a dashboard manual-order request.

Safe first iteration: MARKET orders with an integer share quantity only — the live
engine's OrderIntent carries an integer ``quantity`` (fractional/notional need the
Quantity path, not integrated on the deployed runtime), and a limit order would require
a validated tick-scale conversion. Everything unsupported is rejected with a typed
``UnsupportedManualOrder`` so the consumer records an honest 'rejected' outcome rather
than guessing. Uses the REAL order_manager types (import-light, no native).
"""

from __future__ import annotations

import pytest

from manual_order_consumer import ManualOrderRequest
from manual_order_intent import UnsupportedManualOrder, build_order_intent
from order_manager import OrderType, Side, TimeInForce


def _req(symbol="SPY", side="buy", qty=3, notional=None, otype="market", tif="day"):
    return ManualOrderRequest(
        request_id="mo_x1", account="account01", symbol=symbol, side=side, qty=qty,
        notional=notional, order_type=otype, time_in_force=tif, limit_price=None,
        stop_price=None, extended_hours=False,
    )


def test_builds_market_buy_intent():
    intent = build_order_intent(_req(side="buy", qty=3), created_ns=123)
    assert intent.symbol == "SPY"
    assert intent.side is Side.BUY
    assert intent.quantity == 3
    assert intent.order_type is OrderType.MARKET
    assert intent.time_in_force is TimeInForce.DAY
    assert intent.created_ns == 123
    intent.validate()  # must be a valid intent the OrderManager will accept


def test_builds_market_sell_intent():
    intent = build_order_intent(_req(side="sell", qty=5), created_ns=1)
    assert intent.side is Side.SELL
    assert intent.quantity == 5


def test_request_id_is_client_order_id_for_idempotency():
    intent = build_order_intent(_req(), created_ns=1)
    assert intent.client_order_id == "mo_x1"
    assert intent.correlation_id == "mo_x1"
    assert intent.strategy_id.startswith("manual")


def test_rejects_fractional_quantity():
    with pytest.raises(UnsupportedManualOrder):
        build_order_intent(_req(qty=1.5), created_ns=1)


def test_rejects_notional_order():
    with pytest.raises(UnsupportedManualOrder):
        build_order_intent(_req(qty=None, notional=500.0), created_ns=1)


def test_rejects_zero_quantity():
    with pytest.raises(UnsupportedManualOrder):
        build_order_intent(_req(qty=0), created_ns=1)


def test_rejects_limit_order_for_now():
    with pytest.raises(UnsupportedManualOrder):
        build_order_intent(_req(otype="limit"), created_ns=1)


def test_maps_supported_time_in_force():
    assert build_order_intent(_req(tif="gtc"), created_ns=1).time_in_force is TimeInForce.GTC
    assert build_order_intent(_req(tif="ioc"), created_ns=1).time_in_force is TimeInForce.IOC
    assert build_order_intent(_req(tif="fok"), created_ns=1).time_in_force is TimeInForce.FOK


def test_rejects_unsupported_time_in_force():
    with pytest.raises(UnsupportedManualOrder):
        build_order_intent(_req(tif="opg"), created_ns=1)  # engine has no OPG


def test_rejects_invalid_side():
    with pytest.raises(UnsupportedManualOrder):
        build_order_intent(_req(side="hold"), created_ns=1)
