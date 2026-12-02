"""Canonical execution-eligibility contract + its enforcement in CandidateRouter.

These cover the session-aware execution correction (Finding A): every elective
entry must satisfy one canonical eligibility contract (ordering_enabled + asset-
aware session), enforced at the single routing convergence point, while risk-
reducing closes are NEVER gated. Equity-market closure must not block crypto.
"""

import pytest

from cengine.execution_eligibility import (
    AssetClass,
    EligibilityDecision,
    SessionAwareEligibility,
    default_asset_classifier,
)
from cengine.execution_policy import ConfiguredExecutionPolicy
from cengine.strategy_state import StrategyStateBook
from order_manager import OrderType, TimeInForce
from strategies import SignalSide, StrategyName, TradeCandidate
from trade import CandidateRouter


# --------------------------------------------------------------- the contract
def _elig(*, ordering=True, session_open=True, crypto_fn=None, classifier=None):
    return SessionAwareEligibility(
        ordering_enabled_fn=lambda: ordering,
        equity_session_open_fn=lambda now_ns: session_open,
        crypto_available_fn=crypto_fn,
        asset_classifier=classifier or default_asset_classifier,
    )


def test_equity_entry_blocked_when_session_closed():
    d = _elig(session_open=False).evaluate(symbol="SPY", side=SignalSide.LONG, now_ns=1)
    assert isinstance(d, EligibilityDecision)
    assert not d.allowed
    assert d.reason == "equity_session_closed"


def test_equity_entry_allowed_when_open_and_ordering_enabled():
    d = _elig().evaluate(symbol="SPY", side=SignalSide.LONG, now_ns=1)
    assert d.allowed
    assert d.reason == ""


def test_entry_blocked_when_ordering_disabled_even_if_session_open():
    d = _elig(ordering=False).evaluate(symbol="SPY", side=SignalSide.LONG, now_ns=1)
    assert not d.allowed
    assert d.reason == "ordering_disabled"


def test_exit_never_gated_even_when_closed_and_ordering_disabled():
    d = _elig(ordering=False, session_open=False).evaluate(
        symbol="SPY", side=SignalSide.EXIT_LONG, now_ns=1
    )
    assert d.allowed


def test_short_exit_never_gated():
    d = _elig(ordering=False, session_open=False).evaluate(
        symbol="SPY", side=SignalSide.EXIT_SHORT, now_ns=1
    )
    assert d.allowed


def test_crypto_entry_allowed_when_equity_session_closed():
    # Equity-market closure must not block eligible cryptocurrency execution (§3).
    d = _elig(session_open=False).evaluate(symbol="BTC/USD", side=SignalSide.LONG, now_ns=1)
    assert d.allowed


def test_crypto_entry_still_requires_ordering_enabled():
    d = _elig(ordering=False, session_open=False).evaluate(
        symbol="BTC/USD", side=SignalSide.LONG, now_ns=1
    )
    assert not d.allowed
    assert d.reason == "ordering_disabled"


def test_crypto_entry_blocked_when_crypto_venue_unavailable():
    d = _elig(session_open=False, crypto_fn=lambda sym, now_ns: False).evaluate(
        symbol="BTC/USD", side=SignalSide.LONG, now_ns=1
    )
    assert not d.allowed
    assert d.reason == "crypto_unavailable"


def test_default_classifier_distinguishes_crypto_slash_pairs():
    assert default_asset_classifier("BTC/USD") is AssetClass.CRYPTO
    assert default_asset_classifier("ETH/USD") is AssetClass.CRYPTO
    assert default_asset_classifier("SPY") is AssetClass.EQUITY
    assert default_asset_classifier("SOXL") is AssetClass.EQUITY


# ---------------------------------------------- enforcement inside the router
class _Manager:
    def __init__(self):
        self.intents = []

    async def submit(self, intent):
        self.intents.append(intent)


class _EntryQty:
    def quantity_for(self, candidate):
        return 5


class _ExitQty:
    def quantity_to_close(self, candidate):
        return 3


def _cand(side, symbol="SPY"):
    return TradeCandidate(StrategyName.TURTLE, symbol, side, 1, 100, "t")


def _router(manager, eligibility=None, on_ineligible=None):
    return CandidateRouter(
        order_manager=manager,
        entry_quantity_policy=_EntryQty(),
        exit_quantity_provider=_ExitQty(),
        execution_policy=ConfiguredExecutionPolicy(OrderType.MARKET, TimeInForce.DAY),
        strategy_state=StrategyStateBook(),
        eligibility=eligibility,
        on_ineligible=on_ineligible,
    )


@pytest.mark.asyncio
async def test_router_blocks_ineligible_entry():
    mgr = _Manager()
    reasons = []
    router = _router(mgr, eligibility=_elig(session_open=False),
                     on_ineligible=reasons.append)
    submitted, conflicted = await router.route((_cand(SignalSide.LONG),))
    assert submitted == 0
    assert not conflicted
    assert mgr.intents == []
    assert reasons == ["equity_session_closed"]


@pytest.mark.asyncio
async def test_router_allows_eligible_entry():
    mgr = _Manager()
    router = _router(mgr, eligibility=_elig())
    submitted, _ = await router.route((_cand(SignalSide.LONG),))
    assert submitted == 1
    assert len(mgr.intents) == 1


@pytest.mark.asyncio
async def test_router_allows_exit_even_when_ineligible():
    # Risk-reducing close must proceed through the router even outside session.
    mgr = _Manager()
    router = _router(mgr, eligibility=_elig(ordering=False, session_open=False))
    submitted, _ = await router.route((_cand(SignalSide.EXIT_LONG),))
    assert submitted == 1
    assert len(mgr.intents) == 1


@pytest.mark.asyncio
async def test_router_allows_crypto_entry_when_equity_closed():
    mgr = _Manager()
    router = _router(mgr, eligibility=_elig(session_open=False))
    submitted, _ = await router.route((_cand(SignalSide.LONG, symbol="BTC/USD"),))
    assert submitted == 1


@pytest.mark.asyncio
async def test_router_without_eligibility_is_backward_compatible():
    mgr = _Manager()
    router = _router(mgr, eligibility=None)
    submitted, _ = await router.route((_cand(SignalSide.LONG),))
    assert submitted == 1
