"""Research-exploration controllers (§4) — a common interface so competing strategies for *which*
experiments to run can be compared on experiment efficiency under one budget/registry.

Deterministic coordinate search and seeded random search are the first baselines; Bayesian /
evolutionary / bandit / learned controllers plug into the same ``propose`` contract later. Each
controller proposes only VALID (cross-parameter ok) and UNSEEN (dedup) candidate genomes, so an
unchanged champion never regenerates already-tested configurations. No controller is assumed
superior — the eventual learned Meta-RL research controller must earn its place against these.
"""
from __future__ import annotations

import random

from .experiment_registry import ExperimentRegistry
from .strategy_genome import BOUNDS, StrategyGenome

# Bounded single-parameter steps (the deterministic coordinate neighborhood).
_COORDINATE_STEPS = [
    {"atr_mult": 0.25}, {"atr_mult": -0.2},
    {"wick_threshold": 0.05}, {"wick_threshold": -0.05},
    {"ema_fast": 2}, {"ema_medm": 4},
    {"entry_cancel_bars": 2}, {"risk_fraction": 0.01},
]


def _unseen_valid(candidates, registry, dh, tp, vp, seed):
    """Filter to candidates that are cross-parameter valid AND not already evaluated."""
    out, ids = [], set()
    for g in candidates:
        if g.strategy_id in ids or not g.is_valid():
            continue
        if registry.seen(g.config_hash, dh, tp, vp, seed):
            continue
        ids.add(g.strategy_id)
        out.append(g)
    return out


class CoordinateSearchController:
    """Deterministic single-parameter coordinate search (the original neighborhood)."""

    name = "coordinate"

    def propose(self, champion: StrategyGenome, registry: ExperimentRegistry, *, dataset_hash: str,
                train_partition: str, eval_partition: str, seed: int) -> list[StrategyGenome]:
        cands = [champion.mutate(step) for step in _COORDINATE_STEPS]
        return _unseen_valid(cands, registry, dataset_hash, train_partition, eval_partition, seed)


class RandomSearchController:
    """Seeded random multi-parameter search (deterministic given ``seed``; no wall clock)."""

    name = "random"

    def __init__(self, seed: int = 0, n: int = 8, max_params: int = 3) -> None:
        self.seed = seed
        self.n = n
        self.max_params = max_params

    def propose(self, champion: StrategyGenome, registry: ExperimentRegistry, *, dataset_hash: str,
                train_partition: str, eval_partition: str, seed: int) -> list[StrategyGenome]:
        # deterministic PRNG keyed by controller seed + champion identity (reproducible, varies by
        # champion so successive generations explore different neighborhoods).
        rng = random.Random(f"{self.seed}:{champion.strategy_id}")
        names = list(BOUNDS)
        cands = []
        for _ in range(self.n * 3):     # oversample; dedup/validity filtering trims it
            k = rng.randint(1, self.max_params)
            picks = rng.sample(names, k)
            deltas = {}
            for p in picks:
                lo, hi = BOUNDS[p]
                if isinstance(lo, float) or isinstance(hi, float):
                    deltas[p] = round(rng.uniform(lo, hi), 4)       # absolute value within bounds
                else:
                    deltas[p] = rng.randint(int(lo), int(hi))
            cands.append(champion.mutate(deltas))
        valid = _unseen_valid(cands, registry, dataset_hash, train_partition, eval_partition, seed)
        return valid[:self.n]
