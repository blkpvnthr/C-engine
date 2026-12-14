"""Autonomous strategy-refinement loop — deterministic champion-challenger over the kernel with a
walk-forward train/eval split, modification reports, genealogy, and evidence-gated promotion.
Qualifies the refinement MECHANISM, not a strategy's profitability."""
from __future__ import annotations

import math

from cengine.profit_funded.research.refinement import (
    evaluate_genome,
    refinement_iteration,
    run_refinement,
)
from cengine.profit_funded.research.strategy_genome import BOUNDS, StrategyGenome
from cengine.profit_funded.simulation.contracts import BarEvent

MS = 10_000


def _bars(n, base, amp, drift, phase):
    out = []
    for i in range(n):
        mid = base * (1 + drift * i / n) + amp * math.sin(phase + i * 0.35)
        o = mid * 0.999
        up = math.sin(phase + i * 0.35) >= 0
        c = mid * 1.003 if up else mid * 0.997
        if i >= 55 and i % 11 == 0:          # inject pin+pierce pullbacks so PBM signals fire
            o, c, lo, h = mid + 0.1, mid + 0.15, mid - 3.0, mid + 0.25
        else:
            lo, h = min(o, c) - 0.1, max(o, c) + 0.1
        out.append(BarEvent(ts_ns=i + 1, open_ticks=int(o * MS), high_ticks=int(h * MS),
                            low_ticks=int(lo * MS), close_ticks=int(c * MS),
                            volume=25_000 if up else 8_000))
    return out


def test_genome_bounds_and_lineage():
    base = StrategyGenome.baseline()
    child = base.child("atr_mult", 0.25)
    assert child.parent_id == base.strategy_id and child.generation == 1
    assert child.origin.startswith("modify:atr_mult")
    # bounds are enforced by the compiler
    hi = StrategyGenome.baseline({"atr_mult": 99.0}).to_config()
    assert hi.atr_mult == BOUNDS["atr_mult"][1]


def test_evaluate_genome_returns_exposure_aware_metrics():
    sb = {"AAPL": _bars(120, 100, 18, 0.5, 0.0)}
    m = evaluate_genome(StrategyGenome.baseline(), sb, starting_equity_dollars=10_000.0)
    for k in ("total_return", "realized_pnl", "unrealized_pnl", "mean_capital_deployed",
              "n_closed_campaigns", "sharpe"):
        assert k in m


def test_refinement_iteration_emits_report_with_verdict():
    sb = {"AAPL": _bars(140, 100, 18, 0.5, 0.0)}
    rpt = refinement_iteration(StrategyGenome.baseline(), sb, starting_equity_dollars=10_000.0,
                               iteration=0)
    assert rpt.verdict in ("VALIDATED_IMPROVEMENT", "INCONCLUSIVE", "REGRESSED", "NO_CANDIDATE")
    assert len(rpt.all_challengers) == 8          # all bounded modifications tried + preserved
    assert rpt.rollback_to == StrategyGenome.baseline().strategy_id
    # a promotion must be walk-forward validated (never regress out-of-sample)
    if rpt.accepted:
        assert rpt.eval_challenger["total_return"] >= rpt.eval_parent["total_return"]


def test_run_refinement_tracks_genealogy_and_preserves_negatives():
    sb = {"AAPL": _bars(140, 100, 18, 0.5, 0.0), "MSFT": _bars(140, 200, 30, 0.3, 1.0)}
    champ, reports, genealogy = run_refinement(
        StrategyGenome.baseline(), sb, starting_equity_dollars=50_000.0, iterations=3)
    assert len(reports) == 3                      # every iteration reported (incl rejections)
    assert genealogy[0]["generation"] == 0
    # genealogy only grows on accepted promotions; champion is always traceable
    assert champ.strategy_id == genealogy[-1]["id"]


def test_refinement_deterministic():
    sb = {"AAPL": _bars(120, 100, 20, 0.4, 0.0)}
    c1, r1, _ = run_refinement(StrategyGenome.baseline(), sb, starting_equity_dollars=10_000.0,
                               iterations=2)
    c2, r2, _ = run_refinement(StrategyGenome.baseline(), sb, starting_equity_dollars=10_000.0,
                               iterations=2)
    assert c1.strategy_id == c2.strategy_id
    assert [r.verdict for r in r1] == [r.verdict for r in r2]
