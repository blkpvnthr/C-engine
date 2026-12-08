"""Translate a dashboard manual-order request into the engine's canonical OrderIntent.

Deliberately conservative: the deployed engine's ``OrderIntent.quantity`` is an integer
(the Quantity nano-unit path is not integrated on the running runtime), and a limit/stop
order needs a validated price-tick conversion. So this supports MARKET orders with an
integer share quantity only; anything else raises :class:`UnsupportedManualOrder` and
the consumer records an honest 'rejected' outcome — never a guessed order.

``client_order_id`` and ``correlation_id`` are set to the request id, so the
OrderManager's own client-order-id dedup is a SECOND idempotency layer beneath the
consumer's outbox: a redelivered manual order can never double-submit.
"""

from __future__ import annotations

from manual_order_consumer import ManualOrderRequest
from order_manager import OrderIntent, OrderType, Side, TimeInForce

MANUAL_STRATEGY_ID = "manual:dashboard"

_TIF = {
    "day": TimeInForce.DAY,
    "gtc": TimeInForce.GTC,
    "ioc": TimeInForce.IOC,
    "fok": TimeInForce.FOK,
}
_SIDE = {"buy": Side.BUY, "sell": Side.SELL}


class UnsupportedManualOrder(ValueError):
    """The manual order cannot be safely translated to the engine's OrderIntent."""


def build_order_intent(req: ManualOrderRequest, *, created_ns: int) -> OrderIntent:
    if req.order_type != "market":
        raise UnsupportedManualOrder(
            f"{req.order_type!r} orders are not yet supported by the manual-order bridge "
            "(market only until tick-scale conversion is validated)"
        )
    if req.notional is not None:
        raise UnsupportedManualOrder(
            "notional ($) orders are not supported (the deployed engine sizes in integer shares)"
        )
    if req.qty is None:
        raise UnsupportedManualOrder("share quantity is required")
    try:
        q = float(req.qty)
    except (TypeError, ValueError) as exc:
        raise UnsupportedManualOrder(f"invalid quantity {req.qty!r}") from exc
    if q <= 0:
        raise UnsupportedManualOrder("quantity must be positive")
    if abs(q - round(q)) > 1e-9:
        raise UnsupportedManualOrder(
            "fractional quantity is not supported (the deployed engine trades integer shares)"
        )

    side = _SIDE.get(req.side)
    if side is None:
        raise UnsupportedManualOrder(f"side {req.side!r} is invalid (expected buy/sell)")

    tif = _TIF.get(req.time_in_force)
    if tif is None:
        raise UnsupportedManualOrder(
            f"time_in_force {req.time_in_force!r} is not supported by the engine "
            f"(expected one of {sorted(_TIF)})"
        )

    intent = OrderIntent(
        symbol=req.symbol.upper().strip(),
        side=side,
        quantity=int(round(q)),
        order_type=OrderType.MARKET,
        time_in_force=tif,
        strategy_id=MANUAL_STRATEGY_ID,
        correlation_id=req.request_id,
        client_order_id=req.request_id,
        created_ns=created_ns,
    )
    intent.validate()
    return intent
