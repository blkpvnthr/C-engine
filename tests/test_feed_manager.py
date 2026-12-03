"""Acceptance-critical tests for the SIP-primary / IEX-fallback feed manager
(M9 §4). Fully offline and deterministic via injected ``now_ns``.
"""

from __future__ import annotations

from cengine.sentiment.config import FeedPolicyConfig
from cengine.sentiment.feed.manager import FeedManager, FeedState

NS = 1_000_000_000


def _cfg(**kw) -> FeedPolicyConfig:
    base = dict(failure_threshold=3, stale_seconds=15.0, recovery_seconds=120.0,
                failback_cooldown_seconds=300.0)
    base.update(kw)
    return FeedPolicyConfig(**base)


def test_starts_on_sip_primary():
    fm = FeedManager(_cfg())
    assert fm.active_feed == "sip"
    assert fm.requested_feed == "sip"
    assert fm.state == FeedState.PRIMARY


def test_fallback_after_consecutive_failures():
    fm = FeedManager(_cfg())
    t = 0
    for _ in range(3):
        t += NS
        fm.observe_failure("sip", t, kind="disconnect")
    d = fm.evaluate(t, market_active=True)
    assert d.should_switch is True
    assert d.active_feed == "iex"
    assert d.degraded is True
    assert d.reason == "repeated_failures"


def test_immediate_fallback_on_entitlement_error():
    fm = FeedManager(_cfg())
    fm.observe_event("sip", NS)
    fm.observe_failure("sip", NS, kind="entitlement")
    d = fm.evaluate(NS)
    assert d.active_feed == "iex"
    assert d.reason == "entitlement"


def test_immediate_fallback_on_auth_error():
    fm = FeedManager(_cfg())
    fm.observe_failure("sip", NS, kind="auth")
    d = fm.evaluate(NS)
    assert d.active_feed == "iex"
    assert d.reason == "auth"


def test_staleness_only_fails_when_market_active():
    fm = FeedManager(_cfg(stale_seconds=10.0))
    fm.observe_event("sip", NS)  # last event at t=1s
    t = NS + 60 * NS  # 60s later -> very stale
    # Market closed: staleness must NOT trigger failover.
    d_closed = fm.evaluate(t, market_active=False)
    assert d_closed.should_switch is False
    assert d_closed.active_feed == "sip"
    # Market open: staleness triggers failover.
    d_open = fm.evaluate(t, market_active=True)
    assert d_open.should_switch is True
    assert d_open.active_feed == "iex"
    assert d_open.reason == "stale_data"


def test_recovery_requires_window_and_cooldown():
    fm = FeedManager(_cfg())
    t = 0
    # Fail over to IEX.
    for _ in range(3):
        t += NS
        fm.observe_failure("sip", t, kind="disconnect")
    assert fm.evaluate(t).active_feed == "iex"
    switch_ns = t
    # SIP probe produces fresh data starting now, sustained past recovery window.
    fm.probe_primary_event(t)
    for _ in range(30):
        t += 5 * NS
        fm.probe_primary_event(t)
    # Recovery window satisfied but cooldown (300s) not yet elapsed -> stay IEX.
    d = fm.evaluate(t, market_active=True)
    assert d.should_switch is False
    assert d.active_feed == "iex"
    assert fm.state == FeedState.RECOVERING
    # Advance beyond cooldown.
    t = switch_ns + 320 * NS
    fm.probe_primary_event(t)
    d2 = fm.evaluate(t, market_active=True)
    assert d2.should_switch is True
    assert d2.active_feed == "sip"
    assert d2.reason == "sip_recovered"


def test_failback_disabled_keeps_iex():
    fm = FeedManager(_cfg(auto_failback=False))
    t = 0
    for _ in range(3):
        t += NS
        fm.observe_failure("sip", t, kind="disconnect")
    fm.evaluate(t)
    # Even with SIP healthy, auto_failback disabled keeps us on IEX.
    t += 1000 * NS
    fm.probe_primary_event(t)
    d = fm.evaluate(t)
    assert d.active_feed == "iex"
    assert d.should_switch is False


def test_iex_subscription_plan_priority_and_cap():
    fm = FeedManager(_cfg(iex_max_symbols=6))
    plan = fm.plan_fallback_subscriptions(
        held=["AAPL", "MSFT"],
        pending=["TSLA"],
        references=["DIA", "IWM"],
        baseline=["XLF", "XLV", "XLE"],
        opportunities=["NVDA"],
    )
    assert plan[:2] == ["AAPL", "MSFT"]  # held first
    assert "TSLA" in plan  # pending
    assert "SPY" in plan and "QQQ" in plan  # mandatory refs injected
    assert len(plan) == 6  # capped


def test_iex_plan_dedupes_and_uppercases():
    fm = FeedManager(_cfg(iex_max_symbols=30))
    plan = fm.plan_fallback_subscriptions(
        held=["aapl"], pending=["AAPL"], references=[], baseline=["spy"],
        opportunities=[],
    )
    assert plan.count("AAPL") == 1
    assert plan.count("SPY") == 1


def test_transitions_are_recorded():
    fm = FeedManager(_cfg())
    t = 0
    for _ in range(3):
        t += NS
        fm.observe_failure("sip", t, kind="disconnect")
    fm.evaluate(t)
    assert len(fm.transitions) == 1
    tr = fm.transitions[0]
    assert tr.from_feed == "sip"
    assert tr.to_feed == "iex"
    row = tr.as_row()
    assert row["from_feed"] == "sip"
    assert row["feed_transition_id"]
