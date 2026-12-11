"""PEAO-M4 multi-objective scoring primitives (directive §7).

The objective prioritizes sustainable net equity growth and explicitly PENALIZES drawdown,
execution cost, turnover, policy instability, and estimation uncertainty — a high gross return
can never buy past those. Components are normalized before aggregation. A self-contained
`pareto_frontier` is provided because the pmtde version lives on another branch. Every fixture
is hand-verifiable; no performance is asserted, only that the scoring behaves as specified.
"""

from __future__ import annotations

import pytest

from cengine.peao.objective import (
    ObjectiveWeights,
    compute_objective,
    normalize_minmax,
    pareto_frontier,
)


def test_objective_is_the_specified_weighted_combination() -> None:
    w = ObjectiveWeights(
        net_growth=1.0, downside_adjusted=0.0, capital_efficiency=0.0,
        drawdown=1.0, execution_cost=0.0, turnover=0.0, instability=0.0, uncertainty=0.0,
    )
    # score = 1.0*net_growth - 1.0*|drawdown| = 0.10 - 0.04 = 0.06
    score = compute_objective(
        net_growth=0.10, downside_adjusted=0.0, capital_efficiency=0.0,
        max_drawdown=-0.04, execution_cost=0.0, turnover=0.0,
        policy_instability=0.0, estimation_uncertainty=0.0, weights=w,
    )
    assert score == pytest.approx(0.06)


def test_higher_drawdown_scores_strictly_lower() -> None:
    w = ObjectiveWeights()
    base = dict(net_growth=0.1, downside_adjusted=0.1, capital_efficiency=0.5,
                execution_cost=0.01, turnover=0.2, policy_instability=0.0,
                estimation_uncertainty=0.1, weights=w)
    shallow = compute_objective(max_drawdown=-0.05, **base)
    deep = compute_objective(max_drawdown=-0.40, **base)
    assert deep < shallow


def test_higher_net_growth_scores_higher_all_else_equal() -> None:
    w = ObjectiveWeights()
    base = dict(downside_adjusted=0.0, capital_efficiency=0.0, max_drawdown=-0.1,
                execution_cost=0.0, turnover=0.0, policy_instability=0.0,
                estimation_uncertainty=0.0, weights=w)
    assert compute_objective(net_growth=0.2, **base) > compute_objective(net_growth=0.1, **base)


def test_estimation_uncertainty_penalizes_overconfident_candidates() -> None:
    w = ObjectiveWeights(uncertainty=1.0)
    base = dict(net_growth=0.1, downside_adjusted=0.0, capital_efficiency=0.0,
                max_drawdown=-0.05, execution_cost=0.0, turnover=0.0,
                policy_instability=0.0, weights=w)
    certain = compute_objective(estimation_uncertainty=0.0, **base)
    uncertain = compute_objective(estimation_uncertainty=0.5, **base)
    assert uncertain < certain


def test_normalize_minmax_maps_to_unit_interval() -> None:
    assert normalize_minmax([0.0, 5.0, 10.0]) == [0.0, 0.5, 1.0]


def test_normalize_minmax_constant_series_is_neutral_half() -> None:
    # No spread => neutral 0.5 for every element, never a divide-by-zero.
    assert normalize_minmax([3.0, 3.0, 3.0]) == [0.5, 0.5, 0.5]


def test_pareto_frontier_returns_nondominated_set() -> None:
    # Maximize return, minimize risk. Points as (return, risk).
    pts = [
        {"id": "a", "ret": 0.10, "risk": 0.20},  # dominated by c (higher ret, lower risk)
        {"id": "b", "ret": 0.05, "risk": 0.05},  # non-dominated (lowest risk)
        {"id": "c", "ret": 0.12, "risk": 0.10},  # non-dominated (highest ret)
        {"id": "d", "ret": 0.08, "risk": 0.08},  # non-dominated (middle trade-off)
    ]
    frontier = pareto_frontier(pts, keys=("ret", "risk"), maximize=(True, False))
    ids = {p["id"] for p in frontier}
    assert ids == {"b", "c", "d"}
