"""§1 — shared strictly-long-only invariant, enforced at the production risk-adapter seam."""
from __future__ import annotations

import time

import pytest

from cengine.long_only import long_only_violation

native = pytest.importorskip("_cengine_native")

from cengine.backtesting.risk_gate import SimulatedRiskGate  # noqa: E402
from cengine.portfolio import AccountSnapshot, BrokerPosition  # noqa: E402
from market_data.alpaca_stream import QuoteEvent  # noqa: E402
from native_adapters import NativeRiskAdapter, RuntimeState  # noqa: E402
from order_manager import OrderIntent, OrderType, Side, TimeInForce  # noqa: E402

P = 1_000_000


# ---------------------------------------------------------- pure invariant
def test_long_only_violation_rule():
    assert long_only_violation(side_is_buy=False, quantity=5, projected_position=3) is not None
    assert long_only_violation(side_is_buy=False, quantity=3, projected_position=3) is None
    assert long_only_violation(side_is_buy=False, quantity=10, projected_position=0) is not None
    assert long_only_violation(side_is_buy=True, quantity=100, projected_position=0) is None


# ---------------------------------------- adapter-level enforcement (production seam)
def _state(now, holdings=()):
    st = RuntimeState()
    st.account.replace_from_broker(AccountSnapshot(cash_ticks=100 * P, buying_power_ticks=100 * P,
                                   equity_ticks=100 * P, realized_pnl_ticks=0, updated_ns=now))
    q = QuoteEvent(symbol="AAPL", timestamp_ns=now, bid_price_ticks=P - 10, bid_size=100,
                   bid_exchange="X", ask_price_ticks=P + 10, ask_size=100, ask_exchange="X",
                   conditions=(), tape="C", sequence=1, received_ns=now)
    st.quotes["AAPL"] = q
    if holdings:
        st.positions.replace_from_broker(
            tuple(BrokerPosition(s, n, P) for s, n in holdings), (), now)
    return st


def _order(side, qty, now):
    return OrderIntent(symbol="AAPL", side=side, quantity=qty, order_type=OrderType.MARKET,
                       time_in_force=TimeInForce.DAY, created_ns=now,
                       client_order_id=f"o-{side.value}-{qty}-{now}", strategy_id="")


def test_adapter_long_only_rejects_short_and_oversell():
    now = time.time_ns()
    adapter = NativeRiskAdapter(_state(now), clock=lambda: now, long_only=True)
    assert not adapter.evaluate(_order(Side.SELL, 10, now)).approved        # naked short (flat)
    adapter2 = NativeRiskAdapter(_state(now, holdings=[("AAPL", 10)]), clock=lambda: now,
                                 long_only=True)
    assert not adapter2.evaluate(_order(Side.SELL, 20, now)).approved       # oversell


def test_adapter_default_off_preserves_permissive_behavior():
    now = time.time_ns()
    adapter = NativeRiskAdapter(_state(now), clock=lambda: now)  # long_only defaults OFF
    # native engine alone permits the short (documented behavior preserved)
    assert adapter.evaluate(_order(Side.SELL, 10, now)).approved


def test_long_only_is_reservation_aware():
    now = time.time_ns()
    adapter = NativeRiskAdapter(_state(now, holdings=[("AAPL", 10)]), clock=lambda: now,
                                long_only=True)
    first = adapter.evaluate(_order(Side.SELL, 7, now))      # approves + reserves a sell of 7
    assert first.approved
    second = adapter.evaluate(_order(Side.SELL, 5, now + 1))  # projected 10-7=3; 3-5<0 -> reject
    assert not second.approved and second.reason.startswith("long-only")


# ---------------------------------------- the sim gate delegates to the SHARED invariant
def test_sim_gate_oversell_uses_shared_invariant():
    d = SimulatedRiskGate().evaluate(symbol="AAPL", side="sell", quantity_shares=20,
                                     mark_price_ticks=P, now_ns=time.time_ns(), cash_ticks=100 * P,
                                     buying_power_ticks=100 * P, equity_ticks=100 * P,
                                     holdings={"AAPL": (10, P)})
    assert not d.accepted and d.source == "structural_long_only"
