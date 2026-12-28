"""M11.4 fractional last-mile: the live order path carries an exact fractional Quantity
from the quantity policy through OrderIntent -> RiskDecision -> OrderManager -> venue ->
fills. The native risk/reservation contract was already fractional-aware; these cover the
carriers + wiring. Whole-share behavior is byte-identical when fractional_quantity is None."""

from __future__ import annotations

import pytest

from cengine.quantity import Quantity
from order_manager import OrderIntent, OrderType, RiskDecision, Side, TimeInForce


def _intent(**kw) -> OrderIntent:
    base = dict(symbol="AAPL", side=Side.BUY, quantity=0, order_type=OrderType.MARKET,
                time_in_force=TimeInForce.DAY, created_ns=10, client_order_id="c1")
    base.update(kw)
    return OrderIntent(**base)


# ── OrderIntent carrier (Seam 3a) ──────────────────────────────────────────

def test_fractional_intent_validates_with_zero_whole_part():
    # 2.5 shares, sub-share whole part may be 0 (e.g. a 0.25-share order).
    intent = _intent(quantity=0, fractional_quantity=Quantity.parse("2.5"))
    intent.validate()  # must not raise
    assert intent.fractional_quantity.units == 2_500_000_000


def test_fractional_intent_rejects_nonpositive_quantity():
    with pytest.raises(ValueError, match="fractional_quantity must be positive"):
        _intent(fractional_quantity=Quantity.zero()).validate()
    with pytest.raises(ValueError, match="cannot be negative"):
        _intent(quantity=-1, fractional_quantity=Quantity.parse("1.5")).validate()


def test_whole_share_intent_is_unchanged_without_fractional():
    _intent(quantity=5, fractional_quantity=None).validate()  # ok
    with pytest.raises(ValueError, match="quantity must be positive"):
        _intent(quantity=0, fractional_quantity=None).validate()


# ── RiskDecision carrier (Seam 3c) ─────────────────────────────────────────

def _decision(**kw) -> RiskDecision:
    base = dict(approved=True, decision_id="d1", policy_version="v1", decided_ns=5)
    base.update(kw)
    return RiskDecision(**base)


def test_fractional_decision_within_request_is_valid():
    intent = _intent(fractional_quantity=Quantity.parse("2.5"))
    _decision(approved_quantity_nanos=2_500_000_000).validate_for(intent)  # full approval ok
    _decision(approved_quantity_nanos=1_000_000_000).validate_for(intent)  # reduced ok


def test_fractional_decision_cannot_increase_request():
    intent = _intent(fractional_quantity=Quantity.parse("2.0"))
    with pytest.raises(ValueError, match="cannot increase"):
        _decision(approved_quantity_nanos=3_000_000_000).validate_for(intent)


def test_fractional_decision_requires_positive_approval():
    intent = _intent(fractional_quantity=Quantity.parse("2.0"))
    with pytest.raises(ValueError, match="approved fractional quantity must be positive"):
        _decision(approved_quantity_nanos=0).validate_for(intent)


def test_whole_share_decision_path_unchanged():
    intent = _intent(quantity=10, fractional_quantity=None)
    _decision(approved_quantity=10).validate_for(intent)
    _decision(approved_quantity=4).validate_for(intent)
    with pytest.raises(ValueError, match="cannot increase"):
        _decision(approved_quantity=11).validate_for(intent)


# ── ExecutionUpdate + ManagedOrder fractional carriers (Seams 3d/3e) ────────

from order_manager import ExecutionUpdate, ManagedOrder, OrderStatus


def test_execution_update_fractional_fill_requires_price_even_with_zero_whole():
    # A 0.25-share fill: whole part 0, nanos > 0 -> still needs a fill price.
    with pytest.raises(ValueError, match="fill price required"):
        ExecutionUpdate("c1", "v1", OrderStatus.PARTIALLY_FILLED, 5,
                        last_fill_quantity=0, last_fill_nanos=250_000_000).validate()
    ExecutionUpdate("c1", "v1", OrderStatus.PARTIALLY_FILLED, 5, last_fill_quantity=0,
                    last_fill_nanos=250_000_000, last_fill_price_ticks=1000,
                    cumulative_filled_nanos=250_000_000).validate()  # ok


def test_execution_update_rejects_negative_nanos():
    with pytest.raises(ValueError, match="cumulative fill nanos cannot be negative"):
        ExecutionUpdate("c1", "v1", OrderStatus.PARTIALLY_FILLED, 5,
                        cumulative_filled_nanos=-1).validate()


def test_managed_order_fractional_remaining_in_nanos():
    order = ManagedOrder(intent=_intent(fractional_quantity=Quantity.parse("2.5")),
                         client_order_id="c1", approved_quantity_nanos=2_500_000_000)
    assert order.is_fractional()
    assert order.remaining_nanos() == 2_500_000_000
    order.cumulative_filled_nanos = 1_000_000_000
    assert order.remaining_nanos() == 1_500_000_000


def test_managed_order_wholeshare_is_not_fractional():
    order = ManagedOrder(intent=_intent(quantity=5), client_order_id="c1", approved_quantity=5)
    assert not order.is_fractional()
    assert order.remaining_nanos() == 0
    assert order.remaining_quantity() == 5


# ── OrderManager.submit forwarding (Seam 3b) ───────────────────────────────

from order_manager import ExecutionAck, OrderManager


class _FracRisk:
    def __init__(self): self.seen = "unset"
    def evaluate(self, intent, *, fractional_quantity=None):
        self.seen = fractional_quantity
        return RiskDecision(
            True, "d1", "v1", intent.created_ns,
            approved_quantity=(fractional_quantity.whole_shares_toward_zero()
                               if fractional_quantity else intent.quantity),
            approved_quantity_nanos=(fractional_quantity.units if fractional_quantity else None))


class _RecVenue:
    def __init__(self): self.submitted = None
    def submit(self, intent):
        self.submitted = intent
        return ExecutionAck(intent.client_order_id, "v-1", intent.created_ns + 1)
    def cancel(self, **kw): return None


@pytest.mark.asyncio
async def test_submit_forwards_fractional_to_risk_and_venue():
    risk, venue = _FracRisk(), _RecVenue()
    mgr = OrderManager(risk_engine=risk, venue=venue)
    order = await mgr.submit(_intent(quantity=0, fractional_quantity=Quantity.parse("2.5"),
                                     client_order_id="cf1"))
    assert risk.seen is not None and risk.seen.units == 2_500_000_000      # forwarded to risk
    assert order.approved_quantity_nanos == 2_500_000_000                  # carried on the order
    assert venue.submitted.fractional_quantity.units == 2_500_000_000      # carried to the venue
    assert order.status is OrderStatus.SUBMITTED


@pytest.mark.asyncio
async def test_submit_wholeshare_keeps_single_arg_evaluate():
    # Back-compat: an engine whose evaluate takes only `intent` still works for whole shares.
    class _WholeRisk:
        def evaluate(self, intent):
            return RiskDecision(True, "d", "v", intent.created_ns, approved_quantity=intent.quantity)
    venue = _RecVenue()
    mgr = OrderManager(risk_engine=_WholeRisk(), venue=venue)
    order = await mgr.submit(_intent(quantity=5, client_order_id="cw1"))
    assert order.approved_quantity == 5 and order.approved_quantity_nanos is None
    assert venue.submitted.fractional_quantity is None


# ── OrderManager.reconcile fractional fill accounting (Seam 3f) ─────────────

@pytest.mark.asyncio
async def test_fractional_order_fills_in_nanos_with_weighted_avg_price():
    mgr = OrderManager(risk_engine=_FracRisk(), venue=_RecVenue())
    order = await mgr.submit(_intent(quantity=0, fractional_quantity=Quantity.parse("2.5"),
                                     client_order_id="cff"))
    assert order.venue_order_id == "v-1" and order.is_fractional()

    # Partial fractional fill: 1.0 share @ 0.1000 (1000 ticks).
    o1 = await mgr.reconcile(ExecutionUpdate(
        "cff", "v-1", OrderStatus.PARTIALLY_FILLED, 20,
        cumulative_filled_quantity=1, last_fill_quantity=1, last_fill_price_ticks=1000,
        venue_sequence=1, cumulative_filled_nanos=1_000_000_000, last_fill_nanos=1_000_000_000))
    assert o1.status is OrderStatus.PARTIALLY_FILLED
    assert o1.cumulative_filled_nanos == 1_000_000_000

    # Remaining 1.5 share @ 0.1100 (1100 ticks) completes the 2.5-share order.
    o2 = await mgr.reconcile(ExecutionUpdate(
        "cff", "v-1", OrderStatus.FILLED, 21,
        cumulative_filled_quantity=2, last_fill_quantity=1, last_fill_price_ticks=1100,
        venue_sequence=2, cumulative_filled_nanos=2_500_000_000, last_fill_nanos=1_500_000_000))
    assert o2.status is OrderStatus.FILLED
    assert o2.cumulative_filled_nanos == 2_500_000_000
    assert o2.remaining_nanos() == 0
    # weighted avg: (1000*1.0 + 1100*1.5) / 2.5 = 1060
    assert abs(o2.average_fill_price_ticks - 1060.0) < 1e-6


# ── Quantity policy fractional sizing (Seam 1c) + _to_order_intent (Seam 2) ──

import types
from trade import VolatilityScaledQuantityPolicy, CandidateRouter
from cengine.execution_policy import ConfiguredExecutionPolicy
from cengine.strategy_state import StrategyStateBook
from strategies import SignalSide, StrategyName, TradeCandidate


class _Acct:
    def snapshot(self):
        return types.SimpleNamespace(equity_ticks=8_220_000, buying_power_ticks=8_220_000)


class _ATR:
    def atr_ticks(self, symbol):
        return 50_000


def _cand(side=SignalSide.LONG, price_ticks=4_000_000):
    return TradeCandidate(StrategyName.TURTLE, "XLE", side, 1, price_ticks, "t")


def test_volatility_policy_returns_exact_fractional_quantity():
    pol = VolatilityScaledQuantityPolicy(account=_Acct(), atr=_ATR(), risk_fraction=0.02,
                                         fallback_shares=1, fractional=True)
    q = pol.quantity_for(_cand(price_ticks=4_000_000))
    assert isinstance(q, Quantity)
    assert 0 < q.units < 1_000_000_000   # a sub-share fraction a whole-share policy floors to 0


def test_volatility_policy_wholeshare_int_when_gate_off():
    pol = VolatilityScaledQuantityPolicy(account=_Acct(), atr=_ATR(), risk_fraction=0.02,
                                         fallback_shares=1)
    assert isinstance(pol.quantity_for(_cand()), int)


class _QtyPol:
    def quantity_for(self, candidate):
        return Quantity.parse("0.5")


class _RouteManager:
    def __init__(self): self.intents = []
    async def submit(self, intent): self.intents.append(intent)


@pytest.mark.asyncio
async def test_to_order_intent_carries_fractional_quantity():
    mgr = _RouteManager()
    router = CandidateRouter(
        order_manager=mgr, entry_quantity_policy=_QtyPol(),
        exit_quantity_provider=_QtyPol(),
        execution_policy=ConfiguredExecutionPolicy(OrderType.MARKET, TimeInForce.DAY),
        strategy_state=StrategyStateBook())
    submitted, _ = await router.route((_cand(SignalSide.LONG),))
    assert submitted == 1
    intent = mgr.intents[0]
    assert intent.fractional_quantity is not None
    assert intent.fractional_quantity.units == 500_000_000  # 0.5 share
    assert intent.quantity == 0  # sub-share: whole part 0


# ── Full gated END-TO-END through SimulatedBroker (Seam 5/6 + whole path) ────

from cengine.mock_broker import SimulatedBroker, FillPlan


@pytest.mark.asyncio
async def test_end_to_end_fractional_order_fills_through_simulated_broker():
    broker = SimulatedBroker(default_plan=FillPlan.PARTIAL_THEN_FULL,
                             default_fill_price_ticks=4_000_000)
    mgr = OrderManager(risk_engine=_FracRisk(), venue=broker)
    order = await mgr.submit(_intent(symbol="XLE", quantity=0,
                                     fractional_quantity=Quantity.parse("0.5"),
                                     client_order_id="e2e"))
    vid = order.venue_order_id
    final = order
    while (u := broker.next_update(vid)) is not None:
        final = await mgr.reconcile(u)
    assert final.status is OrderStatus.FILLED
    assert final.cumulative_filled_nanos == 500_000_000   # exactly 0.5 share filled
    assert final.remaining_nanos() == 0
    assert final.average_fill_price_ticks == 4_000_000.0


@pytest.mark.asyncio
async def test_end_to_end_wholeshare_unaffected_through_simulated_broker():
    # Gate-off byte-identity: a whole-share order through the same broker, no nanos.
    broker = SimulatedBroker(default_plan=FillPlan.FULL, default_fill_price_ticks=1000)

    class _WholeRisk:
        def evaluate(self, intent):
            return RiskDecision(True, "d", "v", intent.created_ns, approved_quantity=intent.quantity)
    mgr = OrderManager(risk_engine=_WholeRisk(), venue=broker)
    order = await mgr.submit(_intent(symbol="AAPL", quantity=3, client_order_id="ws"))
    final = order
    while (u := broker.next_update(order.venue_order_id)) is not None:
        final = await mgr.reconcile(u)
    assert final.status is OrderStatus.FILLED
    assert final.cumulative_filled_quantity == 3
    assert final.cumulative_filled_nanos == 0 and not final.is_fractional()


# ── Fractional POSITION lifecycle: PositionBook nanos + exits (Seam A/B) ─────

from cengine.portfolio import PositionBook
from trade import StrategyOwnedExitProvider

_TURTLE = StrategyName.TURTLE.value


def _order(symbol, side, frac, strat=_TURTLE, coid="o"):
    intent = OrderIntent(symbol, side, 0, OrderType.MARKET, TimeInForce.DAY,
                         fractional_quantity=Quantity.parse(frac), strategy_id=strat,
                         created_ns=10, client_order_id=coid)
    return ManagedOrder(intent=intent, client_order_id=coid, venue_order_id="v-"+coid,
                        approved_quantity_nanos=Quantity.parse(frac).units)


def test_fractional_position_accumulates_and_closes_exactly():
    book = PositionBook()
    # Buy 0.5 share -> exact fractional position; whole-share view floors to 0.
    book.apply_accepted_fill(_order("XLE", Side.BUY, "0.5", coid="b1"), 0, 1000, 10,
                             incremental_nanos=500_000_000)
    assert book.quantity_nanos("XLE") == 500_000_000
    assert book.quantity_nanos("XLE", _TURTLE) == 500_000_000
    assert book.quantity("XLE") == 0            # whole floor (byte-identical int view)

    # Add another 0.75 -> 1.25 exact; whole view now 1.
    book.apply_accepted_fill(_order("XLE", Side.BUY, "0.75", coid="b2"), 0, 1200, 11,
                             incremental_nanos=750_000_000)
    assert book.quantity_nanos("XLE") == 1_250_000_000
    assert book.quantity("XLE") == 1

    # Exit provider closes EXACTLY the owned fraction (no stranded remainder).
    exit_cand = TradeCandidate(StrategyName.TURTLE, "XLE", SignalSide.EXIT_LONG, 1, 9_000_000, "x")
    close_q = StrategyOwnedExitProvider(book).quantity_to_close(exit_cand)
    assert isinstance(close_q, Quantity) and close_q.units == 1_250_000_000

    # Apply the full fractional close -> flat.
    book.apply_accepted_fill(_order("XLE", Side.SELL, "1.25", coid="s1"), 0, 1300, 12,
                             incremental_nanos=1_250_000_000)
    assert book.quantity_nanos("XLE") == 0
    assert book.quantity("XLE") == 0
    assert book.quantity_nanos("XLE", _TURTLE) == 0


def test_wholeshare_position_is_byte_identical_int_view():
    book = PositionBook()
    book.apply_accepted_fill(ManagedOrder(
        intent=OrderIntent("AAPL", Side.BUY, 3, OrderType.MARKET, TimeInForce.DAY,
                           strategy_id=_TURTLE, created_ns=10, client_order_id="w1"),
        client_order_id="w1", venue_order_id="vw1"), 3, 1000, 10)
    assert book.quantity("AAPL") == 3
    assert book.quantity_nanos("AAPL") == 3_000_000_000  # exact == int*1e9
    assert StrategyOwnedExitProvider(book).quantity_to_close(
        TradeCandidate(StrategyName.TURTLE, "AAPL", SignalSide.EXIT_LONG, 1, 1000, "x")) == 3


# ── PortfolioQuantityPolicy fractional path (Seam 1f) ──────────────────────

from cengine.portfolio_pipeline import PortfolioQuantityPolicy


def test_portfolio_policy_fractional_returns_quantity():
    pol = PortfolioQuantityPolicy(fractional=True)
    pol.set_quantities({"XLE": 0}, entry_nanos={"XLE": 250_000_000})  # 0.25 share
    q = pol.quantity_for(types.SimpleNamespace(symbol="XLE"))
    assert isinstance(q, Quantity) and q.units == 250_000_000


def test_portfolio_policy_fractional_whole_nanos_returns_int():
    pol = PortfolioQuantityPolicy(fractional=True)
    pol.set_quantities({"XLE": 3}, entry_nanos={"XLE": 3_000_000_000})
    assert pol.quantity_for(types.SimpleNamespace(symbol="XLE")) == 3  # exact whole -> int


def test_portfolio_policy_wholeshare_byte_identical():
    pol = PortfolioQuantityPolicy()  # gate off
    pol.set_quantities({"XLE": 3}, entry_nanos={"XLE": 250_000_000})
    assert pol.quantity_for(types.SimpleNamespace(symbol="XLE")) == 3  # ignores nanos when off
