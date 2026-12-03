"""Per-feed health tracking (M9 §4).

Pure, time-injected health state for a single market-data feed. Distinguishes
genuine feed failures from market closures and naturally inactive instruments:
staleness only counts as a failure during an expected-active session (the caller
passes ``market_active``). No wall-clock is read here -- ``now_ns`` is injected so
the state machine is fully deterministic and testable offline.
"""

from __future__ import annotations

from dataclasses import dataclass, field

NS_PER_S = 1_000_000_000


@dataclass
class FeedHealth:
    """Mutable health counters for one feed (sip or iex)."""

    feed: str
    last_event_ns: int = 0
    last_ok_ns: int = 0  # last time the feed looked healthy
    first_seen_ns: int = 0
    consecutive_failures: int = 0
    total_events: int = 0
    total_failures: int = 0
    reconnects: int = 0
    entitlement_error: bool = False
    auth_error: bool = False
    connection_limited: bool = False
    last_latency_s: float = 0.0
    missing_intervals: int = 0
    detail: dict = field(default_factory=dict)

    # ------------------------------------------------------------------ observe
    def on_event(self, now_ns: int, *, latency_s: float = 0.0) -> None:
        """Record a healthy data event: resets failure streak and staleness."""
        if self.first_seen_ns == 0:
            self.first_seen_ns = now_ns
        self.last_event_ns = now_ns
        self.last_ok_ns = now_ns
        self.total_events += 1
        self.consecutive_failures = 0
        self.last_latency_s = latency_s
        # A fresh event clears transient error flags (entitlement/auth persist
        # until explicitly cleared because they are structural, not transient).

    def on_failure(self, now_ns: int, *, kind: str = "disconnect") -> None:
        """Record a failure. ``kind`` in {disconnect, stale, entitlement, auth, limit}."""
        self.consecutive_failures += 1
        self.total_failures += 1
        if kind == "entitlement":
            self.entitlement_error = True
        elif kind == "auth":
            self.auth_error = True
        elif kind == "limit":
            self.connection_limited = True
        elif kind == "stale":
            self.missing_intervals += 1
        elif kind == "disconnect":
            self.reconnects += 1

    def clear_structural_errors(self) -> None:
        self.entitlement_error = False
        self.auth_error = False
        self.connection_limited = False

    # --------------------------------------------------------------------- query
    def data_age_s(self, now_ns: int) -> float | None:
        if self.last_event_ns == 0:
            return None
        return max(0.0, (now_ns - self.last_event_ns) / NS_PER_S)

    def healthy_for_s(self, now_ns: int) -> float:
        """Seconds since the feed last transitioned from unhealthy to healthy."""
        if self.last_ok_ns == 0:
            return 0.0
        return max(0.0, (now_ns - self.last_ok_ns) / NS_PER_S)

    def is_hard_failed(self) -> bool:
        """Structural, non-transient failures that should not be retried on this feed."""
        return self.entitlement_error or self.auth_error
