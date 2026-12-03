"""Convergence §6 — feed-aware subscription capacity + prioritization."""

from __future__ import annotations

import pytest

from cengine.subscription_capacity import (
    SubscriptionRequest,
    SubscriptionTier,
    feed_capacity,
    plan_subscriptions,
)


def _r(sym, tier):
    return SubscriptionRequest(sym, tier)


def test_feed_capacity_preserves_iex_30_and_sip_larger():
    assert feed_capacity("iex") == 30
    assert feed_capacity("sip") == 250
    assert feed_capacity("boats") == 30  # conservative/unverified
    assert feed_capacity("unknown") == 30  # conservative default


def test_priority_order_admits_highest_first():
    reqs = [
        _r("DISC", SubscriptionTier.DISCOVERED),
        _r("POS", SubscriptionTier.POSITION_OR_EXIT),
        _r("PIN", SubscriptionTier.PINNED),
        _r("WORK", SubscriptionTier.WORKING_ORDER),
        _r("CAND", SubscriptionTier.ACTIVE_CANDIDATE),
    ]
    plan = plan_subscriptions(reqs, capacity=5)
    assert plan.admitted == ("POS", "WORK", "PIN", "CAND", "DISC")
    assert plan.overflow is False


def test_risk_monitored_never_evicted_even_over_capacity():
    reqs = [
        _r("POS1", SubscriptionTier.POSITION_OR_EXIT),
        _r("POS2", SubscriptionTier.POSITION_OR_EXIT),
        _r("WORK1", SubscriptionTier.WORKING_ORDER),
        _r("CAND1", SubscriptionTier.ACTIVE_CANDIDATE),
    ]
    plan = plan_subscriptions(reqs, capacity=2)  # only 2 slots, 3 risk-monitored
    # all 3 risk-monitored admitted despite capacity=2 (never evicted)
    assert set(plan.admitted) == {"POS1", "POS2", "WORK1"}
    assert plan.mandatory_overflow is True       # fail-closed signal for new entries
    assert plan.overflow is True
    assert "CAND1" in plan.deferred              # optional candidate deferred


def test_optional_deferred_when_over_capacity():
    reqs = [
        _r("POS", SubscriptionTier.POSITION_OR_EXIT),
        _r("CAND1", SubscriptionTier.ACTIVE_CANDIDATE),
        _r("CAND2", SubscriptionTier.ACTIVE_CANDIDATE),
        _r("DISC", SubscriptionTier.DISCOVERED),
    ]
    plan = plan_subscriptions(reqs, capacity=2)
    assert plan.admitted == ("POS", "CAND1")     # 1 mandatory + 1 optional
    assert plan.mandatory_overflow is False
    assert plan.overflow is True
    assert set(plan.deferred) == {"CAND2", "DISC"}


def test_dedup_keeps_highest_priority_tier():
    reqs = [
        _r("QQQ", SubscriptionTier.DISCOVERED),
        _r("QQQ", SubscriptionTier.POSITION_OR_EXIT),  # same symbol, higher priority
    ]
    plan = plan_subscriptions(reqs, capacity=5)
    assert plan.admitted == ("QQQ",)
    assert len(plan.admitted) == 1  # not double-counted


def test_capacity_must_be_positive():
    with pytest.raises(ValueError):
        plan_subscriptions([], capacity=0)
