"""Stage 6f — fail-closed feed-transition state machine (convergence §4)."""

from __future__ import annotations

from cengine.feed_transition import FeedTransitionCoordinator, TransitionState


class _Harness:
    """Records lifecycle calls; each step can be forced to fail."""

    def __init__(self, fail_at=None):
        self.fail_at = fail_at
        self.calls = []
        self.suspended = []
        self.resumed = []

    def _step(self, name):
        def fn(*a):
            self.calls.append(name)
            return name != self.fail_at
        return fn

    def coordinator(self):
        return FeedTransitionCoordinator(
            connect_fn=lambda feed, gen: (self.calls.append(f"connect:{gen}"),
                                          "connect" != self.fail_at)[1],
            authenticate_fn=self._step("authenticate"),
            subscribe_fn=self._step("subscribe"),
            verify_fresh_fn=self._step("verify"),
            reconcile_fn=self._step("reconcile"),
            indicator_ready_fn=self._step("indicator"),
            on_suspend=lambda r: self.suspended.append(r),
            on_resume=lambda f: self.resumed.append(f),
        )


def test_starts_suspended_failclosed():
    c = _Harness().coordinator()
    assert c.state == TransitionState.SUSPENDED
    assert c.execution_ready is False


def test_successful_transition_resumes_execution():
    h = _Harness()
    c = h.coordinator()
    res = c.transition_to("boats")
    assert res.ok is True
    assert c.state == TransitionState.STEADY
    assert c.execution_ready is True
    assert c.current_feed == "boats"
    assert c.generation == 1
    assert h.resumed == ["boats"]
    # lifecycle order: suspend -> connect -> auth -> subscribe -> verify -> reconcile -> indicator
    assert h.calls == ["connect:1", "authenticate", "subscribe", "verify", "reconcile", "indicator"]


def test_each_step_failure_is_fail_closed():
    for step, expected_state, _reason in [
        ("connect", TransitionState.FAILED, "connect_failed"),
        ("authenticate", TransitionState.FAILED, "authenticate_failed"),
        ("subscribe", TransitionState.FAILED, "subscribe_failed"),
        ("verify", TransitionState.SUSPENDED, "no_fresh_observations"),
        ("reconcile", TransitionState.SUSPENDED, "historical_reconcile_incomplete"),
        ("indicator", TransitionState.SUSPENDED, "indicators_not_ready"),
    ]:
        h = _Harness(fail_at=step)
        c = h.coordinator()
        res = c.transition_to("boats")
        assert res.ok is False
        assert c.state == expected_state
        assert c.execution_ready is False
        assert h.resumed == []  # never resumes on failure


def test_generation_only_commits_after_subscribe():
    # connect/auth/subscribe failures must NOT advance the committed generation.
    for step in ("connect", "authenticate", "subscribe"):
        c = _Harness(fail_at=step).coordinator()
        c.transition_to("boats")
        assert c.generation == 0
        assert c.current_feed is None


def test_stale_connection_events_rejected_after_switch():
    c = _Harness().coordinator()
    c.transition_to("sip")       # generation 1
    assert c.accept_event(1) is True
    c.transition_to("boats")     # generation 2
    assert c.accept_event(2) is True
    assert c.accept_event(1) is False  # obsolete sip-connection events rejected


def test_verify_failure_suspends_not_resumes_on_new_generation():
    # Even though connect/auth/subscribe succeeded (generation committed), a stale/empty
    # feed (verify fail) must NOT resume execution.
    h = _Harness(fail_at="verify")
    c = h.coordinator()
    c.transition_to("boats")
    assert c.generation == 1 and c.current_feed == "boats"  # committed
    assert c.state == TransitionState.SUSPENDED             # but execution suspended
    assert c.execution_ready is False


def test_external_suspend():
    h = _Harness()
    c = h.coordinator()
    c.transition_to("sip")
    assert c.execution_ready is True
    c.suspend("feed_health_lost")
    assert c.state == TransitionState.SUSPENDED
    assert c.execution_ready is False
    assert "feed_health_lost" in h.suspended
