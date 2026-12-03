"""reconcile_execution must tolerate non-legacy order strategy_ids (and only notify the coordinator
on an ACCEPTED economic fill, M11.3).

Regression: a protective-exit fill reconciling through _reconciliation_loop crashed the whole engine
(and its independent protection) because `StrategyName(order.intent.strategy_id)` raises for
'protective_exit' — a routing id, NOT a StrategyName. The StrategyCoordinator already no-ops
strategies it does not manage; the conversion must not raise before reaching it. Post-M11.3 the
notification is gated on an accepted economic fill and flows through the acceptance contract.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cengine.execution_acceptance import ExecutionAcceptanceLedger
from order_manager import OrderStatus, Side
from strategies import StrategyName
from trade import MarketEngine


class _Mgr:
    def __init__(self, order):
        self._order = order

    async def reconcile(self, update):
        return self._order

    def snapshot(self, client_order_id):
        raise KeyError(client_order_id)  # no prior accepted cumulative -> fresh fill


class _Strategies:
    def __init__(self):
        self.calls = []

    def on_position(self, strategy, symbol, quantity):
        self.calls.append((strategy, symbol, quantity))


class _StrategyState:
    def reconcile_accepted(self, order, incremental_quantity):
        pass

    def record_rejection(self, order):
        pass

    def quantity(self, strategy_id, symbol):
        return 0


def _engine(strategy_id):
    e = MarketEngine.__new__(MarketEngine)
    intent = SimpleNamespace(strategy_id=strategy_id, symbol="SPY", side=Side.BUY)
    order = SimpleNamespace(intent=intent, cumulative_filled_quantity=1, venue_order_id="v1",
                            status=OrderStatus.FILLED)
    e.order_manager = _Mgr(order)
    e.portfolio = None
    e.strategy_state = _StrategyState()
    e.strategies = _Strategies()
    e.journal = SimpleNamespace(append=lambda *a, **k: None)
    e._acceptance_account_key = "account01"
    e._acceptance_ledger = ExecutionAcceptanceLedger()
    e._acceptance_store = None  # in-memory path (no durable store in this unit test)
    e._quarantined_symbols = set()
    return e


def _fill_update():
    return SimpleNamespace(event_ns=1, client_order_id="c1", venue_order_id="v1",
                           cumulative_filled_quantity=1, last_fill_quantity=1,
                           last_fill_price_ticks=100, venue_sequence=1, status=OrderStatus.FILLED)


@pytest.mark.asyncio
async def test_reconcile_protective_exit_does_not_crash_and_skips_coordinator():
    e = _engine("protective_exit")
    await e.reconcile_execution(_fill_update())  # MUST NOT raise
    assert e.strategies.calls == []  # unmanaged routing id -> coordinator not notified


@pytest.mark.asyncio
async def test_reconcile_legacy_strategy_notifies_coordinator():
    e = _engine("turtle")
    await e.reconcile_execution(_fill_update())
    assert e.strategies.calls == [(StrategyName.TURTLE, "SPY", 0)]


@pytest.mark.asyncio
async def test_reconcile_regime_intelligence_notifies_coordinator():
    e = _engine("regime_intelligence")
    await e.reconcile_execution(_fill_update())
    assert e.strategies.calls == [(StrategyName.REGIME_INTELLIGENCE, "SPY", 0)]
