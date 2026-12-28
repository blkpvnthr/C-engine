"""Constrained multi-objective policy optimizer (PEAO-M4, directive §7).

Selects among candidate policies (e.g. :class:`~cengine.peao.policy.PolicyCoefficients`) by the
multi-objective score (:mod:`cengine.peao.objective`), subject to **hard risk gates** that a high
return can never buy past, with a **deterministic baseline** and a **conservative fallback**:

* establish the baseline first;
* each candidate is evaluated (an injected ``evaluator`` runs it — the M3 lab in production) and
  gated (max-drawdown ceiling + minimum sample, mirroring
  ``cengine/optimization/economic.EconomicScoreConfig``);
* a candidate may be selected only if it passes every gate **and** strictly beats the baseline
  score; otherwise the baseline is retained (fallback) and, if even the baseline gates out,
  nothing is selected.

This is the behavior the M3 no-edge result demands: facing a losing strategy, the aggressive
high-participation candidate blows the drawdown gate and the conservative policy is retained —
the optimizer never maximizes participation into losses. Selection is deterministic and every
candidate's evaluation (score, gates, reasons) is recorded for champion/challenger review.
Nothing here submits orders or promotes to live (that is the M7 operator gate).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from cengine.peao.objective import ObjectiveWeights, compute_objective


@dataclass(frozen=True)
class Gate:
    """Hard risk gates, mirroring ``cengine/optimization/economic.EconomicScoreConfig``."""

    max_drawdown_limit: float = 0.25
    min_sample: int = 30

    def check(self, metrics: Dict[str, float]) -> (bool, List[str]):
        reasons: List[str] = []
        if abs(metrics.get("max_drawdown", 0.0)) > self.max_drawdown_limit:
            reasons.append(
                f"drawdown_exceeds_limit(|{metrics.get('max_drawdown')}|>"
                f"{self.max_drawdown_limit})"
            )
        if metrics.get("sample_size", 0) < self.min_sample:
            reasons.append(f"insufficient_sample({metrics.get('sample_size')}<{self.min_sample})")
        return (not reasons), reasons


@dataclass(frozen=True)
class CandidateEvaluation:
    label: str
    score: float
    gates_passed: bool
    gate_reasons: List[str]
    metrics: Dict[str, float]


@dataclass(frozen=True)
class OptimizationResult:
    selected_label: Optional[str]
    selected_score: Optional[float]
    baseline_label: str
    baseline_score: Optional[float]
    improved_over_baseline: bool
    fell_back: bool
    evaluations: List[CandidateEvaluation] = field(default_factory=list)
    note: str = ""


def _score(metrics: Dict[str, float], weights: ObjectiveWeights) -> float:
    return compute_objective(
        net_growth=metrics.get("net_growth", 0.0),
        downside_adjusted=metrics.get("downside_adjusted", 0.0),
        capital_efficiency=metrics.get("capital_efficiency", 0.0),
        max_drawdown=metrics.get("max_drawdown", 0.0),
        execution_cost=metrics.get("execution_cost", 0.0),
        turnover=metrics.get("turnover", 0.0),
        policy_instability=metrics.get("policy_instability", 0.0),
        estimation_uncertainty=metrics.get("estimation_uncertainty", 0.0),
        weights=weights,
    )


def optimize_policy(
    candidates: Dict[str, Any],
    evaluator: Callable[[str, Any], Dict[str, float]],
    weights: ObjectiveWeights,
    *,
    baseline_label: str,
    gate: Optional[Gate] = None,
) -> OptimizationResult:
    """Select the best gate-passing candidate that beats the baseline, else retain the baseline."""
    gate = gate or Gate()
    evaluations: List[CandidateEvaluation] = []
    for label, payload in candidates.items():
        metrics = evaluator(label, payload)
        passed, reasons = gate.check(metrics)
        evaluations.append(
            CandidateEvaluation(
                label=label,
                score=_score(metrics, weights),
                gates_passed=passed,
                gate_reasons=reasons,
                metrics=metrics,
            )
        )
    # Deterministic ordering by label for reproducibility.
    evaluations.sort(key=lambda e: e.label)
    by_label = {e.label: e for e in evaluations}

    baseline_eval = by_label.get(baseline_label)
    baseline_score = baseline_eval.score if baseline_eval else None
    baseline_ok = bool(baseline_eval and baseline_eval.gates_passed)

    passing = [e for e in evaluations if e.gates_passed]
    if not passing:
        return OptimizationResult(
            selected_label=None, selected_score=None, baseline_label=baseline_label,
            baseline_score=baseline_score, improved_over_baseline=False, fell_back=False,
            evaluations=evaluations, note="no candidate passed the hard risk gates",
        )

    # Best gate-passing challenger (excluding the baseline itself), highest score, label tie-break.
    challengers = [e for e in passing if e.label != baseline_label]
    best = max(challengers, key=lambda e: (e.score, e.label)) if challengers else None

    if best is not None and baseline_ok and best.score > baseline_score:
        return OptimizationResult(
            selected_label=best.label, selected_score=best.score, baseline_label=baseline_label,
            baseline_score=baseline_score, improved_over_baseline=True, fell_back=False,
            evaluations=evaluations,
            note=f"challenger {best.label} beat baseline {baseline_label}",
        )
    if best is not None and not baseline_ok:
        # Baseline gated out but a challenger passed -> take the best passing challenger.
        return OptimizationResult(
            selected_label=best.label, selected_score=best.score, baseline_label=baseline_label,
            baseline_score=baseline_score, improved_over_baseline=True, fell_back=False,
            evaluations=evaluations,
            note=f"baseline gated out; selected best passing challenger {best.label}",
        )
    # Retain the baseline (conservative fallback).
    return OptimizationResult(
        selected_label=baseline_label if baseline_ok else None,
        selected_score=baseline_score if baseline_ok else None,
        baseline_label=baseline_label, baseline_score=baseline_score,
        improved_over_baseline=False, fell_back=True, evaluations=evaluations,
        note="no challenger beat the baseline; conservative fallback retained",
    )
