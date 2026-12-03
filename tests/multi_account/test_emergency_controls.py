"""G18 — independent per-account emergency controls (convergence §13)."""

from __future__ import annotations

from cengine.emergency_controls import EmergencyControls


class _Side:
    def __init__(self, v):
        self.value = v


LONG = _Side("long")
EXIT_LONG = _Side("exit_long")


def test_default_allows_new_entries():
    e = EmergencyControls(account_id="account02")
    assert e.new_entries_allowed is True
    assert e.eligibility_check()("QQQ", LONG, 1) == ""


def test_suspend_new_entries_blocks_entries_not_exits():
    e = EmergencyControls(account_id="account02")
    e.suspend_new_entries("manual")
    chk = e.eligibility_check()
    assert chk("QQQ", LONG, 1) == "new_entries_suspended"
    assert chk("QQQ", EXIT_LONG, 1) == ""  # protective close never gated
    e.resume_new_entries()
    assert chk("QQQ", LONG, 1) == ""


def test_disable_execution_blocks_entries_preserves_exits():
    e = EmergencyControls(account_id="account02")
    e.disable_execution("kill")
    chk = e.eligibility_check()
    assert e.execution_disabled is True
    assert e.new_entries_allowed is False
    assert chk("QQQ", LONG, 1) == "execution_disabled"
    assert chk("QQQ", EXIT_LONG, 1) == ""  # risk reduction still flows
    e.enable_execution()
    assert chk("QQQ", LONG, 1) == ""


def test_controls_are_account_independent():
    a1 = EmergencyControls(account_id="account01")
    a2 = EmergencyControls(account_id="account02")
    a2.disable_execution("account02 only")
    # disabling account02 must not affect account01
    assert a1.new_entries_allowed is True
    assert a1.eligibility_check()("QQQ", LONG, 1) == ""
    assert a2.eligibility_check()("QQQ", LONG, 1) == "execution_disabled"


def test_status_report():
    e = EmergencyControls(account_id="account02")
    e.suspend_new_entries()
    s = e.status()
    assert s["account_id"] == "account02"
    assert s["new_entries_allowed"] is False
    assert s["execution_disabled"] is False
