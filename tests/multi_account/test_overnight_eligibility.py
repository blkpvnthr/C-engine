"""M10 Stage 7 — overnight + composable execution-eligibility gates (directive §7).

Extends (does not replace) SessionAwareEligibility: additional elective-entry gates
apply after the base session/ordering gate; exits are NEVER gated; BOATS connectivity
never auto-enables overnight execution; the native RiskEngine remains authoritative
(eligibility gates BEFORE risk). All pure, via injected predicates.
"""

from __future__ import annotations

from cengine.execution_eligibility import (
    SessionAwareEligibility,
    account_overnight_risk_check,
    data_freshness_check,
    feed_provenance_check,
    indicator_readiness_check,
    liquidity_spread_check,
    order_constraints_check,
    overnight_execution_check,
)


class _Side:
    def __init__(self, v):
        self.value = v


LONG = _Side("long")
EXIT_LONG = _Side("exit_long")


def _elig(extra, *, ordering=True, session_open=True):
    return SessionAwareEligibility(
        ordering_enabled_fn=lambda: ordering,
        equity_session_open_fn=lambda ns: session_open,
        extra_checks=tuple(extra),
    )


def test_base_behavior_unchanged_without_extra_checks():
    e = _elig(())
    assert e.evaluate(symbol="QQQ", side=LONG, now_ns=1).allowed is True
    assert e.evaluate(symbol="QQQ", side=LONG, now_ns=1, ).reason == ""


def test_exits_bypass_all_extra_checks():
    # An extra check that always blocks must NOT affect a risk-reducing close.
    always_block = lambda s, side, ns: "blocked"  # noqa: E731
    e = _elig([always_block])
    assert e.evaluate(symbol="QQQ", side=EXIT_LONG, now_ns=1).allowed is True


def test_overnight_check_inert_outside_overnight():
    chk = overnight_execution_check(
        is_overnight_fn=lambda ns: False,
        overnight_authorized_fn=lambda: False,
    )
    e = _elig([chk])
    assert e.evaluate(symbol="QQQ", side=LONG, now_ns=1).allowed is True


def test_overnight_blocks_without_authorization():
    # BOATS connectivity does NOT authorize overnight execution.
    chk = overnight_execution_check(
        is_overnight_fn=lambda ns: True,
        overnight_authorized_fn=lambda: False,
    )
    d = _elig([chk]).evaluate(symbol="QQQ", side=LONG, now_ns=1)
    assert d.allowed is False
    assert d.reason == "overnight_execution_not_authorized"


def test_overnight_blocks_ineligible_asset_even_if_authorized():
    chk = overnight_execution_check(
        is_overnight_fn=lambda ns: True,
        overnight_authorized_fn=lambda: True,
        overnight_asset_eligible_fn=lambda sym: sym == "SPY",
    )
    e = _elig([chk])
    assert e.evaluate(symbol="QQQ", side=LONG, now_ns=1).reason == "overnight_asset_ineligible"
    assert e.evaluate(symbol="SPY", side=LONG, now_ns=1).allowed is True


def test_freshness_provenance_indicator_liquidity_gates():
    checks = [
        data_freshness_check(fresh_fn=lambda s, ns: s != "STALE"),
        feed_provenance_check(provenance_ok_fn=lambda s: s != "BADFEED"),
        indicator_readiness_check(ready_fn=lambda s: s != "COLD"),
        liquidity_spread_check(acceptable_fn=lambda s: s != "WIDE"),
    ]
    e = _elig(checks)
    assert e.evaluate(symbol="QQQ", side=LONG, now_ns=1).allowed is True
    assert e.evaluate(symbol="STALE", side=LONG, now_ns=1).reason == "stale_market_data"
    assert e.evaluate(symbol="BADFEED", side=LONG, now_ns=1).reason == "invalid_feed_provenance"
    assert e.evaluate(symbol="COLD", side=LONG, now_ns=1).reason == "indicators_not_ready"
    assert e.evaluate(symbol="WIDE", side=LONG, now_ns=1).reason == (
        "liquidity_or_spread_unacceptable")


def test_order_constraints_and_overnight_risk_gates():
    oc = order_constraints_check(
        constraint_reason_fn=lambda s, side, ns: (
            "unsupported_order_type" if s == "NOTYPE" else ""))
    risk = account_overnight_risk_check(within_limits_fn=lambda s, side: s != "OVERLIMIT")
    e = _elig([oc, risk])
    assert e.evaluate(symbol="QQQ", side=LONG, now_ns=1).allowed is True
    assert e.evaluate(symbol="NOTYPE", side=LONG, now_ns=1).reason == "unsupported_order_type"
    assert e.evaluate(symbol="OVERLIMIT", side=LONG, now_ns=1).reason == "overnight_risk_limit"


def test_extra_checks_apply_to_crypto_entries():
    # crypto is 24/7 at the session layer but still subject to the M10 gates.
    stale = data_freshness_check(fresh_fn=lambda s, ns: False)
    e = SessionAwareEligibility(
        ordering_enabled_fn=lambda: True,
        equity_session_open_fn=lambda ns: True,
        extra_checks=(stale,),
    )
    d = e.evaluate(symbol="BTC/USD", side=LONG, now_ns=1)
    assert d.allowed is False and d.reason == "stale_market_data"


def test_checks_run_in_order_first_failure_wins():
    first = lambda s, side, ns: "first_reason"  # noqa: E731
    second = lambda s, side, ns: "second_reason"  # noqa: E731
    d = _elig([first, second]).evaluate(symbol="QQQ", side=LONG, now_ns=1)
    assert d.reason == "first_reason"


def test_ordering_disabled_short_circuits_before_extra_checks():
    # If ordering is disabled, the base gate blocks first (extra checks never run).
    called = []
    spy = lambda s, side, ns: (called.append(1), "x")[1]  # noqa: E731
    d = _elig([spy], ordering=False).evaluate(symbol="QQQ", side=LONG, now_ns=1)
    assert d.reason == "ordering_disabled"
    assert called == []
