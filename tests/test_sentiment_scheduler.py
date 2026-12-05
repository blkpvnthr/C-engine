"""Tests for the autonomous intelligence scheduler (M9 §11).

Deterministic: fixed ET datetimes are converted to epoch-ns and fed to ``due``.
A known regular trading Wednesday (2026-01-07) and a known Saturday (2026-01-10)
are used; neither is a US market holiday.
"""

from __future__ import annotations

import datetime as _dt
from zoneinfo import ZoneInfo

from cengine.sentiment.scheduler import IntelligenceScheduler

_ET = ZoneInfo("America/New_York")


def _ns(year, month, day, hour, minute) -> int:
    dt = _dt.datetime(year, month, day, hour, minute, tzinfo=_ET)
    return int(dt.timestamp() * 1e9)


def test_fires_once_after_target_on_trading_day():
    sched = IntelligenceScheduler()
    # 09:31 ET on a trading Wednesday: 04:00, 08:00, 09:15, 09:30 targets passed.
    due = sched.due(_ns(2026, 1, 7, 9, 31))
    assert "market_open" in due
    assert "pre_open_regime" in due
    # Firing again at the same time yields nothing new (once-per-day).
    assert sched.due(_ns(2026, 1, 7, 9, 31)) == []


def test_intraday_gated_on_trading_day():
    sched = IntelligenceScheduler()
    # Saturday 2026-01-10 at 12:30 ET: research-window labels fire, intraday do not.
    due = sched.due(_ns(2026, 1, 10, 12, 30))
    assert "overnight_international" in due  # research-window: any day
    assert "premarket_macro" in due
    assert "midday" not in due  # intraday: trading days only
    assert "market_open" not in due


def test_research_labels_run_any_day():
    sched = IntelligenceScheduler()
    due = sched.due(_ns(2026, 1, 10, 21, 0))  # Saturday 21:00 ET
    assert "daily_aggregation" in due
    assert "post_market" in due


def test_reset_day_allows_refire():
    sched = IntelligenceScheduler()
    sched.due(_ns(2026, 1, 7, 9, 31))
    sched.reset_day()
    due = sched.due(_ns(2026, 1, 7, 9, 31))
    assert "market_open" in due


def test_next_due_returns_upcoming():
    sched = IntelligenceScheduler()
    # At 05:00 ET on a trading day, next upcoming is premarket_macro (08:00).
    nxt = sched.next_due(_ns(2026, 1, 7, 5, 0))
    assert nxt is not None
    label, ns = nxt
    assert label == "premarket_macro"
    assert ns > _ns(2026, 1, 7, 5, 0)


def test_nothing_due_before_first_target():
    sched = IntelligenceScheduler()
    # 03:00 ET, before the 04:00 first assessment.
    assert sched.due(_ns(2026, 1, 7, 3, 0)) == []
