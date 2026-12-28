"""PEAO-M4 constrained multi-objective policy optimizer (directive §7).

The optimizer must optimize the RIGHT thing: it establishes a deterministic baseline first,
enforces hard risk gates a high return cannot buy past, and falls back to the conservative
policy when no candidate genuinely beats the baseline. The decisive falsifiable behavior
(grounded in the M3 no-edge finding): facing a LOSING strategy it must pick the conservative,
low-participation policy — never maximize participation into losses — while facing a strategy
with real edge it must pick the fuller-participation policy. Evaluators are injected so these
tests are deterministic and hand-verifiable.
"""

from __future__ import annotations

from cengine.peao.objective import ObjectiveWeights
from cengine.peao.optimizer import Gate, optimize_policy


def _metrics(net_growth, max_drawdown, *, downside=0.0, cap_eff=0.5, cost=0.05,
            turnover=0.1, instability=0.0, uncertainty=0.1, sample=500):
    return dict(net_growth=net_growth, downside_adjusted=downside, capital_efficiency=cap_eff,
                max_drawdown=max_drawdown, execution_cost=cost, turnover=turnover,
                policy_instability=instability, estimation_uncertainty=uncertainty,
                sample_size=sample)


def test_winning_strategy_selects_the_aggressive_policy() -> None:
    metrics = {
        "conservative": _metrics(0.05, -0.03, downside=0.04, cap_eff=0.3),
        "aggressive": _metrics(0.30, -0.08, downside=0.25, cap_eff=0.9),
    }
    res = optimize_policy(
        candidates={"conservative": object(), "aggressive": object()},
        evaluator=lambda label, payload: metrics[label],
        weights=ObjectiveWeights(), baseline_label="conservative",
    )
    assert res.selected_label == "aggressive"
    assert res.improved_over_baseline is True


def test_losing_strategy_selects_the_conservative_policy() -> None:
    # Aggressive participation in a losing strategy blows the 25% drawdown gate -> excluded.
    metrics = {
        "conservative": _metrics(-0.02, -0.03),
        "aggressive": _metrics(-0.30, -0.35),  # |dd| 0.35 > 0.25 gate
    }
    res = optimize_policy(
        candidates={"conservative": object(), "aggressive": object()},
        evaluator=lambda label, payload: metrics[label],
        weights=ObjectiveWeights(), baseline_label="conservative",
    )
    assert res.selected_label == "conservative"
    agg = next(e for e in res.evaluations if e.label == "aggressive")
    assert agg.gates_passed is False
    assert "drawdown" in " ".join(agg.gate_reasons).lower()


def test_insufficient_sample_fails_the_gate() -> None:
    metrics = {
        "conservative": _metrics(0.02, -0.02, sample=500),
        "aggressive": _metrics(0.40, -0.05, sample=5),  # too few observations
    }
    res = optimize_policy(
        candidates={"conservative": object(), "aggressive": object()},
        evaluator=lambda label, payload: metrics[label],
        weights=ObjectiveWeights(), baseline_label="conservative",
    )
    assert res.selected_label == "conservative"
    agg = next(e for e in res.evaluations if e.label == "aggressive")
    assert agg.gates_passed is False
    assert "sample" in " ".join(agg.gate_reasons).lower()


def test_falls_back_to_baseline_when_nothing_beats_it() -> None:
    # A challenger that passes gates but does NOT beat the baseline score -> keep the baseline.
    metrics = {
        "conservative": _metrics(0.10, -0.03),
        "challenger": _metrics(0.04, -0.03),  # worse growth, same risk -> lower score
    }
    res = optimize_policy(
        candidates={"conservative": object(), "challenger": object()},
        evaluator=lambda label, payload: metrics[label],
        weights=ObjectiveWeights(), baseline_label="conservative",
    )
    assert res.selected_label == "conservative"
    assert res.improved_over_baseline is False
    assert res.fell_back is True


def test_all_candidates_gate_out_returns_none_selected() -> None:
    metrics = {
        "a": _metrics(0.5, -0.90),  # catastrophic drawdown
        "b": _metrics(0.5, -0.50),
    }
    res = optimize_policy(
        candidates={"a": object(), "b": object()},
        evaluator=lambda label, payload: metrics[label],
        weights=ObjectiveWeights(), baseline_label="a",
    )
    assert res.selected_label is None
    assert all(e.gates_passed is False for e in res.evaluations)


def test_optimization_is_deterministic() -> None:
    metrics = {"conservative": _metrics(0.05, -0.03), "aggressive": _metrics(0.30, -0.08)}
    kw = dict(candidates={"conservative": object(), "aggressive": object()},
              evaluator=lambda label, payload: metrics[label],
              weights=ObjectiveWeights(), baseline_label="conservative")
    assert optimize_policy(**kw).selected_label == optimize_policy(**kw).selected_label
