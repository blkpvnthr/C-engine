"""Portfolio-allocation QUBO + classical reference solvers (PEAO-M5, directive §8).

A **diversification selection** QUBO: choose ``cardinality`` assets that minimize summed pairwise
correlation, under a quadratic cardinality penalty. It uses only an observed correlation matrix —
**no fabricated expected returns** (directive principle: heuristic scores are never turned into
returns). This is the mathematically-appropriate QUBO form for the ATLAS seam (:mod:`atlas_seam`),
and the classical solvers here are the reference any quantum/ATLAS solution must be compared to
(directive §8: "Establish classical reference solutions"; "Do not assume quantum advantage").

Objective:  minimize  Σ_{i<j} corr_ij x_i x_j  +  P·(Σ_i x_i − K)²,  x_i ∈ {0,1}.

Expanding the penalty (x_i² = x_i) gives the upper-triangular QUBO:
    diagonal  Q_ii = P·(1 − 2K)
    pair      Q_ij = corr_ij + 2P        (i < j)
    constant  P·K²
"""

from __future__ import annotations

import itertools
from typing import Tuple

import numpy as np


def build_diversification_qubo(
    correlation: np.ndarray,
    cardinality: int,
    penalty: float,
) -> Tuple[np.ndarray, float]:
    """Return ``(Q_upper, constant)`` for the diversification selection QUBO."""
    corr = np.asarray(correlation, dtype=np.float64)
    n = corr.shape[0]
    Q = np.zeros((n, n), dtype=np.float64)
    for i in range(n):
        Q[i, i] = penalty * (1.0 - 2.0 * cardinality)
    for i in range(n):
        for j in range(i + 1, n):
            Q[i, j] = corr[i, j] + 2.0 * penalty
    constant = penalty * cardinality * cardinality
    return Q, constant


def qubo_energy(Q: np.ndarray, x: np.ndarray, constant: float = 0.0) -> float:
    """Energy of assignment ``x`` for upper-triangular ``Q`` plus ``constant``."""
    x = np.asarray(x, dtype=np.float64)
    return float(x @ Q @ x + constant)


def solve_exact(Q: np.ndarray, constant: float = 0.0) -> Tuple[np.ndarray, float]:
    """Brute-force global optimum (feasible for n <= ~20). Returns ``(x, energy)``."""
    n = Q.shape[0]
    if n > 22:
        raise ValueError(f"solve_exact is infeasible for n={n} (>22); use solve_greedy")
    best_x, best_e = None, float("inf")
    for bits in itertools.product((0, 1), repeat=n):
        x = np.array(bits, dtype=np.float64)
        e = qubo_energy(Q, x, constant)
        if e < best_e:
            best_e, best_x = e, x
    return best_x, best_e


def solve_greedy(Q: np.ndarray, constant: float, cardinality: int) -> Tuple[np.ndarray, float]:
    """Greedy forward selection to ``cardinality`` assets minimizing energy. Reference baseline."""
    n = Q.shape[0]
    chosen: list = []
    x = np.zeros(n, dtype=np.float64)
    for _ in range(min(cardinality, n)):
        best_i, best_e = None, float("inf")
        for i in range(n):
            if x[i]:
                continue
            x[i] = 1.0
            e = qubo_energy(Q, x, constant)
            if e < best_e:
                best_e, best_i = e, i
            x[i] = 0.0
        if best_i is None:
            break
        x[best_i] = 1.0
        chosen.append(best_i)
    return x, qubo_energy(Q, x, constant)
