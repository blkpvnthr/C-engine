"""PEAO policy lifecycle state machine (PEAO-M7, directive §10).

A strict, whitelisted transition graph for an equity-conditioned policy, mirroring
``cengine/learning/registry/maturity.py``. Live financial authority (``ACTIVE``) is reachable
only across the single approval-gated edge ``PROMOTION_ELIGIBLE -> ACTIVE`` and never
automatically; rollback is a safety sink that is always legal from any non-terminal state.

The directive's process steps (OBSERVE -> ATTRIBUTE -> GENERATE -> OPTIMIZE -> VALIDATE) are the
*pipeline that produces a CANDIDATE*; this module governs the candidate's *maturity* from there:

    CANDIDATE -> VALIDATED -> SHADOW -> PAPER_CERTIFIED -> PROMOTION_ELIGIBLE -> ACTIVE -> MONITORED
    safety sinks (from any non-terminal): DEGRADED · ROLLED_BACK · (RETIRED / REJECTED terminal)
"""

from __future__ import annotations

import enum
from typing import Dict, Set, Tuple


class PolicyStage(enum.Enum):
    CANDIDATE = "candidate"
    VALIDATED = "validated"
    SHADOW = "shadow"
    PAPER_CERTIFIED = "paper_certified"
    PROMOTION_ELIGIBLE = "promotion_eligible"
    ACTIVE = "active"
    MONITORED = "monitored"
    DEGRADED = "degraded"
    ROLLED_BACK = "rolled_back"
    REJECTED = "rejected"   # terminal
    RETIRED = "retired"     # terminal


class PromotionError(RuntimeError):
    """Raised on an illegal transition or a live promotion attempted without approval."""


_LEGAL: Dict[PolicyStage, Set[PolicyStage]] = {
    PolicyStage.CANDIDATE: {PolicyStage.VALIDATED, PolicyStage.REJECTED},
    PolicyStage.VALIDATED: {PolicyStage.SHADOW, PolicyStage.REJECTED},
    PolicyStage.SHADOW: {PolicyStage.PAPER_CERTIFIED, PolicyStage.DEGRADED,
                         PolicyStage.ROLLED_BACK, PolicyStage.RETIRED},
    PolicyStage.PAPER_CERTIFIED: {PolicyStage.PROMOTION_ELIGIBLE, PolicyStage.DEGRADED,
                                  PolicyStage.ROLLED_BACK, PolicyStage.RETIRED},
    PolicyStage.PROMOTION_ELIGIBLE: {PolicyStage.ACTIVE, PolicyStage.DEGRADED,
                                     PolicyStage.ROLLED_BACK, PolicyStage.RETIRED},
    PolicyStage.ACTIVE: {PolicyStage.MONITORED, PolicyStage.DEGRADED,
                         PolicyStage.ROLLED_BACK, PolicyStage.RETIRED},
    PolicyStage.MONITORED: {PolicyStage.ACTIVE, PolicyStage.DEGRADED,
                            PolicyStage.ROLLED_BACK, PolicyStage.RETIRED},
    PolicyStage.DEGRADED: {PolicyStage.SHADOW, PolicyStage.ROLLED_BACK, PolicyStage.RETIRED},
    PolicyStage.ROLLED_BACK: {PolicyStage.SHADOW, PolicyStage.RETIRED},
    PolicyStage.REJECTED: set(),
    PolicyStage.RETIRED: set(),
}

# The only edge that grants live financial authority — requires explicit operator approval.
_APPROVAL_REQUIRED: Set[Tuple[PolicyStage, PolicyStage]] = {
    (PolicyStage.PROMOTION_ELIGIBLE, PolicyStage.ACTIVE),
}

_LIVE: Set[PolicyStage] = {PolicyStage.ACTIVE}


def can_transition(frm: PolicyStage, to: PolicyStage) -> bool:
    """Whether the transition is in the whitelist (approval not considered here)."""
    return to in _LEGAL.get(frm, set())


def check_transition(frm: PolicyStage, to: PolicyStage, *, approved: bool) -> None:
    """Raise :class:`PromotionError` if the transition is illegal, or live without approval."""
    if not can_transition(frm, to):
        raise PromotionError(f"illegal transition {frm.value} -> {to.value}")
    if (frm, to) in _APPROVAL_REQUIRED and not approved:
        raise PromotionError(
            f"live financial authority is never granted automatically: "
            f"{frm.value} -> {to.value} requires explicit operator approval"
        )


def is_live(stage: PolicyStage) -> bool:
    """True only for stages that carry live financial authority."""
    return stage in _LIVE
