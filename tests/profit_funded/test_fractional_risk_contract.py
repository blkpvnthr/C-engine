"""§5 — native fractional-quantity risk contract AUDIT (verification).

Establishes exactly where fractional-quantity risk invariants are enforced and the one boundary
that is blocked on a native C++ change. Nothing here fabricates native fractional support that does
not exist.

Findings locked by these tests:
- The native ``RiskRequest.quantity`` is an int64 SHARE count (the native fixed-point ``Quantity``
  type exists from M11.4 but is NOT wired into the risk interface) — so a TRUE fractional native
  intent requires a native change + recompile, out of scope for this directive.
- Fractional OVERSELL / long-only is enforced EXACTLY (sub-share granular) by the Python authority
  layer that the directive mandates: the shared ``long_only_violation`` invariant AND the
  authoritative ``PositionLedger`` — both fractional-aware via fixed-point ``Quantity``.
- Buying-power / exposure / price-collar / staleness are gated through the native engine by the
  documented notional-equivalent device (exact at equal notional); see test_fractional_gate.py.
"""
from __future__ import annotations

import pytest

from cengine.long_only import long_only_violation
from cengine.profit_funded import Fill, PositionLedger
from cengine.quantity import Quantity


def test_native_risk_request_quantity_is_integer_shares():
    # Documents the boundary: the native risk intent carries an int share count, not a Quantity.
    native = pytest.importorskip("_cengine_native")
    rr = native.RiskRequest()
    assert isinstance(rr.quantity, int)   # true fractional native intent is a C++ change (blocked)


def test_long_only_is_fractional_exact():
    # selling MORE than the fractional position is blocked at sub-share granularity
    assert long_only_violation(side_is_buy=False, quantity=Quantity.parse("1.5"),
                               projected_position=Quantity.parse("1.0"))
    # a partial fractional sell within the position is allowed
    assert long_only_violation(side_is_buy=False, quantity=Quantity.parse("0.3"),
                               projected_position=Quantity.parse("1.0")) is None


def test_ledger_blocks_fractional_oversell_exactly():
    from cengine.profit_funded.ledger import OversellError
    led = PositionLedger("X")
    led.apply(Fill("b", 1, "buy", Quantity.parse("0.5"), 1_000_000))
    with pytest.raises(OversellError):
        led.apply(Fill("s", 2, "sell", Quantity.parse("0.8"), 1_000_000))
    # an exact fractional partial sell is fine and leaves an exact fractional remainder
    led.apply(Fill("s2", 3, "sell", Quantity.parse("0.2"), 1_000_000))
    assert led.remaining_quantity == Quantity.parse("0.3")


def test_partial_fractional_liquidation_leaves_exact_remainder():
    led = PositionLedger("X")
    led.apply(Fill("b", 1, "buy", Quantity.parse("2.75"), 1_000_000))
    led.apply(Fill("s", 2, "sell", Quantity.parse("1.25"), 1_200_000))
    assert led.remaining_quantity == Quantity.parse("1.5")        # exact, no drift
    assert led.remaining_quantity.units == 1_500_000_000          # nanos exact
