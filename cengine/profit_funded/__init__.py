"""Profit-funded adaptive position management (PF program).

STRICTLY ADDITIVE, DEFAULT-OFF, SHADOW-SAFE. Nothing in this package submits orders, mutates a live
order path, or bypasses the native C++ RiskEngine. PF1 provides :class:`PositionLedger` — the
canonical, deterministic, exact-integer per-lifecycle theoretical-average accounting foundation that
later milestones (state machine, sizing, harvesting, reloading, Bayesian, RL, ATLAS) build upon.

See ``docs/profit_funded/PF1_ACCOUNTING_DESIGN.md``.
"""
from __future__ import annotations

from .bayesian import (
    BayesianLifecycleForecaster,
    DirichletRegime,
    ForecastNotAdmitted,
    LifecycleForecast,
    StudentTReturn,
    forecast_to_context,
)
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
from .forecast_validation import ValidationReport, validate_forecaster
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
from .portfolio_evaluation import (
    CandidateTransaction,
    PortfolioEvaluator,
    PortfolioPlan,
    PortfolioSnapshot,
    PortfolioState,
    StaleSnapshotError,
)
from .snapshot import LedgerSnapshot

PF_VERSION = "pf9"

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
    "BayesianLifecycleForecaster",
    "DirichletRegime",
    "StudentTReturn",
    "LifecycleForecast",
    "forecast_to_context",
    "ForecastNotAdmitted",
    "validate_forecaster",
    "ValidationReport",
    "LedgerError",
    "OversellError",
    "LifecycleClosed",
    "ConflictingDuplicateEvent",
    "NonMonotonicSequence",
    "AccountingInvariantViolation",
    "CorporateActionError",
    "QuarantinedLedger",
    "LedgerSnapshot",
    "PortfolioState",
    "PortfolioSnapshot",
    "PortfolioEvaluator",
    "CandidateTransaction",
    "PortfolioPlan",
    "StaleSnapshotError",
    "PF_VERSION",
]
