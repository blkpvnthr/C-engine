"""Centralized market-data feed manager: SIP-primary with automatic IEX
fallback and automatic SIP recovery (M9 §4).

This is a *pure decision layer*. It does not own the websocket (that remains
``market_data.alpaca_stream.AlpacaMarketDataStream``, constructed by the engine).
The engine feeds it observations (data events, failures, latency) and calls
:meth:`evaluate` to get a :class:`FeedDecision`; when the decision says to switch,
the engine reconstructs the stream against the new feed's URL. Keeping the
policy pure makes failover / recovery / anti-churn fully testable offline,
without a live connection or an open market session.

Invariants honoured (M9 §12):
  * A feed transition is never interpreted as a market regime transition.
  * Switching never implies liquidation or position-state changes -- the manager
    emits only data-feed decisions; execution/risk live elsewhere.
  * Recovery uses hysteresis + cooldown to prevent SIP/IEX flapping.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum

from ..config import FeedPolicyConfig
from .health import NS_PER_S, FeedHealth

LOGGER = logging.getLogger(__name__)

# Feed labels known to market_data.feed.FEED_PATHS.
_VALID_FEEDS = {"sip", "iex", "delayed_sip", "boats", "overnight", "test"}


class FeedState(str, Enum):
    PRIMARY = "primary"  # running on SIP
    FALLBACK = "fallback"  # running on IEX after a SIP failure
    RECOVERING = "recovering"  # on IEX, SIP showing signs of recovery


@dataclass(frozen=True)
class FeedTransition:
    """An audit record of a feed switch (persisted to the sentiment lakehouse)."""

    from_feed: str
    to_feed: str
    reason: str
    at_ns: int
    transition_id: str
    coverage_note: str = ""

    def as_row(self) -> dict:
        return {
            "event_timestamp_ns": self.at_ns,
            "from_feed": self.from_feed,
            "to_feed": self.to_feed,
            "reason": self.reason,
            "feed_transition_id": self.transition_id,
            "coverage_note": self.coverage_note,
            "source_feed": self.to_feed,
        }


@dataclass(frozen=True)
class FeedDecision:
    """Result of :meth:`FeedManager.evaluate`."""

    active_feed: str
    should_switch: bool
    transition: FeedTransition | None = None
    degraded: bool = False
    reason: str = ""


@dataclass
class FeedStatus:
    """Snapshot for the dashboard / telemetry."""

    requested_feed: str
    active_feed: str
    state: str
    sip_health: dict
    iex_health: dict
    failover_count: int
    last_transition: dict | None
    degraded: bool


class FeedManager:
    """SIP-primary / IEX-fallback decision state machine."""

    def __init__(self, config: FeedPolicyConfig | None = None, *, clock=None) -> None:
        self.config = config or FeedPolicyConfig()
        self._primary = self.config.primary if self.config.primary in _VALID_FEEDS else "sip"
        self._fallback = self.config.fallback if self.config.fallback in _VALID_FEEDS else "iex"
        self._active = self._primary
        self._state = FeedState.PRIMARY
        self._health: dict[str, FeedHealth] = {
            self._primary: FeedHealth(self._primary),
            self._fallback: FeedHealth(self._fallback),
        }
        self._transitions: list[FeedTransition] = []
        self._last_transition_ns = 0
        self._transition_seq = 0
        self._clock = clock  # optional callable -> ns (only for convenience APIs)

    # ------------------------------------------------------------------ accessors
    @property
    def active_feed(self) -> str:
        return self._active

    @property
    def requested_feed(self) -> str:
        return self._primary

    @property
    def fallback_feed(self) -> str:
        return self._fallback

    @property
    def state(self) -> FeedState:
        return self._state

    @property
    def transitions(self) -> tuple[FeedTransition, ...]:
        return tuple(self._transitions)

    def health(self, feed: str) -> FeedHealth:
        return self._health.setdefault(feed, FeedHealth(feed))

    # ------------------------------------------------------------------- observe
    def observe_event(self, feed: str, now_ns: int, *, latency_s: float = 0.0) -> None:
        self.health(feed).on_event(now_ns, latency_s=latency_s)

    def observe_failure(self, feed: str, now_ns: int, *, kind: str = "disconnect") -> None:
        self.health(feed).on_failure(now_ns, kind=kind)
        if kind in {"entitlement", "auth"}:
            LOGGER.warning("feed %s structural failure: %s", feed, kind)

    def observe_reconnect(self, feed: str, now_ns: int) -> None:
        self.health(feed).on_failure(now_ns, kind="disconnect")

    # -------------------------------------------------------------------- decide
    def _next_transition_id(self) -> str:
        self._transition_seq += 1
        return f"ft-{self._transition_seq:06d}"

    def _switch(self, to_feed: str, reason: str, now_ns: int, note: str = "") -> FeedTransition:
        frm = self._active
        tr = FeedTransition(
            from_feed=frm,
            to_feed=to_feed,
            reason=reason,
            at_ns=now_ns,
            transition_id=self._next_transition_id(),
            coverage_note=note,
        )
        self._active = to_feed
        self._last_transition_ns = now_ns
        self._transitions.append(tr)
        self._state = FeedState.PRIMARY if to_feed == self._primary else FeedState.FALLBACK
        LOGGER.info("feed transition %s -> %s (%s)", frm, to_feed, reason)
        return tr

    def evaluate(self, now_ns: int, *, market_active: bool = True) -> FeedDecision:
        """Decide the active feed given current health. ``market_active`` gates
        staleness-as-failure so market closures are not mistaken for outages."""
        cfg = self.config
        primary_h = self.health(self._primary)

        # ---- Currently on PRIMARY (SIP): consider fallback to IEX. ----
        if self._active == self._primary:
            fail_reason = self._primary_failure_reason(primary_h, now_ns, market_active)
            if fail_reason and cfg.auto_fallback:
                tr = self._switch(self._fallback, fail_reason, now_ns,
                                  note="reduced breadth/volume fidelity on IEX")
                return FeedDecision(self._active, True, tr, degraded=True, reason=fail_reason)
            return FeedDecision(self._active, False, degraded=False)

        # ---- Currently on FALLBACK (IEX): consider recovery to SIP. ----
        if not cfg.auto_failback:
            return FeedDecision(self._active, False, degraded=True, reason="auto_failback disabled")

        elapsed_ns = now_ns - self._last_transition_ns
        cooldown_ok = elapsed_ns >= cfg.failback_cooldown_seconds * NS_PER_S
        sip_recovered = self._primary_recovered(primary_h, now_ns)
        if cooldown_ok and sip_recovered:
            tr = self._switch(self._primary, "sip_recovered", now_ns,
                              note="SIP stable; restoring full coverage")
            return FeedDecision(self._active, True, tr, degraded=False, reason="sip_recovered")

        # Still on fallback; reflect whether SIP is making progress.
        if sip_recovered and not cooldown_ok:
            self._state = FeedState.RECOVERING
        return FeedDecision(self._active, False, degraded=True,
                            reason="awaiting SIP recovery/cooldown")

    def _primary_failure_reason(
        self, h: FeedHealth, now_ns: int, market_active: bool
    ) -> str | None:
        if h.is_hard_failed():
            return "entitlement" if h.entitlement_error else "auth"
        if h.connection_limited:
            return "connection_limit"
        if h.consecutive_failures >= self.config.failure_threshold:
            return "repeated_failures"
        if market_active:
            age = h.data_age_s(now_ns)
            if age is not None and age >= self.config.stale_seconds:
                return "stale_data"
        return None

    def _primary_recovered(self, h: FeedHealth, now_ns: int) -> bool:
        """SIP is recovered when it is not hard-failed and has shown fresh data
        for at least ``recovery_seconds`` (evidence of stability)."""
        if h.is_hard_failed() or h.connection_limited:
            return False
        age = h.data_age_s(now_ns)
        if age is None:
            return False
        # Fresh recent data AND a sustained healthy window.
        fresh = age <= self.config.stale_seconds
        settled = h.healthy_for_s(now_ns) <= self.config.stale_seconds
        sustained = (
            (now_ns - h.first_seen_ns) / NS_PER_S >= self.config.recovery_seconds
            if h.first_seen_ns
            else False
        )
        return fresh and settled and sustained

    # Allow the engine to mark SIP's recovery probe as having produced data.
    def probe_primary_event(self, now_ns: int, *, latency_s: float = 0.0) -> None:
        self.health(self._primary).on_event(now_ns, latency_s=latency_s)

    def clear_primary_errors(self) -> None:
        self.health(self._primary).clear_structural_errors()

    # ------------------------------------------------------- iex subscription plan
    def plan_fallback_subscriptions(
        self,
        *,
        held: list[str],
        pending: list[str],
        references: list[str],
        baseline: list[str],
        opportunities: list[str],
        max_symbols: int | None = None,
    ) -> list[str]:
        """Prioritised IEX subscription list under the verified cap (M9 §7).

        Priority: held positions > pending orders > SPY/QQQ refs > other critical
        references > protected baseline > top opportunities. The full baseline is
        never *deleted* from persistence -- this only selects what to actively
        subscribe under the streaming cap.
        """
        cap = max_symbols if max_symbols is not None else self.config.iex_max_symbols
        ordered: list[str] = []
        seen: set[str] = set()

        def add(syms: list[str]) -> None:
            for s in syms:
                su = s.strip().upper()
                if su and su not in seen:
                    seen.add(su)
                    ordered.append(su)

        add(held)
        add(pending)
        add(["SPY", "QQQ"])  # mandatory market references first
        add(references)
        add(baseline)
        add(opportunities)
        return ordered[:cap]

    # ------------------------------------------------------------------ telemetry
    def status(self) -> FeedStatus:
        last = self._transitions[-1].as_row() if self._transitions else None
        failovers = sum(1 for t in self._transitions if t.to_feed == self._fallback)
        return FeedStatus(
            requested_feed=self._primary,
            active_feed=self._active,
            state=self._state.value,
            sip_health=self._health_summary(self._primary),
            iex_health=self._health_summary(self._fallback),
            failover_count=failovers,
            last_transition=last,
            degraded=self._active != self._primary,
        )

    def _health_summary(self, feed: str) -> dict:
        h = self.health(feed)
        return {
            "feed": feed,
            "total_events": h.total_events,
            "total_failures": h.total_failures,
            "consecutive_failures": h.consecutive_failures,
            "reconnects": h.reconnects,
            "entitlement_error": h.entitlement_error,
            "auth_error": h.auth_error,
            "last_latency_s": h.last_latency_s,
        }
