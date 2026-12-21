"""The protective exit must close the EXACT fractional position, not the whole-share floor.

Live bug: fractional buys but whole-share protective-exit sells stranded the sub-share remainder
every stop (compounding into dust) and gave a sub-share position (whole floor 0) NO protective exit
at all. The close is now sized in exact nanos; whole positions stay byte-identical.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from cengine.quantity import QUANTITY_SCALE
from order_manager import Side
from protective_exit import ProtectiveExitCoordinator

_PX = 10_000  # money-ticks per dollar


class _Positions:
    def __init__(self, positions):
        self._p = positions

    def positions(self):
        return self._p


class _Prices:
    def __init__(self, px_ticks):
        self._px = px_ticks

    def price_ticks(self, _sym):
        return self._px


class _Reservations:
    def projected_position_nanos(self, _sym, auth_nanos):
        return auth_nanos          # no pending exits -> project the full position


class _State:
    def can_submit(self, _sid, _sym):
        return True


class _Orders:
    def __init__(self):
        self.intents = []

    async def submit(self, intent):
        self.intents.append(intent)


def _pos(sym, shares, avg_usd=100.0):
    nanos = int(round(shares * QUANTITY_SCALE))
    cost_ticks = int(round(avg_usd * _PX * shares))      # avg * shares, in price-ticks
    return SimpleNamespace(symbol=sym, quantity=int(shares), quantity_nanos=nanos,
                           cost_ticks=cost_ticks)


def _coord(positions, price_ticks):
    orders = _Orders()
    c = ProtectiveExitCoordinator(
        order_manager=orders, positions=_Positions(positions), price_source=_Prices(price_ticks),
        reservations=_Reservations(), strategy_state=_State(), threshold=-0.005,
        market_open_fn=lambda: True, now_fn=lambda: 1)
    return c, orders


_BREACH = 994_000       # $99.40 vs $100.00 avg = -0.6% (<= -0.5% threshold)
_NO_BREACH = 1_000_000  # $100.00 = 0%


@pytest.mark.asyncio
async def test_fractional_position_closed_exactly_not_floored():
    c, orders = _coord([_pos("XLK", 14.684)], _BREACH)
    await c.scan_and_exit()
    assert len(orders.intents) == 1
    i = orders.intents[0]
    assert i.side is Side.SELL
    assert i.fractional_quantity is not None
    assert i.fractional_quantity.units == 14_684_000_000     # exact close, no stranded 0.684
    assert i.quantity == 14                                   # whole part for projections


@pytest.mark.asyncio
async def test_subshare_only_position_is_now_protected():
    # 0.684 shares -> whole floor 0 -> previously skipped (no exit). Must now close exactly.
    c, orders = _coord([_pos("XLV", 0.684)], _BREACH)
    await c.scan_and_exit()
    assert len(orders.intents) == 1
    assert orders.intents[0].fractional_quantity.units == 684_000_000
    assert orders.intents[0].quantity == 0


@pytest.mark.asyncio
async def test_whole_share_position_byte_identical():
    c, orders = _coord([_pos("XLE", 14.0)], _BREACH)
    await c.scan_and_exit()
    assert len(orders.intents) == 1
    assert orders.intents[0].fractional_quantity is None
    assert orders.intents[0].quantity == 14


@pytest.mark.asyncio
async def test_no_breach_no_close():
    c, orders = _coord([_pos("XLK", 14.684)], _NO_BREACH)
    await c.scan_and_exit()
    assert orders.intents == []
