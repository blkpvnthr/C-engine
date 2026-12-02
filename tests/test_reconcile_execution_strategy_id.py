"""reconcile_execution must tolerate non-legacy order strategy_ids.

Regression: a protective-exit fill reconciling through _reconciliation_loop crashed
the whole engine (and its independent protection) because
`StrategyName(order.intent.strategy_id)` raises for 'protective_exit' — which is a
routing id, NOT a StrategyName. The StrategyCoordinator already no-ops strategies it
does not manage; the conversion must not raise before reaching it.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from strategies import StrategyName
from trade import MarketEngine


class _Mgr:
    def __init__(self, order):
        self._order = order

    async def reconcile(self, update):
        return self._order


class _Strategies:
    def __init__(self):
        self.calls = []

    def on_position(self, strategy, symbol, quantity):
        self.calls.append((strategy, symbol, quantity))


class _StrategyState:
    def reconcile(self, order, update):
        pass

    def quantity(self, strategy_id, symbol):
        return 0


def _engine(strategy_id):
    e = MarketEngine.__new__(MarketEngine)
    intent = SimpleNamespace(strategy_id=strategy_id, symbol="SPY")
    order = SimpleNamespace(intent=intent)
    e.order_manager = _Mgr(order)
    e.portfolio = None
    e.strategy_state = _StrategyState()
    e.strategies = _Strategies()
    e.journal = SimpleNamespace(append=lambda *a, **k: None)
    return e


@pytest.mark.asyncio
async def test_reconcile_protective_exit_does_not_crash_and_skips_coordinator():
    e = _engine("protective_exit")
    await e.reconcile_execution(SimpleNamespace(event_ns=1))  # MUST NOT raise
    assert e.strategies.calls == []  # unmanaged routing id -> coordinator not notified


@pytest.mark.asyncio
async def test_reconcile_legacy_strategy_notifies_coordinator():
    e = _engine("turtle")
    await e.reconcile_execution(SimpleNamespace(event_ns=1))
    assert e.strategies.calls == [(StrategyName.TURTLE, "SPY", 0)]


@pytest.mark.asyncio
async def test_reconcile_regime_intelligence_notifies_coordinator():
    e = _engine("regime_intelligence")
    await e.reconcile_execution(SimpleNamespace(event_ns=1))
    assert e.strategies.calls == [(StrategyName.REGIME_INTELLIGENCE, "SPY", 0)]
