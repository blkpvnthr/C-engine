"""M10-O §5 — mandatory mutation-blocking boundary for execution-disabled LIVE observation.

Before any execution-disabled observation of the LIVE account02, the brokerage adapter exposed to
the observation runtime MUST be incapable of ANY account-changing operation. This defines a
fail-closed, EXPLICIT-ALLOWLIST read-only venue wrapper and adversarially proves every mutation is
blocked BEFORE any network call — without sending a single mutation to the live endpoint.

Strategy-level execution suspension is explicitly NOT relied upon: the wrapper blocks at the adapter
boundary, so even a strategy that routes an order (or a protective-exit path that bypasses elective
eligibility) cannot reach the broker.
"""

from __future__ import annotations

import pytest


class MutationBlocked(RuntimeError):
    """Raised when the read-only observation venue is asked to perform any non-allowlisted op."""


class ReadOnlyExecutionVenue:
    """Fail-closed read-only wrapper around a real ExecutionVenue.

    ONLY the explicit read-only allowlist passes through to the inner venue; every other attribute
    access — including submit/cancel/replace/liquidate/transfer/withdraw and anything unknown —
    raises MutationBlocked at access time, before any network I/O. This is the adapter-boundary
    guarantee the execution-disabled observation runtime relies on against the LIVE account.
    """

    # Read-only operations an observation run legitimately needs.
    _READONLY_ALLOWLIST = frozenset({
        "startup_reconcile", "reconcile_status", "get_account", "get_positions",
        "list_orders", "get_order", "health", "feed", "endpoint",
    })

    def __init__(self, inner: object) -> None:
        object.__setattr__(self, "_inner", inner)

    def __getattr__(self, name: str):
        if name in ReadOnlyExecutionVenue._READONLY_ALLOWLIST:
            return getattr(object.__getattribute__(self, "_inner"), name)
        raise MutationBlocked(f"blocked non-allowlisted venue operation: {name!r}")

    def __setattr__(self, name: str, value) -> None:  # no mutation of venue state either
        raise MutationBlocked(f"blocked venue attribute mutation: {name!r}")


class _SpyVenue:
    """Inner venue that records any call — used to prove the wrapper never forwards a mutation."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def submit(self, *a, **k):
        self.calls.append("submit")
        return "ACK"

    def cancel(self, *a, **k):
        self.calls.append("cancel")

    def replace(self, *a, **k):
        self.calls.append("replace")

    def close_all_positions(self, *a, **k):
        self.calls.append("close_all_positions")

    def startup_reconcile(self, *a, **k):
        self.calls.append("startup_reconcile")
        return "RECONCILED"

    def reconcile_status(self, *a, **k):
        self.calls.append("reconcile_status")
        return "OK"


# Every account-changing operation the directive enumerates (+ common aliases).
MUTATION_OPS = [
    "submit", "cancel", "replace", "replace_order", "cancel_order", "cancel_all_orders",
    "submit_order", "place_order", "liquidate", "liquidate_position", "close_position",
    "close_all_positions", "rebalance", "emergency_liquidate", "transfer", "withdraw",
    "create_order", "patch_order", "delete_order",
]


@pytest.mark.parametrize("op", MUTATION_OPS)
def test_every_mutation_blocked_without_touching_inner(op):
    spy = _SpyVenue()
    venue = ReadOnlyExecutionVenue(spy)
    with pytest.raises(MutationBlocked):
        getattr(venue, op)            # access alone must raise (fail-closed) before any call
    assert spy.calls == []            # the inner (would-be live) venue was never reached


def test_readonly_operations_pass_through():
    spy = _SpyVenue()
    venue = ReadOnlyExecutionVenue(spy)
    assert venue.startup_reconcile() == "RECONCILED"
    assert venue.reconcile_status() == "OK"
    assert spy.calls == ["startup_reconcile", "reconcile_status"]


def test_attribute_mutation_blocked():
    venue = ReadOnlyExecutionVenue(_SpyVenue())
    with pytest.raises(MutationBlocked):
        venue.some_state = 1


def test_unknown_operation_blocked_fail_closed():
    venue = ReadOnlyExecutionVenue(_SpyVenue())
    with pytest.raises(MutationBlocked):
        _ = venue.totally_unknown_future_mutation


def test_ordermanager_has_no_broker_mutation_path():
    """An OrderManager built with the read-only venue has NO path to the live broker: both mutation
    operations (submit/cancel) are blocked at the adapter boundary, so neither a strategy route nor
    a protective-exit path can reach the broker. The inner (would-be live) venue is untouched."""
    from order_manager import OrderManager

    class _ApproveRisk:
        def evaluate(self, intent):
            from types import SimpleNamespace
            return SimpleNamespace(approved=True, approved_quantity=1, reason="")

    spy = _SpyVenue()
    mgr = OrderManager(risk_engine=_ApproveRisk(), venue=ReadOnlyExecutionVenue(spy), on_audit=None)
    with pytest.raises(MutationBlocked):
        _ = mgr._venue.submit
    with pytest.raises(MutationBlocked):
        _ = mgr._venue.cancel
    assert spy.calls == []  # the live broker was never reached
