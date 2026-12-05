"""Session-aware market-data feed policy + controller (M10.5/M10.6).

Maps the current market session to the mandatory feed policy — SIP primary daytime,
BOATS primary overnight, IEX fallback where valid — with entitlement/availability
gating (no silent SIP↔IEX downgrade), explicit suspension when no valid feed exists,
and transition hysteresis to prevent flapping. It is pure and deterministic over an
injected timestamp + entitlement/availability predicates, so it is fully testable
without a broker or a network.

Reuses ``cengine.runtime.calendar`` for the regular/pre/after/closed classification.
``calendar`` has no OVERNIGHT phase (its CLOSED covers nights/weekends/holidays), so a
distinct :class:`FeedSession.OVERNIGHT` is defined for the BOATS window
(~20:00–04:00 ET, configurable). The EXACT Blue Ocean ATS operating calendar is an
entitlement-gated external fact (see reports/m10/account02/boats_feasibility_assessment.md);
this models a configurable, documented window and never fabricates provider sessions.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, replace
from enum import Enum
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from cengine.feed_registry import is_execution_grade
from cengine.runtime.calendar import SessionPhase, is_trading_day, session_phase

_ET = ZoneInfo("America/New_York")

# Default BOATS overnight window (ET minutes-of-day): 20:00 (1200) .. 04:00 (240).
DEFAULT_OVERNIGHT_START_MINUTE = 20 * 60
DEFAULT_OVERNIGHT_END_MINUTE = 4 * 60


class FeedSession(str, Enum):
    REGULAR = "regular"
    PRE_MARKET = "pre_market"
    AFTER_HOURS = "after_hours"
    OVERNIGHT = "overnight"   # BOATS window (not a calendar phase)
    CLOSED = "closed"         # weekend / holiday / outside overnight — no equity feed


def _et(ts_ns: int) -> _dt.datetime:
    return _dt.datetime.fromtimestamp(ts_ns / 1e9, tz=_ET)


def classify_feed_session(
    ts_ns: int,
    *,
    overnight_start_minute: int = DEFAULT_OVERNIGHT_START_MINUTE,
    overnight_end_minute: int = DEFAULT_OVERNIGHT_END_MINUTE,
) -> FeedSession:
    """Classify a timestamp into a feed session (ET, DST/holiday-aware via calendar).

    Regular/pre-market/after-hours defer to the exchange calendar. The remaining
    ``CLOSED`` span is split: the BOATS overnight window attached to a trading day's
    night becomes ``OVERNIGHT``; everything else (weekend/holiday nights outside the
    window) stays ``CLOSED`` so no equity feed is assumed.
    """
    phase = session_phase(ts_ns)
    if phase == SessionPhase.REGULAR:
        return FeedSession.REGULAR
    if phase == SessionPhase.PRE_MARKET:
        return FeedSession.PRE_MARKET
    if phase == SessionPhase.AFTER_HOURS:
        return FeedSession.AFTER_HOURS

    # phase == CLOSED: is this the BOATS overnight window adjacent to a trading day?
    et = _et(ts_ns)
    minute = et.hour * 60 + et.minute
    today = et.date()
    # Evening leg (>= start): overnight belongs to tonight iff today is a trading day.
    if minute >= overnight_start_minute and is_trading_day(today):
        return FeedSession.OVERNIGHT
    # Early-morning leg (< end): overnight continues from the prior trading day and/or
    # precedes a trading day. Eligible if either the previous day or today trades.
    if minute < overnight_end_minute and (
        is_trading_day(today) or is_trading_day(today - _dt.timedelta(days=1))
    ):
        return FeedSession.OVERNIGHT
    return FeedSession.CLOSED


@dataclass(frozen=True, slots=True)
class FeedDecision:
    """The selected feed for a session. ``feed`` None means suspend new equity exposure.

    ``execution_grade`` reflects the registry: delayed/indicative/derived feeds (e.g. the
    derived ``overnight`` feed, ``delayed_sip``) are False, so a degraded data feed keeps
    DATA flowing for monitoring/research while the eligibility layer still blocks
    execution-grade actions on it (addendum §B).
    """

    feed: Optional[str]
    reason: str
    degraded: bool = False  # using a fallback rather than the session's preferred feed
    execution_grade: bool = False


# Session -> (preferred feed, ordered fallbacks). Mandatory policy (M10.5.1 + addendum §B):
# SIP daytime (IEX fallback), BOATS overnight with the DERIVED overnight feed as a
# data-only alternative. IEX is NEVER an overnight substitute; the derived overnight feed
# is NOT execution-grade (enforced via FeedDecision.execution_grade + the eligibility layer).
DEFAULT_SESSION_FEEDS: dict[FeedSession, tuple[Optional[str], tuple[str, ...]]] = {
    FeedSession.REGULAR: ("sip", ("iex",)),
    FeedSession.PRE_MARKET: ("sip", ("iex",)),
    FeedSession.AFTER_HOURS: ("sip", ("iex",)),
    FeedSession.OVERNIGHT: ("boats", ("overnight",)),
    FeedSession.CLOSED: (None, ()),
}


def select_feed(
    session: FeedSession,
    *,
    entitled: Callable[[str], bool] = lambda feed: True,
    available: Callable[[str], bool] = lambda feed: True,
    policy: Optional[dict] = None,
) -> FeedDecision:
    """Pick the effective feed for ``session`` honoring entitlement + availability.

    Returns the preferred feed when entitled+available; otherwise the first eligible
    fallback (``degraded=True``); otherwise ``feed=None`` (suspend new exposure) — never
    a silent downgrade to an unentitled/unavailable or policy-forbidden feed.
    """
    policy = policy or DEFAULT_SESSION_FEEDS
    preferred, fallbacks = policy.get(session, (None, ()))
    if preferred is None:
        return FeedDecision(None, "equity_market_closed", degraded=False)
    for index, candidate in enumerate((preferred, *fallbacks)):
        if entitled(candidate) and available(candidate):
            return FeedDecision(
                candidate,
                "preferred" if index == 0 else "fallback",
                degraded=index != 0,
                execution_grade=is_execution_grade(candidate),
            )
    return FeedDecision(None, "no_valid_feed", degraded=True)


class SessionFeedController:
    """Drives the effective feed across sessions with transition hysteresis.

    A switch to a different *active* feed requires ``switch_confirmations`` consecutive
    observations (anti-flap). The initial selection and any transition to suspension
    (``feed=None``) apply immediately (a dead/closed feed must never keep authorizing
    new exposure while hysteresis settles).
    """

    def __init__(
        self,
        *,
        policy: Optional[dict] = None,
        switch_confirmations: int = 2,
        entitled: Callable[[str], bool] = lambda feed: True,
        available: Callable[[str], bool] = lambda feed: True,
    ) -> None:
        if switch_confirmations < 1:
            raise ValueError("switch_confirmations must be >= 1")
        self._policy = policy
        self._confirmations = switch_confirmations
        self._entitled = entitled
        self._available = available
        self._current: Optional[str] = None
        self._ever_set = False
        self._pending: Optional[str] = None
        self._pending_count = 0

    @property
    def current_feed(self) -> Optional[str]:
        return self._current

    def observe(self, session: FeedSession) -> FeedDecision:
        decision = select_feed(
            session, entitled=self._entitled, available=self._available, policy=self._policy
        )
        target = decision.feed

        if target is None:  # suspend immediately (safety)
            changed = self._current is not None
            self._current = None
            self._ever_set = True
            self._pending = None
            self._pending_count = 0
            return replace(decision, reason="suspended" if changed else decision.reason)

        if not self._ever_set:  # initial selection applies immediately
            self._current = target
            self._ever_set = True
            self._pending = None
            self._pending_count = 0
            return replace(decision, reason="initial")

        if target == self._current:  # stable
            self._pending = None
            self._pending_count = 0
            return replace(decision, reason="stable")

        # Different active feed -> require consecutive confirmations (hysteresis).
        if target == self._pending:
            self._pending_count += 1
        else:
            self._pending = target
            self._pending_count = 1
        if self._pending_count >= self._confirmations:
            previous = self._current
            self._current = target
            self._pending = None
            self._pending_count = 0
            return replace(decision, reason=f"switched_from_{previous}")
        # Holding the current feed while the new target is being confirmed.
        return FeedDecision(
            self._current, "holding", degraded=decision.degraded,
            execution_grade=is_execution_grade(self._current) if self._current else False,
        )
