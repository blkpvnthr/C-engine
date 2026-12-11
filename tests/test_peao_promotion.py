"""PEAO-M7 promotion/rollback controller (directive §10).

Ties the M2 registry to the lifecycle state machine with per-account, durable stage tracking.
Live promotion needs explicit approval; rollback is always legal; accounts are isolated and the
state survives restart. Uses a real temp dir (no mocks).
"""

from __future__ import annotations

import pytest

from cengine.peao.lifecycle import PolicyStage, PromotionError, is_live
from cengine.peao.policy import (
    EquityConditionedPolicy, MandatoryConstraints, PolicyCoefficients,
)
from cengine.peao.policy_registry import PolicyRegistry
from cengine.peao.promotion import PolicyLifecycleController


def _policy(account_id: str) -> EquityConditionedPolicy:
    return EquityConditionedPolicy(account_id, 0, 123, PolicyCoefficients(), MandatoryConstraints())


def _controller(tmp_path):
    reg = PolicyRegistry(root=tmp_path)
    return PolicyLifecycleController(registry=reg, root=tmp_path), reg


def test_registered_policy_starts_as_candidate(tmp_path) -> None:
    ctrl, reg = _controller(tmp_path)
    reg.register(_policy("account01"))
    assert ctrl.current_stage("account01") is PolicyStage.CANDIDATE


def test_legal_advance_updates_stage(tmp_path) -> None:
    ctrl, reg = _controller(tmp_path)
    reg.register(_policy("account01"))
    ctrl.advance("account01", PolicyStage.VALIDATED)
    ctrl.advance("account01", PolicyStage.SHADOW)
    assert ctrl.current_stage("account01") is PolicyStage.SHADOW


def test_illegal_advance_raises_and_does_not_mutate(tmp_path) -> None:
    ctrl, reg = _controller(tmp_path)
    reg.register(_policy("account01"))
    with pytest.raises(PromotionError):
        ctrl.advance("account01", PolicyStage.ACTIVE)  # CANDIDATE -> ACTIVE illegal
    assert ctrl.current_stage("account01") is PolicyStage.CANDIDATE


def test_live_promotion_requires_approval(tmp_path) -> None:
    ctrl, reg = _controller(tmp_path)
    reg.register(_policy("account01"))
    for stage in (PolicyStage.VALIDATED, PolicyStage.SHADOW, PolicyStage.PAPER_CERTIFIED,
                  PolicyStage.PROMOTION_ELIGIBLE):
        ctrl.advance("account01", stage)
    with pytest.raises(PromotionError):
        ctrl.advance("account01", PolicyStage.ACTIVE)            # no approval
    ctrl.advance("account01", PolicyStage.ACTIVE, approved=True)  # explicit approval
    assert is_live(ctrl.current_stage("account01")) is True


def test_rollback_is_always_legal_and_records_reason(tmp_path) -> None:
    ctrl, reg = _controller(tmp_path)
    reg.register(_policy("account01"))
    ctrl.advance("account01", PolicyStage.VALIDATED)
    ctrl.advance("account01", PolicyStage.SHADOW)
    ctrl.rollback("account01", reason="validated_degradation")
    assert ctrl.current_stage("account01") is PolicyStage.ROLLED_BACK
    assert any("validated_degradation" in e["reason"] for e in ctrl.log("account01"))


def test_accounts_are_isolated(tmp_path) -> None:
    ctrl, reg = _controller(tmp_path)
    reg.register(_policy("account01"))
    reg.register(_policy("account02"))
    ctrl.advance("account01", PolicyStage.VALIDATED)
    assert ctrl.current_stage("account01") is PolicyStage.VALIDATED
    assert ctrl.current_stage("account02") is PolicyStage.CANDIDATE


def test_durable_across_restart(tmp_path) -> None:
    ctrl, reg = _controller(tmp_path)
    reg.register(_policy("account01"))
    ctrl.advance("account01", PolicyStage.VALIDATED)
    ctrl.advance("account01", PolicyStage.SHADOW)
    ctrl2 = PolicyLifecycleController(registry=PolicyRegistry(root=tmp_path), root=tmp_path)
    assert ctrl2.current_stage("account01") is PolicyStage.SHADOW
