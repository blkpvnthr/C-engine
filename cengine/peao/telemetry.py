"""PEAO dashboard telemetry assembler (PEAO-M10, directive §13).

Builds the account-scoped **Portfolio Equity Optimizer** panel payload from genuine PEAO
artifacts (the M1 attribution report, the M2 active policy, the M4 optimization result, the M7
lifecycle stage). Every field carries an explicit availability status and **missing data is
``unavailable`` or ``insufficient_evidence`` — never a synthetic production metric** (directive
§13: "Missing data must display as unavailable, pending, or insufficient evidence.").

This is a pure read-only assembler over already-computed inputs. The actual GLACIAL gateway route
and React panel that consume this payload live on the gateway/frontend worktree branches (not
``main``); this module defines and produces the contract they render. See
``docs/peao/m10_glacial_dashboard.md``.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from cengine.peao.attribution import AccountAttributionReport, AttributionStatus
from cengine.peao.policy import EquityConditionedPolicy

PEAO_PANEL_CONTRACT_VERSION = "peao-panel-1.0.0"


def _field(status: str, value: Any) -> Dict[str, Any]:
    return {"status": status, "value": value}


def _from_attr(attr: Optional[AccountAttributionReport], value_fn) -> Dict[str, Any]:
    """OK with the value when attribution has data, else insufficient_evidence (value None)."""
    if attr is None:
        return _field("unavailable", None)
    if not attr.data_available or attr.status is AttributionStatus.INSUFFICIENT_DATA:
        return _field("insufficient_evidence", None)
    value = value_fn(attr)
    return _field("ok", value) if value is not None else _field("insufficient_evidence", None)


def build_peao_panel(
    *,
    account_id: str,
    attribution: Optional[AccountAttributionReport] = None,
    active_policy: Optional[EquityConditionedPolicy] = None,
    lifecycle_stage: Optional[str] = None,
    optimization: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Assemble the account-scoped PEAO dashboard panel payload (genuine telemetry only)."""

    def _twr(a: AccountAttributionReport):
        # Prefer a full-window TWR; else the trustworthy flow-free sub-window (M1).
        if a.time_weighted_return is not None:
            return a.time_weighted_return
        return a.trustworthy_window_return

    panel: Dict[str, Any] = {
        "contract_version": PEAO_PANEL_CONTRACT_VERSION,
        "account_id": account_id,
        "current_equity": _from_attr(attribution, lambda a: a.end_equity),
        "time_weighted_return": _from_attr(attribution, _twr),
        "capital_utilization": _from_attr(attribution, lambda a: a.capital_utilization_mean),
        "max_drawdown": _from_attr(attribution, lambda a: a.max_drawdown),
        "execution_fill_rate": _from_attr(attribution, lambda a: a.fill_rate),
        "observations": _field(
            "ok" if attribution else "unavailable",
            attribution.observations if attribution else None,
        ),
    }

    # Active policy (M2)
    if active_policy is not None:
        panel["active_policy_version"] = _field("ok", active_policy.version)
        resolved = (
            active_policy.resolve(attribution.end_equity)
            if attribution and attribution.end_equity
            else None
        )
        panel["resolved_policy"] = (
            _field("ok", {
                "max_position_weight": resolved.max_position_weight,
                "max_concurrent_positions": resolved.max_concurrent_positions,
                "target_capital_utilization": resolved.target_capital_utilization,
            })
            if resolved is not None
            else _field("insufficient_evidence", None)
        )
    else:
        panel["active_policy_version"] = _field("unavailable", None)
        panel["resolved_policy"] = _field("unavailable", None)

    # Lifecycle stage (M7)
    panel["lifecycle_stage"] = (
        _field("ok", lifecycle_stage) if lifecycle_stage else _field("unavailable", None)
    )

    # Optimization result (M4)
    panel["optimization_status"] = (
        _field("ok", optimization) if optimization else _field("pending", None)
    )

    panel["data_label"] = "genuine_backend_telemetry_only"
    return panel
