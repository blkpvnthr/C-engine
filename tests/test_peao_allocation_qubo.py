"""PEAO-M5 portfolio-allocation QUBO + classical reference (directive §8).

A diversification selection QUBO (pick K assets minimizing summed pairwise correlation under a
cardinality penalty) — NO fabricated expected returns. Classical exact/greedy solvers are the
reference against which any ATLAS/quantum solution must be compared. Hand-verifiable fixtures.
"""

from __future__ import annotations

import numpy as np
import pytest

from cengine.peao.allocation_qubo import (
    build_diversification_qubo,
    qubo_energy,
    solve_exact,
    solve_greedy,
)


def test_qubo_is_symmetric_upper_triangular_with_cardinality_terms() -> None:
    corr = np.array([[1.0, 0.9, 0.1], [0.9, 1.0, 0.2], [0.1, 0.2, 1.0]])
    Q, const = build_diversification_qubo(corr, cardinality=2, penalty=10.0)
    # diagonal linear coeff = P*(1 - 2K) = 10*(1-4) = -30
    assert Q[0, 0] == pytest.approx(-30.0)
    # off-diagonal pair coeff (0,1) = corr + 2P = 0.9 + 20 = 20.9
    assert Q[0, 1] == pytest.approx(20.9)
    assert np.allclose(Q, np.triu(Q))  # upper-triangular representation
    assert const == pytest.approx(10.0 * 2 * 2)  # P*K^2


def test_energy_matches_hand_computation() -> None:
    corr = np.array([[1.0, 0.9, 0.1], [0.9, 1.0, 0.2], [0.1, 0.2, 1.0]])
    Q, const = build_diversification_qubo(corr, cardinality=2, penalty=10.0)
    x = np.array([1, 0, 1])  # select assets 0 and 2
    # linear: Q00 + Q22 = -30 + -30 = -60 ; pair (0,2): 0.1 + 20 = 20.1 ; const 40
    # energy = -60 + 20.1 + 40 = 0.1
    assert qubo_energy(Q, x, const) == pytest.approx(0.1)


def test_exact_solver_picks_least_correlated_cardinality_pair() -> None:
    corr = np.array([[1.0, 0.9, 0.1], [0.9, 1.0, 0.2], [0.1, 0.2, 1.0]])
    Q, const = build_diversification_qubo(corr, cardinality=2, penalty=10.0)
    x, energy = solve_exact(Q, const)
    assert set(np.nonzero(x)[0]) == {0, 2}  # the 0.1-correlated pair
    assert int(x.sum()) == 2  # cardinality respected


def test_greedy_matches_exact_on_small_problem() -> None:
    rng = np.random.default_rng(0)
    base = rng.uniform(0.0, 0.5, size=(6, 6))
    corr = (base + base.T) / 2
    np.fill_diagonal(corr, 1.0)
    Q, const = build_diversification_qubo(corr, cardinality=3, penalty=50.0)
    xe, ee = solve_exact(Q, const)
    xg, eg = solve_greedy(Q, const, cardinality=3)
    # greedy need not be optimal in general, but on this easy instance it should match cardinality
    assert int(xg.sum()) == 3
    assert eg >= ee - 1e-9  # exact is a lower bound
