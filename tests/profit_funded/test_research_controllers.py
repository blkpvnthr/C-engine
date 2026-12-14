"""§4/§5 — research-exploration controllers (coordinate + seeded random) over a common interface,
and multi-parameter genome mutation with cross-parameter validity."""
from __future__ import annotations

from cengine.profit_funded.research.controllers import (
    CoordinateSearchController,
    RandomSearchController,
)
from cengine.profit_funded.research.experiment_registry import ExperimentRegistry
from cengine.profit_funded.research.strategy_genome import StrategyGenome

_KW = dict(dataset_hash="d", train_partition="t", eval_partition="v", seed=0)


def test_multi_param_mutation_and_validity():
    base = StrategyGenome.baseline()
    child = base.mutate({"atr_mult": 0.25, "ema_fast": 2})
    assert child.origin == "mutate:atr_mult,ema_fast"
    assert child.parent_id == base.strategy_id and child.is_valid()
    # a fan-order violation (fast >= medm) is INVALID, not silently fixed
    bad = StrategyGenome.baseline({"ema_fast": 20, "ema_medm": 18})
    assert not bad.is_valid()


def test_coordinate_controller_proposes_valid_unseen():
    champ = StrategyGenome.baseline()
    reg = ExperimentRegistry()
    props = CoordinateSearchController().propose(champ, reg, **_KW)
    assert len(props) == 8 and all(g.is_valid() for g in props)
    assert all(g.parent_id == champ.strategy_id for g in props)


def test_random_controller_deterministic_and_bounded():
    champ = StrategyGenome.baseline()
    reg = ExperimentRegistry()
    a = RandomSearchController(seed=7, n=6).propose(champ, reg, **_KW)
    b = RandomSearchController(seed=7, n=6).propose(champ, reg, **_KW)
    assert [g.strategy_id for g in a] == [g.strategy_id for g in b]   # deterministic given seed
    assert len(a) <= 6 and all(g.is_valid() for g in a)
    # a different seed explores a different neighborhood
    c = RandomSearchController(seed=9, n=6).propose(champ, reg, **_KW)
    assert [g.strategy_id for g in a] != [g.strategy_id for g in c]


def test_controller_respects_dedup():
    champ = StrategyGenome.baseline()
    reg = ExperimentRegistry()
    first = CoordinateSearchController().propose(champ, reg, **_KW)
    # mark them all as seen
    from cengine.profit_funded.research.experiment_registry import ExperimentRecord
    for g in first:
        reg.record(ExperimentRecord(
            experiment_id=g.strategy_id, config_hash=g.config_hash, parent_id=champ.strategy_id,
            modification=g.origin, dataset_hash="d", train_partition="t", eval_partition="v",
            seed=0, verdict="below_margin", rejection_reason="below_margin"))
    second = CoordinateSearchController().propose(champ, reg, **_KW)
    assert second == []           # all already evaluated -> nothing new proposed


def test_dedup_uses_effective_executable_config_hash():
    # §3: distinct PROPOSED configs that compile to the SAME executable strategy must dedup.
    a = StrategyGenome.baseline({"atr_mult": 99.0})   # clamps to the bound
    b = StrategyGenome.baseline({"atr_mult": 50.0})   # clamps to the same bound
    assert a.to_config().atr_mult == b.to_config().atr_mult
    assert a.config_hash == b.config_hash             # same effective config -> same identity
    c = StrategyGenome.baseline({"atr_mult": 1.0})
    assert a.config_hash != c.config_hash             # genuinely different config -> different id
