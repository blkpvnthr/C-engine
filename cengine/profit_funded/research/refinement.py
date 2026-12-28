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
from .experiment_registry import ExperimentRecord, ExperimentRegistry, dataset_hash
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
    challenger_genome: object = None       # the promoted genome (for direct promotion); not JSON

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("challenger_genome", None)    # genome object is in-memory only
        return d


def _split3(symbol_bars: dict, train_frac: float, val_frac: float):
    """Chronological 3-way split: TRAIN (fit) / VALIDATION (walk-forward selection) / PROTECTED
    (final qualification — the controller NEVER evaluates on it; §4)."""
    train, val, protected = {}, {}, {}
    for s, bars in symbol_bars.items():
        k1 = max(1, int(len(bars) * train_frac))
        k2 = max(k1 + 1, int(len(bars) * (train_frac + val_frac)))
        train[s], val[s], protected[s] = bars[:k1], bars[k1:k2], bars[k2:]
    return train, val, protected


def refinement_iteration(champion: StrategyGenome, symbol_bars: dict, *,
                         starting_equity_dollars: float, iteration: int, risk_gate=None,
                         peao_policy=None, train_frac: float = 0.6, val_frac: float = 0.25,
                         min_improvement: float = 0.002, registry: ExperimentRegistry | None = None,
                         seed: int = 0, controller=None) -> ModificationReport:
    """One champion–challenger iteration via a research ``controller`` (default coordinate search):
    chronological TRAIN/VALIDATION walk-forward with a held-out PROTECTED segment (never consulted
    here). The controller proposes only VALID + UNSEEN candidates, so an unchanged champion whose
    neighborhood is exhausted yields no candidates and the loop stops repeating."""
    from .controllers import CoordinateSearchController
    controller = controller or CoordinateSearchController()
    registry = registry if registry is not None else ExperimentRegistry()
    train, val, _protected = _split3(symbol_bars, train_frac, val_frac)
    dh = dataset_hash(symbol_bars)
    tp, vp = f"train:0-{int(train_frac * 100)}", \
        f"val:{int(train_frac * 100)}-{int((train_frac + val_frac) * 100)}"

    def ev_(g, bars):
        return evaluate_genome(g, bars, starting_equity_dollars=starting_equity_dollars,
                               risk_gate=risk_gate, peao_policy=peao_policy)

    champ_train = ev_(champion, train)
    champ_eval = ev_(champion, val)
    proposed = controller.propose(champion, registry, dataset_hash=dh, train_partition=tp,
                                  eval_partition=vp, seed=seed)
    challengers = [(c, ev_(c, train)) for c in proposed]

    ranked = sorted(challengers, key=lambda cm: cm[1]["total_return"], reverse=True)
    best = next((cm for cm in ranked
                 if cm[1]["total_return"] - champ_train["total_return"] >= min_improvement), None)

    challenger_id = modification = None
    challenger_genome = None
    train_ch = eval_ch = None
    accepted = False
    if not challengers:
        verdict = "EXHAUSTED"
        hypothesis = "no valid unseen candidate remains under these conditions (controller/dedup)"
    elif best is None:
        verdict = "NO_CANDIDATE"
        hypothesis = "no bounded modification beat the champion on the train segment"
    else:
        cand, train_ch = best
        challenger_id, modification, challenger_genome = cand.strategy_id, cand.origin, cand
        eval_ch = ev_(cand, val)
        hypothesis = f"{cand.origin} improves net return without train-segment overfit"
        # walk-forward guard: accept only if it does NOT regress on the held-out VALIDATION segment
        if eval_ch["total_return"] >= champ_eval["total_return"]:
            verdict, accepted = "VALIDATED_IMPROVEMENT", True
        else:
            verdict = "REGRESSED"   # improved in-sample, failed out-of-sample -> rejected

    # §2: record every freshly-evaluated challenger (config + conditions + per-config verdict).
    for c, m in challengers:
        promoted = accepted and c.strategy_id == challenger_id
        beat = m["total_return"] - champ_train["total_return"] >= min_improvement
        failed_oos = beat and not accepted and c.strategy_id == challenger_id
        rec_verdict = ("VALIDATED_IMPROVEMENT" if promoted
                       else "REGRESSED" if failed_oos
                       else "candidate_not_selected" if beat else "below_margin")
        registry.record(ExperimentRecord(
            experiment_id=f"exp-{iteration}:{c.strategy_id}", config_hash=c.config_hash,
            parent_id=champion.strategy_id, modification=c.origin, dataset_hash=dh,
            train_partition=tp, eval_partition=vp, seed=seed, verdict=rec_verdict,
            rejection_reason="" if promoted else rec_verdict, metrics=m))
    return ModificationReport(
        experiment_id=f"exp-{iteration}", parent_id=champion.strategy_id,
        challenger_id=challenger_id, modification=modification or "none", hypothesis=hypothesis,
        train_parent=champ_train, train_challenger=train_ch, eval_parent=champ_eval,
        eval_challenger=eval_ch, verdict=verdict, accepted=accepted,
        rollback_to=champion.strategy_id,
        next_action="promote challenger" if accepted else "retain champion; try other mods",
        all_challengers=[{"id": c.strategy_id, "mod": c.origin,
                          "train_return": m["total_return"]} for c, m in challengers],
        challenger_genome=challenger_genome)


def run_refinement(baseline: StrategyGenome, symbol_bars: dict, *, starting_equity_dollars: float,
                   iterations: int, risk_gate=None, peao_policy=None, train_frac: float = 0.6,
                   val_frac: float = 0.25, min_improvement: float = 0.002,
                   registry: ExperimentRegistry | None = None, controller=None):
    """Run successive refinement iterations (via ``controller``, default coordinate search) over a
    SHARED experiment registry so an unchanged champion's rejected challengers are not re-evaluated.
    Returns (final_champion, reports, genealogy, registry). The champion advances only on
    walk-forward-validated improvement; negatives/skips preserved; stops early once EXHAUSTED."""
    champion = baseline
    registry = registry if registry is not None else ExperimentRegistry()
    reports: list[ModificationReport] = []
    genealogy: list[dict] = [{"id": baseline.strategy_id, "parent": None,
                              "generation": 0, "origin": "baseline"}]
    for i in range(iterations):
        rpt = refinement_iteration(
            champion, symbol_bars, starting_equity_dollars=starting_equity_dollars, iteration=i,
            risk_gate=risk_gate, peao_policy=peao_policy, train_frac=train_frac, val_frac=val_frac,
            min_improvement=min_improvement, registry=registry, controller=controller)
        reports.append(rpt)
        if rpt.accepted and rpt.challenger_genome is not None:
            champion = rpt.challenger_genome        # promote the validated challenger directly
            genealogy.append({"id": champion.strategy_id, "parent": champion.parent_id,
                              "generation": champion.generation, "origin": champion.origin})
        elif rpt.verdict == "EXHAUSTED":
            break      # champion's neighborhood exhausted under these conditions -> stop repeating
    return champion, reports, genealogy, registry
