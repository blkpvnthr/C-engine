"""Session-aware execution regression (Finding A, directive §11).

Proves the corrected bypass end-to-end: the regime-intelligence execution path
(`StrategyExecutionBridge.route_recommendations` -> `CandidateRouter.route`) now
honours the canonical execution-eligibility contract, exactly like the primary
path, instead of routing elective entries during a closed session / non-RUNNING
engine. Risk-reducing behaviour and the mock-broker execution contract are used
throughout (no real-capital orders).
"""

from __future__ import annotations

import pytest

from cengine.decision_events import DecisionEventSink
from cengine.execution_eligibility import SessionAwareEligibility
from cengine.execution_policy import ConfiguredExecutionPolicy
from cengine.exposure_registry import ExposureRegistry
from cengine.mock_broker import SimulatedBroker
from cengine.strategy_arbitration import StrategyRecommendation
from cengine.strategy_execution_bridge import StrategyExecutionBridge
from cengine.strategy_families import (
    ExposureDirection,
    StrategyFamily,
    StrategyFamilyRegistry,
)
from cengine.strategy_maturity import ExecutionAuthorization
from cengine.strategy_state import StrategyStateBook
from order_manager import OrderManager, OrderType, RiskDecision, TimeInForce
from trade import CandidateRouter

PRICE = 1_000_000


class _ApproveRisk:
    def evaluate(self, intent):
        return RiskDecision(True, "d", "v", intent.created_ns,
                            approved_quantity=intent.quantity)


class _Qty:
    def quantity_for(self, candidate):
        return 5

    def quantity_to_close(self, candidate):
        return 5


def _rec(symbol="AAPL", family=StrategyFamily.MOMENTUM_CONTINUATION, *,
         now_ns=1_000, direction=ExposureDirection.LONG):
    rec = StrategyRecommendation(
        decision_id=f"{symbol}:{family.value}:{now_ns}", symbol_id=symbol,
        strategy_id="mapped", strategy_family=family, strategy_version="v1",
        regime_version="regime-1.0.0", feature_version="features-1.0.0",
        observation_timestamp=now_ns, expiration_timestamp=now_ns + 10**12,
        exposure_direction=direction, rank_score=0.5)
    rec.conditions_passed = True
    return rec


def _build_bridge(*, ordering=True, session_open=True):
    """Bridge whose router carries the canonical eligibility gate, wired to a
    mock broker. Families are promoted + MOCK-authorized so an eligible entry
    actually routes to the simulated broker."""
    registry = StrategyFamilyRegistry()
    for fam in registry.families():
        registry.mark_mock_execution_eligible(fam, test_authorization=True)
    broker = SimulatedBroker(default_fill_price_ticks=PRICE)
    sink = DecisionEventSink()
    state = StrategyStateBook()
    mgr = OrderManager(risk_engine=_ApproveRisk(), venue=broker, on_audit=None)
    eligibility = SessionAwareEligibility(
        ordering_enabled_fn=lambda: ordering,
        equity_session_open_fn=lambda now_ns: session_open,
    )
    blocked_reasons: list[str] = []
    router = CandidateRouter(
        order_manager=mgr, entry_quantity_policy=_Qty(),
        exit_quantity_provider=_Qty(),
        execution_policy=ConfiguredExecutionPolicy(OrderType.MARKET, TimeInForce.DAY),
        strategy_state=state,
        exposure_authorizer=ExposureRegistry().authorize_entry,
        eligibility=eligibility,
        on_ineligible=blocked_reasons.append,
    )
    bridge = StrategyExecutionBridge(
        router=router, registry=registry, sink=sink,
        price_ticks_fn=lambda s: PRICE,
        authorization=ExecutionAuthorization.MOCK)
    return bridge, broker, blocked_reasons


@pytest.mark.asyncio
async def test_regime_bridge_entry_routes_during_regular_session():
    bridge, broker, _ = _build_bridge(ordering=True, session_open=True)
    out = await bridge.route_recommendations([_rec()], now_ns=2_000)
    assert out.submitted == 1
    assert broker.submitted == 1


@pytest.mark.asyncio
async def test_regime_bridge_entry_blocked_when_session_closed():
    # The exact Finding A bypass: a regime entry must NOT route when equities closed.
    bridge, broker, reasons = _build_bridge(ordering=True, session_open=False)
    out = await bridge.route_recommendations([_rec()], now_ns=2_000)
    assert out.submitted == 0
    assert broker.submitted == 0
    assert reasons == ["equity_session_closed"]


@pytest.mark.asyncio
async def test_regime_bridge_entry_blocked_when_ordering_disabled():
    bridge, broker, reasons = _build_bridge(ordering=False, session_open=True)
    out = await bridge.route_recommendations([_rec()], now_ns=2_000)
    assert out.submitted == 0
    assert broker.submitted == 0
    assert reasons == ["ordering_disabled"]
