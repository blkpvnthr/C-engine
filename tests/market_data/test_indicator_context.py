"""M10-F §3/§5/§7 — indicator context, continuity guard, readiness contract."""

from __future__ import annotations

import datetime as _dt
from zoneinfo import ZoneInfo

import pytest

from cengine.indicator_context import (
    ContinuityGuard,
    IndicatorReadiness,
    build_indicator_context,
    session_aware_vwap_key,
)

_ET = ZoneInfo("America/New_York")
MIN = 60_000_000_000


def _ts(y, mo, d, h, mi):
    return int(_dt.datetime(y, mo, d, h, mi, tzinfo=_ET).timestamp() * 1e9)


def _ctx(feed="sip", ts=None, tf=MIN, gen=1, dq="realtime_executable"):
    return build_indicator_context(
        symbol="QQQ", feed=feed, timeframe_ns=tf,
        timestamp_ns=ts if ts is not None else _ts(2026, 12, 2, 10, 0),
        connection_generation=gen, data_quality=dq)


def test_context_is_account_neutral():
    ctx = _ctx()
    # no account fields anywhere on the context
    for field in ("symbol", "feed", "timeframe_ns", "trading_session", "trade_date",
                  "connection_generation", "data_quality", "config_key"):
        assert hasattr(ctx, field)
    assert not any("account" in f for f in ctx.__slots__)


def test_vwap_key_distinct_per_feed_and_session():
    reg_sip = session_aware_vwap_key("QQQ", _ts(2026, 12, 2, 10, 0), "sip")
    reg_iex = session_aware_vwap_key("QQQ", _ts(2026, 12, 2, 10, 0), "iex")
    ovn = session_aware_vwap_key("QQQ", _ts(2026, 12, 2, 21, 0), "boats")
    assert reg_sip != reg_iex       # feed-separated
    assert reg_sip != ovn           # session-separated


def test_continuity_guard_detects_epoch_change():
    g = ContinuityGuard()
    assert g.observe(_ctx(feed="sip")) is False            # first observation: no change
    assert g.observe(_ctx(feed="sip")) is False            # same epoch
    assert g.observe(_ctx(feed="boats", ts=_ts(2026, 12, 2, 21, 0))) is True  # feed+session change
    assert g.observe(_ctx(feed="boats", ts=_ts(2026, 12, 2, 21, 0))) is False


def test_continuity_guard_detects_timeframe_change():
    g = ContinuityGuard()
    g.observe(_ctx(tf=MIN))
    assert g.observe(_ctx(tf=5 * MIN)) is True   # timeframe change breaks continuity


def test_readiness_requires_all_conditions():
    r = IndicatorReadiness(min_observations=30)
    ctx = _ctx(feed="boats", gen=2)
    # happy path
    assert r.evaluate(ctx=ctx, observations=30, recursive_initialized=True,
                      data_quality_execution_grade=True, expected_feed="boats",
                      expected_generation=2).ready is True
    # insufficient observations
    assert r.evaluate(ctx=ctx, observations=10, recursive_initialized=True,
                      data_quality_execution_grade=True).reason == (
        "insufficient_compatible_observations")
    # feed mismatch
    assert r.evaluate(ctx=ctx, observations=30, recursive_initialized=True,
                      data_quality_execution_grade=True, expected_feed="sip").reason == (
        "feed_mismatch")
    # stale generation
    assert r.evaluate(ctx=ctx, observations=30, recursive_initialized=True,
                      data_quality_execution_grade=True, expected_generation=1).reason == (
        "stale_connection_generation")
    # recursive state not initialized
    assert r.evaluate(ctx=ctx, observations=30, recursive_initialized=False,
                      data_quality_execution_grade=True).reason == (
        "recursive_state_uninitialized")
    # delayed/derived data cannot establish execution-grade readiness
    assert r.evaluate(ctx=ctx, observations=30, recursive_initialized=True,
                      data_quality_execution_grade=False).reason == "non_execution_grade_data"


def test_readiness_timeframe_mismatch():
    r = IndicatorReadiness(min_observations=5)
    ctx = _ctx(tf=MIN)
    assert r.evaluate(ctx=ctx, observations=5, recursive_initialized=True,
                      data_quality_execution_grade=True,
                      expected_timeframe_ns=5 * MIN).reason == "timeframe_mismatch"


def test_readiness_rejects_bad_min():
    with pytest.raises(ValueError):
        IndicatorReadiness(min_observations=0)
