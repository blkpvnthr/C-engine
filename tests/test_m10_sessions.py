"""Tests for the M10 multi-session market model incl. overnight/BOATS (M10.1/8/10)."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from cengine.m10.sessions import (
    SESSION_FEATURE_NAMES,
    MarketSession,
    is_execution_session,
    is_extended_hours,
    market_session,
    session_features,
    session_order_policy,
)
from cengine.runtime.calendar import early_closes, holidays, is_trading_day

_ET = ZoneInfo("America/New_York")


def _ns(d: dt.date, h: int, mi: int = 0) -> int:
    return int(dt.datetime(d.year, d.month, d.day, h, mi, tzinfo=_ET).timestamp() * 1e9)


def _find(weekday: int, *, trading: bool, after: str = "2026-06-01") -> dt.date:
    d = dt.date.fromisoformat(after)
    for _ in range(60):
        if d.weekday() == weekday and is_trading_day(d) == trading:
            return d
        d += dt.timedelta(days=1)
    raise AssertionError("no matching date found")


def test_regular_premarket_afterhours_overnight():
    mon = _find(0, trading=True)              # a trading Monday
    assert market_session(_ns(mon, 10, 0)) is MarketSession.REGULAR
    assert market_session(_ns(mon, 5, 0)) is MarketSession.PRE_MARKET
    assert market_session(_ns(mon, 17, 0)) is MarketSession.AFTER_HOURS
    assert market_session(_ns(mon, 2, 0)) is MarketSession.OVERNIGHT   # morning leads into Mon


def test_sunday_evening_is_overnight_saturday_is_closed():
    mon = _find(0, trading=True)
    sun = mon - dt.timedelta(days=1)
    assert market_session(_ns(sun, 22, 0)) is MarketSession.OVERNIGHT  # leads into Mon
    sat = _find(5, trading=False)
    assert market_session(_ns(sat, 12, 0)) is MarketSession.CLOSED


def test_friday_evening_closed_no_overnight_into_weekend():
    fri = _find(4, trading=True)
    assert market_session(_ns(fri, 22, 0)) is MarketSession.CLOSED     # Sat does not trade


def test_early_close_half_day():
    # a trading half-day (a full holiday that is also an early-close date is still CLOSED)
    bf = next(d for d in sorted(early_closes(2026)) if is_trading_day(d))
    assert is_trading_day(bf)
    assert market_session(_ns(bf, 12, 0)) is MarketSession.REGULAR
    assert market_session(_ns(bf, 13, 30)) is MarketSession.AFTER_HOURS


def test_holiday_closed():
    hol = next(h for h in sorted(holidays(2026)) if h.weekday() < 5)
    assert market_session(_ns(hol, 10, 0)) is MarketSession.CLOSED


def test_order_policies():
    reg = session_order_policy(MarketSession.REGULAR)
    assert reg.market_allowed and not reg.limit_required and not reg.extended_hours_flag

    overnight = session_order_policy(MarketSession.OVERNIGHT)
    assert overnight.allows_orders and overnight.limit_required
    assert overnight.extended_hours_flag and overnight.requires_overnight_tradable
    assert "gtc" in overnight.time_in_force and not overnight.market_allowed

    pre = session_order_policy(MarketSession.PRE_MARKET)
    assert pre.limit_required and pre.extended_hours_flag and not pre.market_allowed

    closed = session_order_policy(MarketSession.CLOSED)
    assert not closed.allows_orders

    assert is_execution_session(MarketSession.OVERNIGHT)
    assert not is_execution_session(MarketSession.CLOSED)
    assert is_extended_hours(MarketSession.AFTER_HOURS)
    assert not is_extended_hours(MarketSession.REGULAR)


def test_session_features_pit_and_onehot():
    mon = _find(0, trading=True)
    feats = session_features(_ns(mon, 10, 0))
    onehot = [feats[f"session_{s.value}"] for s in MarketSession]
    assert sum(onehot) == 1.0                 # exactly one session active
    assert feats["is_regular"] == 1.0 and feats["is_overnight"] == 0.0
    assert feats["minute_of_day"] == 10 * 60
    assert feats["feature_version"]
    # declared feature-name list matches the numeric features emitted
    for name in SESSION_FEATURE_NAMES:
        assert name in feats
