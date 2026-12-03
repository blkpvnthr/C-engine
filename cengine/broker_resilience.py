"""Broker-connectivity resilience for runtime reconciliation (M10-O.2 §7/§8/§9).

The runtime reconciliation loop previously treated ANY exception as fatal: a single transient DNS
blip (the observed account01 shutdown, ``urlopen Errno 8 nodename nor servname``) fail-closed the
whole engine. This module makes that path RESILIENT without creating a competing reconciliation
framework: it classifies a failure as TRANSIENT vs AUTHORITATIVE, applies a bounded exponential
backoff-with-jitter retry budget to transient failures, and drives an explicit fail-closed recovery
state machine:

    HEALTHY -> DEGRADED -> RECOVERING -> RECONCILING -> HEALTHY
    (DEGRADED|RECOVERING|RECONCILING) -> FAILED_SAFE   on authoritative error or exhausted budget

Safety invariants (directive §8/§9):
  * New-order submission is SUSPENDED in every non-HEALTHY state; existing broker-side protective
    orders are NEVER cancelled as a recovery action; no speculative replacement orders are issued.
  * Execution eligibility is restored ONLY after a successful AUTHENTICATED reconciliation returns
    the machine to HEALTHY — a bare network reconnect is not sufficient.
  * Authoritative errors (auth failure, account-identity mismatch, broker-state disagreement) are
    NEVER retried; they go straight to FAILED_SAFE.
  * The native C++ RiskEngine remains the mandatory execution authority regardless of this state.

Pure and deterministic over injected clock + jitter sources, so the fault-injection tests run with
no real time and no network.
"""

from __future__ import annotations

import random
import socket
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional


class FailureClass(str, Enum):
    TRANSIENT = "transient"          # retryable connectivity error (DNS/timeout/reset/429/5xx)
    AUTHORITATIVE = "authoritative"  # never retried (auth/identity/state disagreement/unknown)


class RecoveryState(str, Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    RECOVERING = "recovering"
    RECONCILING = "reconciling"
    FAILED_SAFE = "failed_safe"


# HTTP status classification: 429 + 5xx (+408/425) transient; 4xx auth/validation authoritative.
_TRANSIENT_HTTP = frozenset({408, 425, 429, 500, 502, 503, 504})
_AUTHORITATIVE_HTTP = frozenset({400, 401, 403, 404, 409, 422})

# Substrings identifying a transient connectivity failure wrapped in a generic error (e.g. urllib
# wraps DNS failure as "<urlopen error [Errno 8] nodename nor servname provided, or not known>").
_TRANSIENT_MARKERS = (
    "nodename nor servname", "name or service not known", "temporary failure in name resolution",
    "timed out", "timeout", "connection reset", "connection aborted", "connection refused",
    "network is unreachable", "temporarily unavailable", "try again",
)
_AUTHORITATIVE_MARKERS = (
    "identity mismatch", "account mismatch", "unauthorized", "forbidden", "invalid api",
    "reconciliation disagreement", "position disagreement", "state disagreement",
)


def _http_status(exc: BaseException) -> Optional[int]:
    for attr in ("code", "status", "status_code"):
        v = getattr(exc, attr, None)
        if isinstance(v, int):
            return v
    return None


def retry_after_seconds(exc: BaseException) -> Optional[float]:
    """Honor a provider ``Retry-After`` header (429/503) if present; returns seconds or None."""
    headers = getattr(exc, "headers", None)
    if headers is not None:
        try:
            val = headers.get("Retry-After")
        except Exception:  # noqa: BLE001
            val = None
        if val is not None:
            try:
                return max(0.0, float(val))
            except (TypeError, ValueError):
                return None
    val = getattr(exc, "retry_after", None)
    if isinstance(val, (int, float)):
        return float(val)
    return None


def classify_failure(exc: BaseException) -> FailureClass:
    """Classify a reconciliation exception. Transient errors are retryable; everything else is
    AUTHORITATIVE (fail-closed) — an unknown error is NEVER retried indefinitely."""
    if isinstance(exc, socket.gaierror):          # DNS resolution failure
        return FailureClass.TRANSIENT
    if isinstance(exc, (TimeoutError, ConnectionError, ConnectionResetError)):
        return FailureClass.TRANSIENT
    if isinstance(exc, OSError) and getattr(exc, "errno", None) in (8, 11, 51, 54, 60, 61, 64, 65):
        # 8=EAI_NONAME-ish (gai), 11=EAGAIN, 51=ENETUNREACH, 54=ECONNRESET, 60=ETIMEDOUT,
        # 61=ECONNREFUSED, 64=EHOSTDOWN, 65=EHOSTUNREACH
        return FailureClass.TRANSIENT
    status = _http_status(exc)
    if status is not None:
        if status in _AUTHORITATIVE_HTTP:
            return FailureClass.AUTHORITATIVE
        if status in _TRANSIENT_HTTP:
            return FailureClass.TRANSIENT
    msg = str(exc).lower()
    if any(m in msg for m in _AUTHORITATIVE_MARKERS):
        return FailureClass.AUTHORITATIVE
    if any(m in msg for m in _TRANSIENT_MARKERS):
        return FailureClass.TRANSIENT
    return FailureClass.AUTHORITATIVE  # fail-closed default: do not retry unknown errors forever


@dataclass(frozen=True)
class RetryPolicy:
    """Bounded exponential backoff with full jitter + an overall deadline budget."""

    max_retries: int = 5
    base_delay_s: float = 1.0
    max_delay_s: float = 30.0
    multiplier: float = 2.0
    deadline_s: float = 120.0
    jitter_fn: Callable[[], float] = random.random   # [0, 1)

    def __post_init__(self) -> None:
        if self.max_retries < 0 or self.base_delay_s <= 0 or self.deadline_s <= 0:
            raise ValueError("invalid retry policy")

    def backoff_delay(self, attempt: int) -> float:
        raw = min(self.max_delay_s, self.base_delay_s * (self.multiplier ** attempt))
        # Full jitter in [50%, 100%] of the raw delay (anti-thundering-herd, still bounded).
        return raw * (0.5 + 0.5 * self.jitter_fn())


@dataclass
class RecoveryDecision:
    retry: bool
    failed_safe: bool
    delay_s: float
    failure_class: FailureClass
    reason: str = ""


@dataclass
class ReconciliationRecovery:
    """Fail-closed reconciliation recovery state machine (directive §8)."""

    policy: RetryPolicy = field(default_factory=RetryPolicy)
    now_fn: Callable[[], float] = time.monotonic
    _state: RecoveryState = RecoveryState.HEALTHY
    _attempts: int = 0
    _window_started: Optional[float] = None
    _reason: str = ""

    @property
    def state(self) -> RecoveryState:
        return self._state

    @property
    def execution_eligible(self) -> bool:
        """Elective execution is eligible ONLY in HEALTHY (a reconnect alone never restores it)."""
        return self._state is RecoveryState.HEALTHY

    @property
    def new_orders_suspended(self) -> bool:
        return self._state is not RecoveryState.HEALTHY

    @property
    def is_failed_safe(self) -> bool:
        return self._state is RecoveryState.FAILED_SAFE

    def on_attempt(self) -> None:
        """Mark the start of a reconciliation attempt (DEGRADED/RECOVERING -> RECONCILING)."""
        if self._state in (RecoveryState.DEGRADED, RecoveryState.RECOVERING):
            self._state = RecoveryState.RECONCILING

    def on_success(self) -> None:
        """A successful AUTHENTICATED reconciliation restores HEALTHY and resets the budget."""
        self._state = RecoveryState.HEALTHY
        self._attempts = 0
        self._window_started = None
        self._reason = ""

    def on_failure(self, exc: BaseException) -> RecoveryDecision:
        """Classify + decide: retry (with backoff) or transition to FAILED_SAFE."""
        cls = classify_failure(exc)
        if cls is FailureClass.AUTHORITATIVE:
            self._state = RecoveryState.FAILED_SAFE
            self._reason = f"authoritative:{type(exc).__name__}"
            return RecoveryDecision(False, True, 0.0, cls, self._reason)

        now = self.now_fn()
        if self._state is RecoveryState.HEALTHY:
            self._state = RecoveryState.DEGRADED
            self._window_started = now
            self._attempts = 0

        exhausted = (
            self._attempts >= self.policy.max_retries
            or (self._window_started is not None
                and (now - self._window_started) >= self.policy.deadline_s)
        )
        if exhausted:
            self._state = RecoveryState.FAILED_SAFE
            self._reason = "retry_budget_exhausted"
            return RecoveryDecision(False, True, 0.0, cls, self._reason)

        delay = retry_after_seconds(exc)
        if delay is None:
            delay = self.policy.backoff_delay(self._attempts)
        self._attempts += 1
        self._state = RecoveryState.RECOVERING
        return RecoveryDecision(True, False, delay, cls, "transient_retry")

    def status(self) -> dict:
        """Sanitized operational health snapshot (no secrets, no raw broker detail)."""
        return {
            "recovery_state": self._state.value,
            "new_orders_suspended": self.new_orders_suspended,
            "execution_eligible": self.execution_eligible,
            "retry_attempts": self._attempts,
            "reason": self._reason,
        }
