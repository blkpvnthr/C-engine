"""Profit-funded adaptive position management (PF program).

STRICTLY ADDITIVE, DEFAULT-OFF, SHADOW-SAFE. Nothing in this package submits orders, mutates a live
order path, or bypasses the native C++ RiskEngine. PF1 provides :class:`PositionLedger` — the
canonical, deterministic, exact-integer per-lifecycle theoretical-average accounting foundation that
later milestones (state machine, sizing, harvesting, reloading, Bayesian, RL, ATLAS) build upon.

See ``docs/profit_funded/PF1_ACCOUNTING_DESIGN.md``.
"""
from __future__ import annotations

from .counterfactual import (
    ActionType,
    CounterfactualEvaluator,
    CounterfactualResult,
    DecisionContext,
    ProposedAction,
    ScenarioMetrics,
)
from .events import (
    LIFECYCLE_SIGNALS,
    MONEY_SCALE,
    Dividend,
    Fill,
    LifecycleSignal,
    ResolveQuarantine,
    Split,
    UnsupportedCorporateAction,
)
from .ledger import (
    AccountingInvariantViolation,
    ConflictingDuplicateEvent,
    CorporateActionError,
    LedgerError,
    LifecycleClosed,
    NonMonotonicSequence,
    OversellError,
    PositionLedger,
    QuarantinedLedger,
    ReconciliationResult,
)
from .lifecycle_state import (
    IllegalTransition,
    LifecycleState,
    PositionLifecycle,
    Transition,
)
from .management import (
    HarvestingPolicy,
    ManagementRecommendation,
    ProfitProtectionPolicy,
    ReloadingPolicy,
    ScalingPolicy,
)

PF_VERSION = "pf7"

__all__ = [
    "MONEY_SCALE",
    "LIFECYCLE_SIGNALS",
    "Fill",
    "Split",
    "Dividend",
    "UnsupportedCorporateAction",
    "ResolveQuarantine",
    "LifecycleSignal",
    "PositionLedger",
    "ReconciliationResult",
    "PositionLifecycle",
    "LifecycleState",
    "Transition",
    "IllegalTransition",
    "CounterfactualEvaluator",
    "CounterfactualResult",
    "DecisionContext",
    "ProposedAction",
    "ActionType",
    "ScenarioMetrics",
    "ScalingPolicy",
    "HarvestingPolicy",
    "ReloadingPolicy",
    "ProfitProtectionPolicy",
    "ManagementRecommendation",
    "LedgerError",
    "OversellError",
    "LifecycleClosed",
    "ConflictingDuplicateEvent",
    "NonMonotonicSequence",
    "AccountingInvariantViolation",
    "CorporateActionError",
    "QuarantinedLedger",
    "PF_VERSION",
]
