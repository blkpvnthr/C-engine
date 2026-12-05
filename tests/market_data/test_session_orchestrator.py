"""G11 — session-aware feed orchestration runtime component (§5/§6/§9).

Async integration over the REAL SessionFeedController + FeedTransitionCoordinator composed by
SessionFeedOrchestrator, driven with mocked async stream primitives (no network). Covers the
directive's runtime scenarios at the orchestration-runtime level.
"""

from __future__ import annotations

import asyncio

from cengine.feed_transition import TransitionState
from cengine.session_feed import FeedSession, SessionFeedController
from cengine.session_orchestrator import SessionFeedOrchestrator


class _FakeStream:
    def __init__(self, feed="iex"):
        self.feed = feed
        self.switch_calls = []
        self.generation = 0

    async def switch_feed(self, url):
        self.switch_calls.append(url)
        # emulate run_forever reconnecting to the new feed
        self.feed = url.rsplit("/", 1)[-1]
        self.generation += 1
        return self.feed


def _orch(stream, *, session, fresh=True, indicators=True, entitled=None, available=None,
          confirmations=1):
    controller = SessionFeedController(
        switch_confirmations=confirmations,
        entitled=entitled or (lambda f: True),
        available=available or (lambda f: True),
    )
    return SessionFeedOrchestrator(
        controller=controller,
        feed_session_fn=lambda ns: session[0],         # mutable holder for the current session
        url_for_feed=lambda feed: f"wss://stream.data.alpaca.markets/{feed}",
        switch_feed=stream.switch_feed,
        current_feed_fn=lambda: stream.feed,
        await_fresh=lambda feed: _async(fresh[0] if isinstance(fresh, list) else fresh),
        indicators_ready_fn=lambda feed: indicators,
        now_fn=lambda: 1,
        interval_s=0.001,
    )


async def _async(v):
    return v


async def test_initial_classification_and_selection():
    stream = _FakeStream(feed="none")
    session = [FeedSession.REGULAR]
    orch = _orch(stream, session=session)
    await orch.tick()
    assert orch.current_feed == "sip"
    assert orch.execution_ready is True
    assert stream.switch_calls and stream.switch_calls[-1].endswith("/sip")


async def test_session_boundary_triggers_transition_without_events():
    stream = _FakeStream(feed="none")
    session = [FeedSession.REGULAR]
    orch = _orch(stream, session=session)
    await orch.tick()                      # -> sip
    assert orch.current_feed == "sip"
    session[0] = FeedSession.OVERNIGHT     # clock crosses into overnight (no market event)
    await orch.tick()
    assert orch.current_feed == "boats"    # transitioned purely on the timer tick
    assert orch.execution_ready is True


async def test_stale_connection_events_rejected_after_switch():
    stream = _FakeStream(feed="none")
    session = [FeedSession.REGULAR]
    orch = _orch(stream, session=session)
    await orch.tick()                      # generation 1 (sip)
    assert orch.accept_event(orch.connection_generation) is True
    session[0] = FeedSession.OVERNIGHT
    await orch.tick()                      # generation 2 (boats)
    assert orch.accept_event(orch.connection_generation) is True
    assert orch.accept_event(1) is False   # obsolete sip-connection events rejected


async def test_incomplete_transition_suspends_execution():
    stream = _FakeStream(feed="none")
    session = [FeedSession.REGULAR]
    orch = _orch(stream, session=session, fresh=False)  # no fresh observations
    await orch.tick()
    assert orch.state == TransitionState.SUSPENDED
    assert orch.execution_ready is False


async def test_fresh_and_indicators_restore_eligibility():
    stream = _FakeStream(feed="none")
    session = [FeedSession.REGULAR]
    fresh = [False]
    orch = _orch(stream, session=session, fresh=fresh)
    await orch.tick()
    assert orch.execution_ready is False   # first attempt: no fresh data
    fresh[0] = True
    await orch.tick()                      # retry: fresh now available
    assert orch.execution_ready is True


async def test_boats_entitlement_failure_no_iex_fallback():
    stream = _FakeStream(feed="none")
    session = [FeedSession.OVERNIGHT]
    # boats unavailable overnight -> derived overnight data feed (NEVER iex)
    orch = _orch(stream, session=session, available=lambda f: f != "boats")
    await orch.tick()
    assert orch.current_feed == "overnight"
    assert orch.current_feed != "iex"


async def test_overnight_fully_unavailable_suspends():
    stream = _FakeStream(feed="none")
    session = [FeedSession.OVERNIGHT]
    orch = _orch(stream, session=session,
                 available=lambda f: f not in ("boats", "overnight"))
    await orch.tick()
    assert orch.state == TransitionState.SUSPENDED
    assert orch.current_feed is None or not orch.execution_ready


async def test_indicators_not_ready_keeps_suspended():
    stream = _FakeStream(feed="none")
    session = [FeedSession.REGULAR]
    orch = _orch(stream, session=session, indicators=False)
    await orch.tick()
    assert orch.state == TransitionState.SUSPENDED
    assert orch.execution_ready is False


async def test_graceful_shutdown_during_run():
    stream = _FakeStream(feed="none")
    session = [FeedSession.REGULAR]
    orch = _orch(stream, session=session)
    stop = asyncio.Event()
    task = asyncio.create_task(orch.run(stop))
    await asyncio.sleep(0.01)
    stop.set()
    await asyncio.wait_for(task, timeout=1.0)   # exits cleanly
    assert orch.current_feed == "sip"


async def test_steady_tick_is_noop():
    stream = _FakeStream(feed="none")
    session = [FeedSession.REGULAR]
    orch = _orch(stream, session=session)
    await orch.tick()
    n = len(stream.switch_calls)
    await orch.tick()                      # same session, already steady
    assert len(stream.switch_calls) == n   # no extra switch


async def test_async_coordinator_fail_closed():
    # direct check that atransition_to is fail-closed on a failing async step
    from cengine.feed_transition import FeedTransitionCoordinator

    async def ok(*a):
        return True

    async def bad(*a):
        return False

    c = FeedTransitionCoordinator(
        connect_fn=ok, authenticate_fn=ok, subscribe_fn=ok,
        verify_fresh_fn=bad, reconcile_fn=ok, indicator_ready_fn=ok)
    res = await c.atransition_to("boats")
    assert res.ok is False
    assert c.state == TransitionState.SUSPENDED
    assert c.execution_ready is False
