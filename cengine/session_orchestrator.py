"""Session-aware feed orchestration runtime component (G11 live integration).

Composes the existing SessionFeedController (session->feed policy + hysteresis) and
FeedTransitionCoordinator (fail-closed transition lifecycle) into a clock-driven async
runtime task. It classifies the market session, selects the target feed, and drives a
controlled feed transition on the live stream — evaluating transitions on a timer so a
boundary is acted on even when NO market-data event arrives (directive §5). Execution
eligibility is suspended during a transition and resumed only when the coordinator reaches
STEADY (all readiness gates passed). It reuses the existing components — no second
transition framework — and never cancels protective orders or reconciliation (those run
independently in the engine).
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable, Optional

from cengine.feed_transition import FeedTransitionCoordinator, TransitionState
from cengine.session_feed import FeedSession, SessionFeedController

LOGGER = logging.getLogger("cengine.session_orchestrator")


class SessionFeedOrchestrator:
    def __init__(
        self,
        *,
        controller: SessionFeedController,
        feed_session_fn: Callable[[int], FeedSession],
        url_for_feed: Callable[[str], str],
        switch_feed: Callable[[str], Awaitable[str]],
        current_feed_fn: Callable[[], Optional[str]],
        await_fresh: Callable[[str], Awaitable[bool]],
        indicators_ready_fn: Callable[[str], bool] = lambda feed: True,
        reconcile_fn: Optional[Callable[[str], Awaitable[bool]]] = None,
        on_suspend: Callable[[str], None] = lambda reason: None,
        on_resume: Callable[[str], None] = lambda feed: None,
        now_fn: Callable[[], int] = time.time_ns,
        interval_s: float = 30.0,
    ) -> None:
        self._controller = controller
        self._feed_session_fn = feed_session_fn
        self._url_for_feed = url_for_feed
        self._switch_feed = switch_feed
        self._current_feed_fn = current_feed_fn
        self._await_fresh = await_fresh
        self._reconcile_fn = reconcile_fn
        self._now_fn = now_fn
        self._interval_s = interval_s
        self._on_resume_cb = on_resume
        # Build the fail-closed coordinator wired to the live async stream. Connect = request
        # the feed switch (run_forever then reconnects, re-authenticates and restores
        # subscriptions); verify_fresh confirms the new connection is actually delivering data.
        self._coordinator = FeedTransitionCoordinator(
            connect_fn=self._connect,
            authenticate_fn=lambda feed: True,   # handled by the stream's reconnect path
            subscribe_fn=lambda feed: True,       # subscriptions restored on reconnect
            verify_fresh_fn=self._verify_fresh,
            reconcile_fn=self._reconcile,
            indicator_ready_fn=indicators_ready_fn,
            on_suspend=on_suspend,
            on_resume=on_resume,
        )

    @property
    def execution_ready(self) -> bool:
        return self._coordinator.execution_ready

    @property
    def state(self) -> TransitionState:
        return self._coordinator.state

    @property
    def current_feed(self) -> Optional[str]:
        return self._coordinator.current_feed

    @property
    def connection_generation(self) -> int:
        return self._coordinator.generation

    def accept_event(self, generation: int) -> bool:
        return self._coordinator.accept_event(generation)

    async def _connect(self, feed: str, generation: int) -> bool:
        await self._switch_feed(self._url_for_feed(feed))
        return True

    async def _verify_fresh(self, feed: str) -> bool:
        return await self._await_fresh(feed)

    async def _reconcile(self, feed: str) -> bool:
        if self._reconcile_fn is None:
            return True
        return await self._reconcile_fn(feed)

    async def tick(self) -> TransitionState:
        """One orchestration step: classify session, select feed, transition if needed."""
        now = self._now_fn()
        session = self._feed_session_fn(now)
        decision = self._controller.observe(session)
        target = decision.feed
        if target is None:
            # No valid feed for this session (e.g. closed, or BOATS unavailable overnight) —
            # suspend new-exposure eligibility (fail-closed); never fall to an invalid feed.
            self._coordinator.suspend(f"no_valid_feed:{session.value}")
            return self._coordinator.state
        if target == self._current_feed_fn() and self._coordinator.execution_ready:
            return self._coordinator.state  # steady on the right feed
        await self._coordinator.atransition_to(target)
        return self._coordinator.state

    async def run(self, stop: asyncio.Event) -> None:
        """Clock-driven loop: an initial classification, then a transition check every
        ``interval_s`` regardless of market-data arrival. Never raises into the engine."""
        try:
            await self.tick()
        except Exception as exc:  # noqa: BLE001 - orchestration must never crash the engine
            LOGGER.warning("initial feed orchestration tick failed: %s", exc)
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=self._interval_s)
            except asyncio.TimeoutError:
                pass
            if stop.is_set():
                break
            try:
                await self.tick()
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("feed orchestration tick failed: %s", exc)
