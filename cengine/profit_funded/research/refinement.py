"""Autonomous strategy-refinement controller (AMRL-M32/M35/M36/M37/M38).

A DETERMINISTIC champion–challenger loop over genuine (M5) history — the infrastructure the learned
research controller will later drive (§10: verify with a deterministic controller first; Claude is
not the permanent decision-maker). Each iteration: evaluate the champion, generate bounded
challengers, run MATCHED backtests on a chronological TRAIN segment, and promote a challenger only
if it beats the champion by a predefined margin on TRAIN *and* does not regress on a PROTECTED EVAL
segment (walk-forward). Every iteration emits a modification report; rejected and inconclusive
experiments are preserved. No economic claim — this qualifies the refinement mechanism, not a
strategy's profitability.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ...backtesting.reporting import metrics as _metrics
from ..simulation.kernel import SimulationKernel
from ..strategies.pbm_lifecycle import make_pbm004_decider
from .strategy_genome import StrategyGenome

MONEY_SCALE = 10_000


def evaluate_genome(genome: StrategyGenome, symbol_bars: dict, *, starting_equity_dollars: float,
                    risk_gate=None, peao_policy=None) -> dict:
    """Backtest a genome over the kernel and return exposure-aware metrics (realized vs unrealized
    kept separate; capital deployment reported so comparisons are not misread as skill)."""
    cfg = genome.to_config()
    kernel = SimulationKernel(starting_equity_dollars=starting_equity_dollars, risk_gate=risk_gate)
    decide = make_pbm004_decider(symbol_bars, pbm_config=cfg, peao_policy=peao_policy)
    r = kernel.run(symbol_bars, decide)
    n = len(r.equity_series)
    report = _metrics.compute_report([e / MONEY_SCALE for e in r.equity_series],
                                     periods_per_year=252, years=max(n / 252.0, 1e-9))
    return {
        "final_equity": r.final_equity_ticks / MONEY_SCALE,
        "total_return": report.total_return,
        "sharpe": report.sharpe,
        "max_drawdown": report.max_drawdown,
        "realized_pnl": r.final_realized_ticks / MONEY_SCALE,
        "unrealized_pnl": r.final_unrealized_ticks / MONEY_SCALE,
        "n_closed_campaigns": r.n_closed_campaigns,
        "n_buys": r.n_buys, "n_sells": r.n_sells,
        "mean_capital_deployed": r.mean_deployed_fraction,
    }


def default_proposers():
    """Bounded single-parameter modifications (deterministic). Each returns child genomes."""
    deltas = [
        ("atr_mult", 0.25), ("atr_mult", -0.2),
        ("wick_threshold", 0.05), ("wick_threshold", -0.05),
        ("ema_fast", 2), ("ema_medm", 4),
        ("entry_cancel_bars", 2), ("risk_fraction", 0.01),
    ]
    return [(lambda g, p=p, d=d: g.child(p, d)) for (p, d) in deltas]


@dataclass
class ModificationReport:
    experiment_id: str
    parent_id: str
    challenger_id: str | None
    modification: str
    hypothesis: str
    train_parent: dict
    train_challenger: dict | None
    eval_parent: dict
    eval_challenger: dict | None
    verdict: str                       # VALIDATED_IMPROVEMENT|INCONCLUSIVE|REGRESSED|NO_CANDIDATE
    accepted: bool
    rollback_to: str
    next_action: str
    all_challengers: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _split(symbol_bars: dict, train_frac: float):
    train, ev = {}, {}
    for s, bars in symbol_bars.items():
        k = max(1, int(len(bars) * train_frac))
        train[s] = bars[:k]
        ev[s] = bars[k:]
    return train, ev


def refinement_iteration(champion: StrategyGenome, symbol_bars: dict, *,
                         starting_equity_dollars: float, iteration: int, risk_gate=None,
                         peao_policy=None, train_frac: float = 0.7,
                         min_improvement: float = 0.002) -> ModificationReport:
    """One deterministic champion–challenger iteration with a chronological walk-forward split."""
    train, ev = _split(symbol_bars, train_frac)

    def ev_(g, bars):
        return evaluate_genome(g, bars, starting_equity_dollars=starting_equity_dollars,
                               risk_gate=risk_gate, peao_policy=peao_policy)

    champ_train = ev_(champion, train)
    champ_eval = ev_(champion, ev)
    challengers = []
    for prop in default_proposers():
        c = prop(champion)
        m = ev_(c, train)
        challengers.append((c, m))
    # candidate: best TRAIN total_return that beats the champion by the margin
    ranked = sorted(challengers, key=lambda cm: cm[1]["total_return"], reverse=True)
    best = next((cm for cm in ranked
                 if cm[1]["total_return"] - champ_train["total_return"] >= min_improvement), None)

    challenger_id = modification = None
    train_ch = eval_ch = None
    accepted = False
    if best is None:
        verdict = "NO_CANDIDATE"
        hypothesis = "no bounded modification beat the champion on the train segment"
    else:
        cand, train_ch = best
        challenger_id, modification = cand.strategy_id, cand.origin
        eval_ch = ev_(cand, ev)
        hypothesis = f"{cand.origin} improves net return without train-segment overfit"
        # walk-forward guard: accept only if it does NOT regress on the PROTECTED eval segment
        if eval_ch["total_return"] >= champ_eval["total_return"]:
            verdict, accepted = "VALIDATED_IMPROVEMENT", True
        else:
            verdict = "REGRESSED"   # improved in-sample, failed out-of-sample -> rejected
    return ModificationReport(
        experiment_id=f"exp-{iteration}", parent_id=champion.strategy_id,
        challenger_id=challenger_id, modification=modification or "none", hypothesis=hypothesis,
        train_parent=champ_train, train_challenger=train_ch, eval_parent=champ_eval,
        eval_challenger=eval_ch, verdict=verdict, accepted=accepted,
        rollback_to=champion.strategy_id,
        next_action="promote challenger" if accepted else "retain champion; try other mods",
        all_challengers=[{"id": c.strategy_id, "mod": c.origin,
                          "train_return": m["total_return"]} for c, m in challengers])


def run_refinement(baseline: StrategyGenome, symbol_bars: dict, *, starting_equity_dollars: float,
                   iterations: int, risk_gate=None, peao_policy=None, train_frac: float = 0.7,
                   min_improvement: float = 0.002):
    """Run successive deterministic refinement iterations. Returns (final_champion, reports,
    genealogy). The champion advances only on walk-forward-validated improvement; negatives are
    preserved in the reports."""
    champion = baseline
    reports: list[ModificationReport] = []
    genealogy: list[dict] = [{"id": baseline.strategy_id, "parent": None,
                              "generation": 0, "origin": "baseline"}]
    for i in range(iterations):
        rpt = refinement_iteration(
            champion, symbol_bars, starting_equity_dollars=starting_equity_dollars, iteration=i,
            risk_gate=risk_gate, peao_policy=peao_policy, train_frac=train_frac,
            min_improvement=min_improvement)
        reports.append(rpt)
        if rpt.accepted and rpt.challenger_id is not None:
            # advance the champion to the validated challenger
            for prop in default_proposers():
                c = prop(champion)
                if c.strategy_id == rpt.challenger_id:
                    champion = c
                    genealogy.append({"id": c.strategy_id, "parent": c.parent_id,
                                      "generation": c.generation, "origin": c.origin})
                    break
    return champion, reports, genealogy
