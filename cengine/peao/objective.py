"""Constrained multi-objective scoring (PEAO-M4, directive §7).

The objective prioritizes **sustainable net equity growth**, not gross profit or trade count:

    score = w_growth     * net_growth
          + w_downside    * downside_adjusted_return
          + w_efficiency  * capital_efficiency
          - w_drawdown    * |max_drawdown|
          - w_cost        * execution_cost
          - w_turnover    * turnover
          - w_instability * policy_instability
          - w_uncertainty * estimation_uncertainty

Components are normalized before aggregation (:func:`normalize_minmax`). The penalty structure
means a high gross return can never buy past drawdown/cost/turnover/instability/uncertainty —
mirroring the discipline in ``cengine/optimization/economic.py``. :func:`pareto_frontier` is a
small self-contained non-dominated-set primitive (the ``cengine/pmtde/m4`` version lives on a
different branch; PEAO carries its own to stay importable on ``main``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple


@dataclass(frozen=True)
class ObjectiveWeights:
    """Configurable objective weights (never override the mandatory risk gates)."""

    net_growth: float = 1.0
    downside_adjusted: float = 0.5
    capital_efficiency: float = 0.25
    drawdown: float = 1.0
    execution_cost: float = 0.5
    turnover: float = 0.1
    instability: float = 0.25
    uncertainty: float = 0.5


def compute_objective(
    *,
    net_growth: float,
    downside_adjusted: float,
    capital_efficiency: float,
    max_drawdown: float,
    execution_cost: float,
    turnover: float,
    policy_instability: float,
    estimation_uncertainty: float,
    weights: ObjectiveWeights,
) -> float:
    """Scalarize the (already normalized) objective components. ``max_drawdown`` is signed (<=0)."""
    return (
        weights.net_growth * net_growth
        + weights.downside_adjusted * downside_adjusted
        + weights.capital_efficiency * capital_efficiency
        - weights.drawdown * abs(max_drawdown)
        - weights.execution_cost * execution_cost
        - weights.turnover * turnover
        - weights.instability * policy_instability
        - weights.uncertainty * estimation_uncertainty
    )


def normalize_minmax(values: Sequence[float]) -> List[float]:
    """Min-max normalize to [0, 1]; a constant series maps to a neutral 0.5 (no divide-by-zero)."""
    lo, hi = min(values), max(values)
    span = hi - lo
    if span == 0:
        return [0.5 for _ in values]
    return [(v - lo) / span for v in values]


def pareto_frontier(
    points: Sequence[Dict],
    keys: Tuple[str, ...],
    maximize: Tuple[bool, ...],
) -> List[Dict]:
    """Return the non-dominated subset of ``points`` over ``keys``.

    ``p`` dominates ``q`` iff ``p`` is no worse than ``q`` on every key and strictly better on at
    least one (respecting each key's ``maximize`` direction). Negative-return candidates may be
    non-dominated — economic qualification is a separate gate (directive §7).
    """
    def dominates(p: Dict, q: Dict) -> bool:
        no_worse = True
        strictly_better = False
        for key, mx in zip(keys, maximize):
            pv, qv = p[key], q[key]
            better = (pv > qv) if mx else (pv < qv)
            worse = (pv < qv) if mx else (pv > qv)
            if worse:
                no_worse = False
                break
            if better:
                strictly_better = True
        return no_worse and strictly_better

    frontier: List[Dict] = []
    for p in points:
        if not any(dominates(q, p) for q in points if q is not p):
            frontier.append(p)
    return frontier
