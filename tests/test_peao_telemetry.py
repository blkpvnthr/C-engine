"""PEAO-M10 dashboard telemetry assembler (directive §13).

Builds the account-scoped Portfolio Equity Optimizer panel payload from GENUINE PEAO artifacts.
Every field carries an explicit availability status; missing data is ``unavailable`` or
``insufficient_evidence`` and is NEVER filled with a synthetic production metric (directive §13).
Pure assembler over already-computed inputs.
"""

from __future__ import annotations

from cengine.peao.attribution import AccountAttributionReport, AttributionStatus
from cengine.peao.policy import (
    EquityConditionedPolicy, MandatoryConstraints, PolicyCoefficients,
)
from cengine.peao.telemetry import build_peao_panel


def _ok_attr() -> AccountAttributionReport:
    return AccountAttributionReport(
        account_id="account01", status=AttributionStatus.PARTIAL, data_available=True,
        observations=11276, end_equity=10_059.3, peak_equity=10_072.3,
        time_weighted_return=None, trustworthy_window_return=0.00593,
        max_drawdown=-0.00268, capital_utilization_mean=0.0729, fill_rate=0.00101,
    )


def _insufficient_attr() -> AccountAttributionReport:
    return AccountAttributionReport(
        account_id="account02", status=AttributionStatus.INSUFFICIENT_DATA,
        data_available=False, observations=0,
    )


def _policy() -> EquityConditionedPolicy:
    return EquityConditionedPolicy("account01", 3, 0, PolicyCoefficients(), MandatoryConstraints())


def test_panel_surfaces_genuine_account01_telemetry() -> None:
    panel = build_peao_panel(account_id="account01", attribution=_ok_attr(),
                             active_policy=_policy(), lifecycle_stage="shadow")
    assert panel["account_id"] == "account01"
    assert panel["current_equity"]["status"] == "ok"
    assert panel["current_equity"]["value"] == 10_059.3
    assert panel["time_weighted_return"]["status"] == "ok"
    assert panel["time_weighted_return"]["value"] == 0.00593
    assert panel["capital_utilization"]["status"] == "ok"
    assert panel["active_policy_version"]["value"] == 3
    assert panel["lifecycle_stage"]["value"] == "shadow"


def test_insufficient_data_is_never_fabricated() -> None:
    panel = build_peao_panel(account_id="account02", attribution=_insufficient_attr())
    assert panel["current_equity"]["status"] == "insufficient_evidence"
    assert panel["current_equity"]["value"] is None
    assert panel["time_weighted_return"]["status"] == "insufficient_evidence"
    assert panel["capital_utilization"]["status"] == "insufficient_evidence"
    # no synthetic numbers anywhere
    for field in ("current_equity", "time_weighted_return", "capital_utilization", "max_drawdown"):
        assert panel[field]["value"] is None


def test_missing_active_policy_is_unavailable() -> None:
    panel = build_peao_panel(account_id="account02", attribution=_insufficient_attr(),
                             active_policy=None)
    assert panel["active_policy_version"]["status"] == "unavailable"
    assert panel["active_policy_version"]["value"] is None


def test_optimization_status_pending_when_absent() -> None:
    panel = build_peao_panel(account_id="account01", attribution=_ok_attr())
    assert panel["optimization_status"]["status"] in ("unavailable", "pending")


def test_optimization_result_surfaced_when_present() -> None:
    opt = {"selected": "equity_conditioned", "improved_over_baseline": True,
           "note": "challenger beat baseline"}
    panel = build_peao_panel(account_id="account01", attribution=_ok_attr(), optimization=opt)
    assert panel["optimization_status"]["status"] == "ok"
    assert panel["optimization_status"]["value"]["selected"] == "equity_conditioned"
