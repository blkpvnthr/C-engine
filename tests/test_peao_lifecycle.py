"""PEAO-M7 policy lifecycle state machine (directive §10).

Mirrors the discipline of ``cengine/learning/registry/maturity.py``: a strict whitelisted
transition graph, live activation gated behind explicit operator approval, and rollback always
legal as a safety sink. The autonomous loop can never reach ACTIVE on its own.
"""

from __future__ import annotations

import pytest

from cengine.peao.lifecycle import (
    PolicyStage,
    PromotionError,
    can_transition,
    check_transition,
    is_live,
)


def test_legal_forward_transition() -> None:
    assert can_transition(PolicyStage.CANDIDATE, PolicyStage.VALIDATED) is True
    assert can_transition(PolicyStage.SHADOW, PolicyStage.PAPER_CERTIFIED) is True


def test_illegal_skip_transition_is_rejected() -> None:
    assert can_transition(PolicyStage.CANDIDATE, PolicyStage.ACTIVE) is False
    with pytest.raises(PromotionError):
        check_transition(PolicyStage.CANDIDATE, PolicyStage.ACTIVE, approved=True)


def test_live_activation_requires_explicit_approval() -> None:
    # PROMOTION_ELIGIBLE -> ACTIVE is the single live-authority edge; never automatic.
    with pytest.raises(PromotionError):
        check_transition(PolicyStage.PROMOTION_ELIGIBLE, PolicyStage.ACTIVE, approved=False)
    # With explicit approval it is allowed.
    check_transition(PolicyStage.PROMOTION_ELIGIBLE, PolicyStage.ACTIVE, approved=True)


def test_rollback_is_always_legal_without_approval() -> None:
    for frm in (PolicyStage.ACTIVE, PolicyStage.MONITORED, PolicyStage.SHADOW,
                PolicyStage.PAPER_CERTIFIED):
        assert can_transition(frm, PolicyStage.ROLLED_BACK) is True
        # rollback never needs approval
        check_transition(frm, PolicyStage.ROLLED_BACK, approved=False)


def test_terminal_states_have_no_exits() -> None:
    for frm in (PolicyStage.RETIRED, PolicyStage.REJECTED):
        assert can_transition(frm, PolicyStage.SHADOW) is False


def test_is_live_only_for_active() -> None:
    assert is_live(PolicyStage.ACTIVE) is True
    for stage in (PolicyStage.SHADOW, PolicyStage.PAPER_CERTIFIED,
                  PolicyStage.PROMOTION_ELIGIBLE, PolicyStage.MONITORED):
        assert is_live(stage) is False


def test_autonomous_ceiling_is_shadow_without_approval() -> None:
    # Everything the autonomous loop can do without approval stays at or below SHADOW/paper;
    # it can reach SHADOW and PAPER_CERTIFIED but not ACTIVE.
    assert can_transition(PolicyStage.VALIDATED, PolicyStage.SHADOW) is True
    with pytest.raises(PromotionError):
        check_transition(PolicyStage.PROMOTION_ELIGIBLE, PolicyStage.ACTIVE, approved=False)
