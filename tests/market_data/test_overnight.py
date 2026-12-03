"""Addendum §D/§E/§F — overnight trade-date rollover, asset eligibility, order constraints."""

from __future__ import annotations

import datetime as _dt
from zoneinfo import ZoneInfo

import pytest

from cengine.overnight import (
    AssetOvernightStatus,
    OvernightAssetEligibility,
    evaluate_overnight_order,
    next_eligibility_refresh_ns,
    trade_date,
)

_ET = ZoneInfo("America/New_York")


def _ts(y, mo, d, h, mi):
    return int(_dt.datetime(y, mo, d, h, mi, tzinfo=_ET).timestamp() * 1e9)


# Dec 2 2026 = Wed, Dec 3 = Thu, Dec 4 = Fri, Dec 5 = Sat, Dec 7 = Mon.
def test_trade_date_daytime_is_same_day():
    assert trade_date(_ts(2026, 12, 2, 10, 0)) == _dt.date(2026, 12, 2)


def test_trade_date_evening_overnight_rolls_to_next_trading_day():
    # Wed 21:00 overnight -> Thu Dec 3
    assert trade_date(_ts(2026, 12, 2, 21, 0)) == _dt.date(2026, 12, 3)


def test_trade_date_early_morning_overnight_belongs_to_that_trading_day():
    # Thu 02:00 overnight leg -> Thu Dec 3
    assert trade_date(_ts(2026, 12, 3, 2, 0)) == _dt.date(2026, 12, 3)


def test_trade_date_friday_evening_rolls_over_weekend_to_monday():
    assert trade_date(_ts(2026, 12, 4, 21, 0)) == _dt.date(2026, 12, 7)


def test_next_eligibility_refresh_is_1955_et_on_a_trading_day():
    nxt = next_eligibility_refresh_ns(_ts(2026, 12, 2, 10, 0))
    et = _dt.datetime.fromtimestamp(nxt / 1e9, tz=_ET)
    assert (et.hour, et.minute) == (19, 55)
    from cengine.runtime.calendar import is_trading_day
    assert is_trading_day(et.date())


def _status(sym, tradable=True, halted=False):
    return AssetOvernightStatus(sym, tradable, halted, 0)


def test_eligibility_fail_closed_when_unknown():
    e = OvernightAssetEligibility(max_age_ns=1_000_000_000)
    ok, reason = e.is_overnight_eligible("QQQ", now_ns=0)
    assert ok is False and reason == "overnight_eligibility_unknown"


def test_eligibility_tradable_fresh_passes():
    e = OvernightAssetEligibility(max_age_ns=10 ** 12)
    e.refresh([_status("QQQ", tradable=True, halted=False)], now_ns=100)
    ok, reason = e.is_overnight_eligible("QQQ", now_ns=200)
    assert ok is True and reason == ""


def test_eligibility_fail_closed_on_halt_not_tradable_and_stale():
    e = OvernightAssetEligibility(max_age_ns=50)
    e.refresh([_status("HALT", halted=True), _status("NOTRADE", tradable=False),
               _status("OK", tradable=True)], now_ns=100)
    assert e.is_overnight_eligible("HALT", now_ns=120)[1] == "overnight_halted"
    assert e.is_overnight_eligible("NOTRADE", now_ns=120)[1] == "overnight_not_tradable"
    # OK but stale (beyond max_age)
    assert e.is_overnight_eligible("OK", now_ns=1000)[1] == "overnight_eligibility_stale"


def test_startup_refresh_required_when_no_or_stale_data():
    e = OvernightAssetEligibility(max_age_ns=50)
    assert e.needs_startup_refresh(now_ns=0) is True
    e.refresh([_status("QQQ")], now_ns=100)
    assert e.needs_startup_refresh(now_ns=120) is False
    assert e.needs_startup_refresh(now_ns=1000) is True  # went stale


def test_overnight_order_constraints():
    def ev(**kw):
        base = dict(order_type="limit", time_in_force="day", extended_hours=True,
                    is_fractional=False)
        base.update(kw)
        return evaluate_overnight_order(**base)

    assert ev() == ""  # limit + day + extended_hours + non-fractional
    assert ev(order_type="market") == "overnight_requires_limit"
    assert ev(time_in_force="ioc") == "overnight_tif_unsupported"
    assert ev(extended_hours=False) == "extended_hours_required"
    assert ev(is_fractional=True) == "overnight_fractional_not_permitted"
    assert ev(is_fractional=True, allow_fractional=True) == ""  # explicit internal policy


def test_eligibility_rejects_bad_max_age():
    with pytest.raises(ValueError):
        OvernightAssetEligibility(max_age_ns=0)
