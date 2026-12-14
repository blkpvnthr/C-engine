"""Workstream B (§8/§9/§10) — native C++ fractional-quantity risk contract.

Drives the REAL native RiskEngine directly (not the notional-equivalent gate). Verifies:
backward-compatible whole-share behavior, exact fixed-point fractional accounting, Python/C++
differential parity (whole-share int == same quantity expressed in nanos), native long-only /
oversell rejection, and fractional buying-power / notional / position limits. No floating point.
"""
from __future__ import annotations

import pytest

native = pytest.importorskip("_cengine_native")

SCALE = 1_000_000_000
P = 1_000_000  # $100 in money-ticks


def _request(*, order_id=1, quantity=0, quantity_nanos=0, position=0, position_nanos=0,
             side_buy=True, long_only=False, buying_power=10 ** 13, price=P):
    r = native.RiskRequest()
    r.order_id = order_id
    r.symbol = "AAPL"
    r.side = native.Side.BUY if side_buy else native.Side.SELL
    r.quantity = quantity
    r.quantity_nanos = quantity_nanos
    r.long_only = long_only
    r.price_ticks = price
    r.now_ns = 10 ** 9
    m = native.RiskMarketState()
    m.symbol = "AAPL"
    m.bid_ticks = price - 50
    m.ask_ticks = price + 50
    m.last_ticks = price
    m.timestamp_ns = 10 ** 9
    r.market = m
    a = native.RiskAccountState()
    a.position = position
    a.position_nanos = position_nanos
    a.cash_ticks = buying_power
    a.buying_power_ticks = buying_power
    a.gross_exposure_ticks = 0
    r.account = a
    return r


def _eval(**kw):
    return native.RiskEngine().evaluate(_request(**kw))


def test_whole_share_backward_compatible():
    d = _eval(quantity=10)
    assert d.accepted
    assert d.calculated_notional_ticks == 10 * P           # $1000
    assert d.projected_position == 10
    assert d.projected_position_nanos == 10 * SCALE        # exact nanos mirror


def test_fractional_exact_accounting():
    # 1.5 shares @ $100 -> $150 notional, projected 1.5 shares exact
    d = _eval(quantity_nanos=3 * SCALE // 2)
    assert d.accepted
    assert d.calculated_notional_ticks == 150 * (P // 100)  # $150
    assert d.projected_position_nanos == 3 * SCALE // 2      # 1.5e9 exact
    assert d.projected_position == 1                         # whole-share projection toward zero


def test_python_cpp_parity_wholeshare_vs_nanos():
    # the SAME order expressed as int shares vs nanos must give identical risk decisions
    whole = _eval(quantity=7)
    nanos = _eval(quantity_nanos=7 * SCALE)
    assert whole.accepted == nanos.accepted
    assert whole.calculated_notional_ticks == nanos.calculated_notional_ticks
    assert whole.projected_position_nanos == nanos.projected_position_nanos


def test_fractional_long_only_blocks_oversell():
    # hold 0.5 shares, sell 0.8 with long_only -> projected negative -> rejected
    d = _eval(quantity_nanos=8 * SCALE // 10, position_nanos=5 * SCALE // 10,
              side_buy=False, long_only=True)
    assert not d.accepted
    assert "long-only" in d.message.lower()


def test_fractional_partial_sell_within_position_ok():
    # hold 0.5, sell 0.3 long-only -> projected 0.2 -> accepted
    d = _eval(quantity_nanos=3 * SCALE // 10, position_nanos=5 * SCALE // 10,
              side_buy=False, long_only=True)
    assert d.accepted
    assert d.projected_position_nanos == 2 * SCALE // 10     # 0.2 shares exact


def test_fractional_buying_power_rejects():
    # 0.5 share @ $100 = $50 notional, buying power $10 -> rejected on buying power
    d = _eval(quantity_nanos=SCALE // 2, buying_power=10 * (P // 100))
    assert not d.accepted
    assert "buying power" in d.message.lower()


def test_fractional_notional_fits_buying_power_accepts():
    # 0.5 share @ $100 = $50, buying power $100 -> accepted
    d = _eval(quantity_nanos=SCALE // 2, buying_power=100 * (P // 100))
    assert d.accepted


# ----------------------------------------------- §2 randomized differential + edge-case audit
def test_randomized_wholeshare_vs_nanos_parity():
    import random
    rng = random.Random(20261214)
    for _ in range(400):
        qty = rng.randint(1, 5000)
        price = rng.randint(1, 5_000_000)
        pos = rng.randint(-2000, 2000)
        bp = rng.randint(0, 10 ** 12)
        whole = _eval(quantity=qty, position=pos, buying_power=bp, price=price,
                      order_id=rng.randint(1, 10 ** 9))
        nanos = _eval(quantity_nanos=qty * SCALE, position_nanos=pos * SCALE, buying_power=bp,
                      price=price, order_id=rng.randint(1, 10 ** 9))
        # identical economic decision + exact nanos mirror of projected position
        assert whole.accepted == nanos.accepted, (qty, price, pos, bp)
        assert whole.calculated_notional_ticks == nanos.calculated_notional_ticks
        assert whole.projected_position_nanos == nanos.projected_position_nanos


def test_conflicting_fields_rejected():
    # §3 audit: an inconsistent dual representation (both set) is REJECTED, not silently resolved
    d = _eval(quantity=10, quantity_nanos=SCALE // 2)
    assert not d.accepted and "conflicting" in d.message.lower()


def test_zero_both_fields_rejected():
    d = _eval(quantity=0, quantity_nanos=0)
    assert not d.accepted and "quantity must be positive" in d.message.lower()


def test_negative_nanos_rejected():
    d = _eval(quantity_nanos=-SCALE)
    assert not d.accepted


def test_overflow_quantity_is_rejected_not_ub():
    # astronomically large nano quantity * price must reject on overflow, never wrap
    d = _eval(quantity_nanos=(1 << 62), price=P)
    assert not d.accepted


def test_buy_notional_rounds_up_sell_rounds_down():
    # §3 audit: buy-side reserved capital must NOT underestimate -> ceil; sell-side floors.
    third = SCALE // 3            # 333_333_333 nanos -> fractional notional
    buy = _eval(quantity_nanos=third, price=P, buying_power=10 ** 12, side_buy=True)
    sell = _eval(quantity_nanos=third, position_nanos=SCALE, price=P, side_buy=False)
    ceil = (third * P + SCALE - 1) // SCALE
    floor = (third * P) // SCALE
    assert buy.calculated_notional_ticks == ceil     # buy never underestimates
    assert sell.calculated_notional_ticks == floor   # sell never overestimates proceeds
    assert ceil == floor + 1                          # the 1-tick difference is real here
