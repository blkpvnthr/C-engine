"""B1 regression: a closed market session must NOT crash the engine.

Original defect: _process_bar called session_gate.require_open() at the top; a
closed-session bar raised, escaped _consume_market_events (no except) and run()'s
FIRST_COMPLETED re-raise, tearing down the whole engine — including the independent
protective exit — outside RTH. Market-data processing now runs unconditionally and
only elective order routing is session-gated, as a nonfatal decision; the consumer
isolates per-event failures.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from cengine.engine_state import EngineState, EngineStateMachine
from cengine.execution_eligibility import SessionAwareEligibility
from cengine.execution_policy import ConfiguredExecutionPolicy
from cengine.safety import (
    MarketClosedError,
    MarketSessionGate,
    SessionConfig,
)
from cengine.strategy_state import StrategyStateBook
from market_data.alpaca_stream import BarEvent
from order_manager import OrderType, TimeInForce
from strategies import SignalSide, StrategyName, TradeCandidate
from trade import CandidateRouter, EngineHealth, MarketEngine

_GATE = MarketSessionGate(SessionConfig("America/New_York", 570, 960, (0, 1, 2, 3, 4)))
# Tue 10:00 ET (open) and Sunday (closed).
_OPEN_NS = int(datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc).timestamp() * 1e9)
_CLOSED_NS = int(datetime(2026, 11, 22, 15, 0, tzinfo=timezone.utc).timestamp() * 1e9)


def test_session_gate_nonfatal_and_fatal_variants():
    assert _GATE.is_open(_OPEN_NS) is True
    assert _GATE.is_open(_CLOSED_NS) is False
    assert _GATE.session_reason(_OPEN_NS) == ""
    assert "weekday" in _GATE.session_reason(_CLOSED_NS)
    _GATE.require_open(_OPEN_NS)  # no raise
    with pytest.raises(MarketClosedError):
        _GATE.require_open(_CLOSED_NS)


class _FakeMarketGate:
    def require_fresh(self, symbol, now_ns):  # always fresh in the test
        pass


class _FakeStrategies:
    def __init__(self, candidates):
        self._c = candidates
        self.called = False

    def on_bar(self, bar):
        self.called = True
        return SimpleNamespace(symbol=bar.symbol, timestamp_ns=bar.timestamp_ns,
                               candidates=self._c)


class _FakeOrderManager:
    """Captures submitted intents so the test observes actual elective submission
    (the thing that matters) rather than coupling to where the gate lives."""

    def __init__(self):
        self.intents = []

    async def submit(self, intent):
        self.intents.append(intent)


class _Qty:
    def quantity_for(self, candidate):
        return 5

    def quantity_to_close(self, candidate):
        return 5


def _entry_candidate():
    return TradeCandidate(StrategyName.TURTLE, "SPY", SignalSide.LONG, 1, 100, "t")


def _engine(candidates):
    e = MarketEngine.__new__(MarketEngine)
    e.market_gate = _FakeMarketGate()
    e.state = EngineStateMachine()
    e.state.transition(EngineState.RECONCILING)
    e.state.transition(EngineState.READY)
    e.state.transition(EngineState.RUNNING)
    e.session_gate = _GATE
    e.strategies = _FakeStrategies(candidates)
    e.health = EngineHealth()
    e._bar_observer = None
    e._on_decision = None
    # Real CandidateRouter carrying the canonical execution-eligibility contract:
    # the session/ordering gate now lives here (one convergence point, §2), so the
    # B1 guarantees are asserted end-to-end on actual order submission.
    e.order_manager = _FakeOrderManager()
    e.execution_eligibility = SessionAwareEligibility(
        ordering_enabled_fn=lambda: e.state.ordering_enabled,
        equity_session_open_fn=e.session_gate.is_open,
    )
    e.router = CandidateRouter(
        order_manager=e.order_manager,
        entry_quantity_policy=_Qty(),
        exit_quantity_provider=_Qty(),
        execution_policy=ConfiguredExecutionPolicy(OrderType.MARKET, TimeInForce.DAY),
        strategy_state=StrategyStateBook(),
        eligibility=e.execution_eligibility,
        on_ineligible=e._note_ineligible_entry,
    )
    return e


def _bar(ns):
    return BarEvent(symbol="SPY", timestamp_ns=ns, open_ticks=100, high_ticks=101,
                    low_ticks=99, close_ticks=100, volume=10, trade_count=1,
                    vwap_ticks=100, sequence=1, received_ns=ns)


def test_closed_session_processes_bar_but_skips_routing_without_crashing():
    e = _engine((_entry_candidate(),))
    asyncio.run(e._process_bar(_bar(_CLOSED_NS)))  # MUST NOT raise
    assert e.strategies.called is True          # data / features / discovery still ran
    assert e.order_manager.intents == []        # elective entry NOT submitted (gated)
    assert e.health.session_blocked == 1


def test_open_session_routes_candidates():
    e = _engine((_entry_candidate(),))
    asyncio.run(e._process_bar(_bar(_OPEN_NS)))
    assert len(e.order_manager.intents) == 1    # eligible entry routed + submitted
    assert e.health.session_blocked == 0


def test_consumer_isolates_a_raising_event():
    e = _engine(("candidate",))
    e._stop = asyncio.Event()
    e.strategy_events = SimpleNamespace(queue=asyncio.Queue())

    async def _boom(event):
        raise RuntimeError("boom")

    e._process_bar = _boom

    async def driver():
        task = asyncio.create_task(e._consume_market_events())
        e.strategy_events.queue.put_nowait(_bar(_OPEN_NS))
        await e.strategy_events.queue.join()   # first event fully handled
        e._stop.set()
        e.strategy_events.queue.put_nowait(_bar(_OPEN_NS))  # unblock get() so loop exits
        await asyncio.wait_for(task, timeout=2)

    asyncio.run(driver())
    assert e.health.market_data_errors >= 1   # raised event isolated, not propagated
