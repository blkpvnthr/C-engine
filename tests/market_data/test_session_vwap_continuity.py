"""M10-F §4 — SessionVWAP session-aware keys (legacy default preserved)."""

from __future__ import annotations

import datetime as _dt
from zoneinfo import ZoneInfo

from cengine.indicator_context import session_aware_vwap_key
from indicators import SessionVWAP

_ET = ZoneInfo("America/New_York")


def _ts(y, mo, d, h, mi):
    return int(_dt.datetime(y, mo, d, h, mi, tzinfo=_ET).timestamp() * 1e9)


def test_legacy_default_unchanged_utc_day_reset():
    v = SessionVWAP()  # legacy: UTC-calendar-day key (account01 behavior)
    v1 = v.update("QQQ", _ts(2026, 12, 2, 10, 0), typical_price=100.0, volume=10)
    v2 = v.update("QQQ", _ts(2026, 12, 2, 10, 1), typical_price=110.0, volume=10)
    assert v1 == 100.0
    assert v2 == 105.0  # accumulated within the same UTC day
    # next UTC day -> reset
    v3 = v.update("QQQ", _ts(2026, 12, 3, 10, 0), typical_price=200.0, volume=5)
    assert v3 == 200.0


def test_session_aware_separates_feeds():
    v = SessionVWAP(session_key_fn=session_aware_vwap_key)
    ts = _ts(2026, 12, 2, 10, 0)  # regular session
    a = v.update("QQQ", ts, typical_price=100.0, volume=10, feed="sip")
    b = v.update("QQQ", ts, typical_price=120.0, volume=10, feed="boats")  # different feed
    assert a == 100.0
    assert b == 120.0  # boats VWAP did NOT blend with the sip accumulation


def test_session_aware_resets_on_session_boundary():
    v = SessionVWAP(session_key_fn=session_aware_vwap_key)
    reg = v.update("QQQ", _ts(2026, 12, 2, 15, 0), typical_price=100.0, volume=10, feed="sip")
    assert reg == 100.0
    # same feed, but now the overnight session (BOATS) -> distinct key -> reset
    ovn = v.update("QQQ", _ts(2026, 12, 2, 21, 0), typical_price=130.0, volume=10, feed="boats")
    assert ovn == 130.0


def test_session_aware_accumulates_within_same_session_and_feed():
    v = SessionVWAP(session_key_fn=session_aware_vwap_key)
    a = v.update("QQQ", _ts(2026, 12, 2, 10, 0), typical_price=100.0, volume=10, feed="sip")
    b = v.update("QQQ", _ts(2026, 12, 2, 10, 5), typical_price=110.0, volume=10, feed="sip")
    assert a == 100.0 and b == 105.0  # same feed+regular session -> accumulate


def test_overnight_legs_share_trade_date_key():
    # evening (Wed 21:00) and early-morning (Thu 02:00) both attribute to trade-date Thu
    v = SessionVWAP(session_key_fn=session_aware_vwap_key)
    eve = v.update("QQQ", _ts(2026, 12, 2, 21, 0), typical_price=100.0, volume=10, feed="boats")
    morn = v.update("QQQ", _ts(2026, 12, 3, 2, 0), typical_price=110.0, volume=10, feed="boats")
    assert eve == 100.0
    assert morn == 105.0  # same overnight trade-date + feed -> continuous


def test_reset_and_current_session():
    v = SessionVWAP(session_key_fn=session_aware_vwap_key)
    v.update("QQQ", _ts(2026, 12, 2, 10, 0), typical_price=100.0, volume=10, feed="sip")
    assert v.current_session("QQQ") is not None
    v.reset("QQQ")
    assert v.current_session("QQQ") is None
    assert v.value("QQQ") is None
