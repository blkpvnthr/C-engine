"""Fail-closed session/feed transition state machine (Stage 6f, convergence §4/§7).

Orchestrates a controlled feed transition as an explicit, fail-closed lifecycle: suspend
affected execution eligibility FIRST, establish the replacement connection, authenticate,
restore subscriptions, commit a new connection generation (so obsolete-connection events
are rejected — no old+new contamination), verify fresh observations, reconcile historical
gaps + reconstruct indicator readiness, and resume execution ONLY after every gate passes.
Any step failure leaves execution SUSPENDED (fail-closed) — the transition never silently
resumes on stale/incomplete data.

It is decoupled from the concrete stream: all side effects are injected callables, so it is
deterministic and fully testable without a socket. Protective-order monitoring and
brokerage reconciliation are deliberately OUTSIDE this machine (the engine runs them
independently); a transition never cancels protective orders.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional


async def _maybe_await(value):
    """Await ``value`` if it is awaitable, else return it — lets the same coordinator drive
    both sync callables (tests) and async runtime primitives (the live stream)."""
    if inspect.isawaitable(value):
        return await value
    return value


class TransitionState(str, Enum):
    STEADY = "steady"              # on a feed; execution eligible (per other gates)
    SUSPENDED = "suspended"        # transition in progress / failed; execution ineligible
    CONNECTING = "connecting"
    AUTHENTICATING = "authenticating"
    SUBSCRIBING = "subscribing"
    VERIFYING = "verifying"        # awaiting fresh target-feed observations
    RECONCILING = "reconciling"    # historical gap + indicator-readiness reconstruction
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class TransitionResult:
    ok: bool
    state: TransitionState
    feed: Optional[str]
    generation: int
    reason: str = ""


# Injected primitives. connect_fn receives (feed, generation); the others receive (feed).
# Each returns True on success. verify_fresh_fn / reconcile_fn / indicator_ready_fn are the
# execution-readiness gates (fresh data, no unreconciled gap, indicators warmed).
ConnectFn = Callable[[str, int], bool]
FeedStepFn = Callable[[str], bool]


class FeedTransitionCoordinator:
    def __init__(
        self,
        *,
        connect_fn: ConnectFn,
        authenticate_fn: FeedStepFn,
        subscribe_fn: FeedStepFn,
        verify_fresh_fn: FeedStepFn,
        reconcile_fn: FeedStepFn,
        indicator_ready_fn: FeedStepFn,
        on_suspend: Callable[[str], None] = lambda reason: None,
        on_resume: Callable[[str], None] = lambda feed: None,
    ) -> None:
        self._connect = connect_fn
        self._authenticate = authenticate_fn
        self._subscribe = subscribe_fn
        self._verify_fresh = verify_fresh_fn
        self._reconcile = reconcile_fn
        self._indicator_ready = indicator_ready_fn
        self._on_suspend = on_suspend
        self._on_resume = on_resume
        self._state = TransitionState.SUSPENDED  # fail-closed until a transition succeeds
        self._generation = 0
        self._current_feed: Optional[str] = None

    @property
    def state(self) -> TransitionState:
        return self._state

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def current_feed(self) -> Optional[str]:
        return self._current_feed

    @property
    def execution_ready(self) -> bool:
        return self._state is TransitionState.STEADY

    def accept_event(self, generation: int) -> bool:
        """True iff an event's connection generation is the current one.

        Events from an obsolete connection (lower generation) are rejected so a
        torn-down feed can never keep contaminating indicator state after a switch.
        """
        return generation == self._generation and self._current_feed is not None

    def _fail(self, state: TransitionState, reason: str) -> TransitionResult:
        # Fail-closed: remain suspended/failed; never resume execution.
        self._state = state
        return TransitionResult(False, state, self._current_feed, self._generation, reason)

    def transition_to(self, target_feed: str) -> TransitionResult:
        """Run the fail-closed transition lifecycle to ``target_feed``."""
        # 1. Suspend affected execution eligibility BEFORE touching the connection.
        self._state = TransitionState.SUSPENDED
        self._on_suspend(f"transition_to:{target_feed}")

        # 2. Establish the replacement connection under a NEW generation (not yet committed).
        self._state = TransitionState.CONNECTING
        pending_generation = self._generation + 1
        if not self._connect(target_feed, pending_generation):
            return self._fail(TransitionState.FAILED, "connect_failed")

        # 3. Authenticate.
        self._state = TransitionState.AUTHENTICATING
        if not self._authenticate(target_feed):
            return self._fail(TransitionState.FAILED, "authenticate_failed")

        # 4. Restore required subscriptions.
        self._state = TransitionState.SUBSCRIBING
        if not self._subscribe(target_feed):
            return self._fail(TransitionState.FAILED, "subscribe_failed")

        # 5/6. COMMIT the new generation: from here, obsolete-connection events are rejected
        # (accept_event) so old-feed events cannot contaminate the new feed's indicator state.
        self._generation = pending_generation
        self._current_feed = target_feed

        # 7. Verify fresh target-feed observations before trusting the feed.
        self._state = TransitionState.VERIFYING
        if not self._verify_fresh(target_feed):
            return self._fail(TransitionState.SUSPENDED, "no_fresh_observations")

        # 8/9. Reconcile historical gaps and reconstruct indicator readiness.
        self._state = TransitionState.RECONCILING
        if not self._reconcile(target_feed):
            return self._fail(TransitionState.SUSPENDED, "historical_reconcile_incomplete")
        if not self._indicator_ready(target_feed):
            return self._fail(TransitionState.SUSPENDED, "indicators_not_ready")

        # 10. All gates passed -> resume eligible execution.
        self._state = TransitionState.STEADY
        self._on_resume(target_feed)
        return TransitionResult(True, self._state, target_feed, self._generation, "steady")

    async def atransition_to(self, target_feed: str) -> TransitionResult:
        """Async driver of the SAME fail-closed lifecycle (for the live async runtime).

        Identical semantics to :meth:`transition_to`; each injected primitive may be sync or
        async (awaited via ``_maybe_await``), so the live stream's async ``switch_feed`` /
        freshness waits plug straight in. Not a second framework — one coordinator, one state
        machine, two drivers.
        """
        self._state = TransitionState.SUSPENDED
        await _maybe_await(self._on_suspend(f"transition_to:{target_feed}"))

        self._state = TransitionState.CONNECTING
        pending_generation = self._generation + 1
        if not await _maybe_await(self._connect(target_feed, pending_generation)):
            return self._fail(TransitionState.FAILED, "connect_failed")

        self._state = TransitionState.AUTHENTICATING
        if not await _maybe_await(self._authenticate(target_feed)):
            return self._fail(TransitionState.FAILED, "authenticate_failed")

        self._state = TransitionState.SUBSCRIBING
        if not await _maybe_await(self._subscribe(target_feed)):
            return self._fail(TransitionState.FAILED, "subscribe_failed")

        self._generation = pending_generation
        self._current_feed = target_feed

        self._state = TransitionState.VERIFYING
        if not await _maybe_await(self._verify_fresh(target_feed)):
            return self._fail(TransitionState.SUSPENDED, "no_fresh_observations")

        self._state = TransitionState.RECONCILING
        if not await _maybe_await(self._reconcile(target_feed)):
            return self._fail(TransitionState.SUSPENDED, "historical_reconcile_incomplete")
        if not await _maybe_await(self._indicator_ready(target_feed)):
            return self._fail(TransitionState.SUSPENDED, "indicators_not_ready")

        self._state = TransitionState.STEADY
        await _maybe_await(self._on_resume(target_feed))
        return TransitionResult(True, self._state, target_feed, self._generation, "steady")

    def suspend(self, reason: str) -> None:
        """Externally suspend (e.g. feed-health failure); fail-closed until a new transition."""
        if self._state is not TransitionState.SUSPENDED:
            self._state = TransitionState.SUSPENDED
            self._on_suspend(reason)
