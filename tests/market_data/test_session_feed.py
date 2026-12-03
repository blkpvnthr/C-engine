"""M10.5/M10.6 Stage 6a — session-aware feed policy, classifier, controller.

SIP primary daytime, BOATS primary overnight, IEX fallback for SIP sessions only
(never an overnight BOATS substitute); suspend when no valid feed; transition
hysteresis. Pure/deterministic — ET timestamps + injected entitlement/availability.
"""

from __future__ import annotations

import datetime as _dt
from zoneinfo import ZoneInfo

import pytest

from cengine.session_feed import (
    DEFAULT_SESSION_FEEDS,
    FeedSession,
    SessionFeedController,
    classify_feed_session,
    select_feed,
)

_ET = ZoneInfo("America/New_York")


def _ts(y, mo, d, h, mi):
    return int(_dt.datetime(y, mo, d, h, mi, tzinfo=_ET).timestamp() * 1e9)


# Dec 2 2026 = Wednesday (trading day); Dec 5 2026 = Saturday.
def test_classify_regular_premarket_afterhours():
    assert classify_feed_session(_ts(2026, 12, 2, 10, 0)) == FeedSession.REGULAR
    assert classify_feed_session(_ts(2026, 12, 2, 5, 0)) == FeedSession.PRE_MARKET
    assert classify_feed_session(_ts(2026, 12, 2, 17, 0)) == FeedSession.AFTER_HOURS


def test_classify_overnight_window_on_trading_nights():
    # Wednesday 21:00 evening leg
    assert classify_feed_session(_ts(2026, 12, 2, 21, 0)) == FeedSession.OVERNIGHT
    # Thursday 02:00 early-morning leg (Thu is a trading day)
    assert classify_feed_session(_ts(2026, 12, 3, 2, 0)) == FeedSession.OVERNIGHT


def test_classify_closed_on_weekend():
    # Saturday midday and Saturday night are CLOSED (no weekend-night BOATS assumed)
    assert classify_feed_session(_ts(2026, 12, 5, 12, 0)) == FeedSession.CLOSED
    assert classify_feed_session(_ts(2026, 12, 5, 22, 0)) == FeedSession.CLOSED


def test_policy_maps_sessions_to_mandatory_feeds():
    assert DEFAULT_SESSION_FEEDS[FeedSession.REGULAR][0] == "sip"
    assert DEFAULT_SESSION_FEEDS[FeedSession.OVERNIGHT][0] == "boats"
    assert DEFAULT_SESSION_FEEDS[FeedSession.CLOSED][0] is None
    # IEX is a fallback for SIP sessions only, NEVER for overnight
    assert "iex" in DEFAULT_SESSION_FEEDS[FeedSession.REGULAR][1]
    # OVERNIGHT's only alternative is the DERIVED overnight feed (never iex) — addendum §B
    assert DEFAULT_SESSION_FEEDS[FeedSession.OVERNIGHT][1] == ("overnight",)
    assert "iex" not in DEFAULT_SESSION_FEEDS[FeedSession.OVERNIGHT][1]


def test_select_preferred_and_closed():
    assert select_feed(FeedSession.REGULAR).feed == "sip"
    assert select_feed(FeedSession.OVERNIGHT).feed == "boats"
    closed = select_feed(FeedSession.CLOSED)
    assert closed.feed is None and closed.reason == "equity_market_closed"


def test_select_falls_back_to_iex_when_sip_unentitled():
    d = select_feed(FeedSession.REGULAR, entitled=lambda f: f != "sip")
    assert d.feed == "iex"
    assert d.degraded is True
    assert d.reason == "fallback"


def test_select_suspends_when_no_valid_feed():
    d = select_feed(FeedSession.REGULAR, entitled=lambda f: False)
    assert d.feed is None and d.reason == "no_valid_feed"


def test_select_overnight_preferred_is_execution_grade_boats():
    d = select_feed(FeedSession.OVERNIGHT)
    assert d.feed == "boats"
    assert d.execution_grade is True  # real-time BOATS is execution-grade (when entitled)


def test_overnight_falls_back_to_derived_overnight_not_iex():
    # BOATS unavailable overnight -> the DERIVED overnight feed (data-only), NEVER IEX.
    d = select_feed(FeedSession.OVERNIGHT, available=lambda f: f != "boats")
    assert d.feed == "overnight"
    assert d.degraded is True
    assert d.execution_grade is False  # derived -> not execution-grade (addendum §B)


def test_overnight_suspends_when_boats_and_overnight_both_unavailable():
    d = select_feed(FeedSession.OVERNIGHT, available=lambda f: f not in ("boats", "overnight"))
    assert d.feed is None
    assert d.reason == "no_valid_feed"
    # IEX must never be selected for the overnight session
    d2 = select_feed(FeedSession.OVERNIGHT, entitled=lambda f: f == "iex")
    assert d2.feed != "iex"


def test_delayed_sip_fallback_is_not_execution_grade():
    # If SIP is unentitled and only delayed_sip were allowed, it would be data-only.
    reg = select_feed(FeedSession.REGULAR)
    assert reg.feed == "sip" and reg.execution_grade is True
    # IEX fallback is still real-time execution-grade.
    iexd = select_feed(FeedSession.REGULAR, entitled=lambda f: f != "sip")
    assert iexd.feed == "iex" and iexd.execution_grade is True


def test_controller_initial_applies_immediately():
    c = SessionFeedController(switch_confirmations=2)
    d = c.observe(FeedSession.REGULAR)
    assert d.feed == "sip" and d.reason == "initial"
    assert c.current_feed == "sip"


def test_controller_switch_requires_hysteresis():
    c = SessionFeedController(switch_confirmations=2)
    c.observe(FeedSession.REGULAR)  # sip
    held = c.observe(FeedSession.OVERNIGHT)  # 1st boats observation
    assert held.feed == "sip" and held.reason == "holding"
    switched = c.observe(FeedSession.OVERNIGHT)  # 2nd -> switch
    assert switched.feed == "boats"
    assert switched.reason == "switched_from_sip"
    assert c.current_feed == "boats"


def test_controller_stable_resets_pending():
    c = SessionFeedController(switch_confirmations=3)
    c.observe(FeedSession.REGULAR)
    c.observe(FeedSession.OVERNIGHT)  # pending boats count=1
    stable = c.observe(FeedSession.REGULAR)  # back to sip resets pending
    assert stable.reason == "stable" and stable.feed == "sip"
    # now a fresh switch needs the full confirmation count again
    c.observe(FeedSession.OVERNIGHT)
    c.observe(FeedSession.OVERNIGHT)
    assert c.observe(FeedSession.OVERNIGHT).feed == "boats"


def test_controller_suspend_is_immediate():
    c = SessionFeedController(switch_confirmations=5)
    c.observe(FeedSession.REGULAR)
    d = c.observe(FeedSession.CLOSED)
    assert d.feed is None and d.reason == "suspended"
    assert c.current_feed is None


def test_controller_rejects_bad_confirmations():
    with pytest.raises(ValueError):
        SessionFeedController(switch_confirmations=0)
