"""Safety regression: a risk-reducing (close/protective) order must never be blocked
by an UNRELATED held position's missing quote.

Root cause: NativeRiskAdapter._evaluate_locked rejected ANY order when ANY held
position lacked a quote (cross-position coupling), which could suppress a mandatory
-0.5% protective close of a different, breaching position. The fence allows
risk-reducing orders through (valuing unpriceable positions at cost basis).
"""

from __future__ import annotations

from native_adapters import _is_risk_reducing
from order_manager import Side


def test_sell_against_long_is_risk_reducing():
    assert _is_risk_reducing(Side.SELL, 5, position_quantity=10) is True


def test_buy_against_short_is_risk_reducing():
    assert _is_risk_reducing(Side.BUY, 5, position_quantity=-10) is True


def test_buy_adding_to_long_is_not_risk_reducing():
    assert _is_risk_reducing(Side.BUY, 5, position_quantity=10) is False


def test_sell_adding_to_short_is_not_risk_reducing():
    assert _is_risk_reducing(Side.SELL, 5, position_quantity=-10) is False


def test_order_with_no_existing_position_is_not_reducing():
    assert _is_risk_reducing(Side.SELL, 5, position_quantity=0) is False
    assert _is_risk_reducing(Side.BUY, 5, position_quantity=0) is False
