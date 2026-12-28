"""Runnable demonstration of fractional-share functionality (prints with -s)."""
import types
import pytest
from cengine.quantity import Quantity
from order_manager import OrderIntent, OrderManager, OrderStatus, OrderType, RiskDecision, Side, TimeInForce
from cengine.mock_broker import SimulatedBroker, FillPlan
from trade import VolatilityScaledQuantityPolicy
from strategies import SignalSide, StrategyName, TradeCandidate


class _Acct:
    def __init__(self, equity): self.e = equity
    def snapshot(self): return types.SimpleNamespace(equity_ticks=self.e, buying_power_ticks=self.e)
class _ATR:
    def atr_ticks(self, s): return 50_000  # $5.00 ATR
class _FracRisk:
    def evaluate(self, intent, *, fractional_quantity=None):
        return RiskDecision(True, "d", "v", intent.created_ns,
            approved_quantity=(fractional_quantity.whole_shares_toward_zero() if fractional_quantity else intent.quantity),
            approved_quantity_nanos=(fractional_quantity.units if fractional_quantity else None))


@pytest.mark.asyncio
async def test_DEMO_small_account_fractional_vs_wholeshare():
    EQUITY = 8_220_000  # $822.00 account (ticks scale 1e4)
    PRICE = 9_000_000   # $900.00 / share
    cand = TradeCandidate(StrategyName.TURTLE, "XLE", SignalSide.LONG, 1, PRICE, "demo")

    whole = VolatilityScaledQuantityPolicy(account=_Acct(EQUITY), atr=_ATR(), risk_fraction=0.02, fallback_shares=1)
    frac  = VolatilityScaledQuantityPolicy(account=_Acct(EQUITY), atr=_ATR(), risk_fraction=0.02, fallback_shares=1, fractional=True)
    wq = whole.quantity_for(cand)
    fq = frac.quantity_for(cand)
    print(f"\n  $822 account, $900 share:")
    print(f"   whole-share policy proposes : {wq} shares  (unaffordable -> native risk REJECTS -> 0 fills)")
    print(f"   fractional policy proposes  : {fq.to_string()} shares  (${int(fq.notional_ticks(PRICE))/10_000:.2f} -> affordable)")

    # Place the fractional order end-to-end through the real OrderManager + broker.
    broker = SimulatedBroker(default_plan=FillPlan.PARTIAL_THEN_FULL, default_fill_price_ticks=PRICE)
    mgr = OrderManager(risk_engine=_FracRisk(), venue=broker)
    intent = OrderIntent("XLE", Side.BUY, fq.whole_shares_toward_zero(), OrderType.MARKET,
                         TimeInForce.DAY, fractional_quantity=fq, created_ns=10, client_order_id="demo1")
    order = await mgr.submit(intent)
    final = order
    while (u := broker.next_update(order.venue_order_id)) is not None:
        final = await mgr.reconcile(u)
    print(f"   order status                : {final.status.value}")
    print(f"   filled (exact)              : {final.cumulative_filled_nanos/1e9:.9f} shares, remaining {final.remaining_nanos()/1e9:.9f}")
    assert final.status is OrderStatus.FILLED
    assert final.cumulative_filled_nanos == fq.units and final.remaining_nanos() == 0
