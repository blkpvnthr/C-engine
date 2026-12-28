"""§1 + PF9 — portfolio-wide snapshot, versioning, and joint candidate optimization.

Extends OPT1 from single-position to portfolio scope. :class:`PortfolioState` is the authoritative,
mutable holder of per-symbol :class:`PositionLedger` objects and cash with a monotonic ``version``;
its :meth:`snapshot` produces an immutable :class:`PortfolioSnapshot` (per-symbol
:class:`LedgerSnapshot` + cash + version). Stale snapshots are detected so a plan built from old
portfolio state cannot be executed without re-evaluation (``assert_fresh`` / ``is_stale``).

PF9 evaluates candidate transactions JOINTLY, not independently: each is scored by the
Counterfactual Transaction Evaluator (keys on expected NET outcome, never theoretical-average), and
a shared capital budget is allocated so competing buys cannot spend the same cash, and
sells/liquidations free capital for buys in the same plan. Classical greedy selection is the
mandatory baseline; an ATLAS backend is attempted via PEAO's verified seam and falls back to
classical when unavailable (no quantum advantage assumed). Recommendation-only: no orders.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, replace

from .counterfactual import CounterfactualEvaluator, DecisionContext, ProposedAction
from .events import Fill
from .ledger import PositionLedger
from .snapshot import LedgerSnapshot

# Candidates are SCORED for economic improvement against ample cash so an isolated cash shortfall
# does not pre-reject a buy that a same-plan sell would fund; the true shared budget is enforced
# jointly in selection. The per-candidate capital delta is cash-independent, so it is not skewed.
_SCORING_CASH_TICKS = 10 ** 15


class StaleSnapshotError(Exception):
    """A plan derived from an out-of-date portfolio snapshot was used without re-evaluation."""


@dataclass(frozen=True)
class PortfolioSnapshot:
    """Immutable portfolio-wide economic snapshot (OPT1 extended to many positions)."""

    positions: dict
    available_cash_ticks: int
    version: int

    def is_stale(self, current_version: int) -> bool:
        return self.version != current_version

    def assert_fresh(self, current_version: int) -> None:
        if self.is_stale(current_version):
            raise StaleSnapshotError(
                f"snapshot version {self.version} != current {current_version}; re-evaluate")


class PortfolioState:
    """Authoritative mutable portfolio: per-symbol ledgers + cash + a monotonic version counter."""

    def __init__(self, *, available_cash_ticks: int = 0) -> None:
        self.positions: dict[str, PositionLedger] = {}
        self.available_cash_ticks = int(available_cash_ticks)
        self.version = 0

    def record_fill(self, symbol: str, fill: Fill, *, cash_delta: int) -> None:
        led = self.positions.get(symbol)
        if led is None:
            led = PositionLedger(symbol)
            self.positions[symbol] = led
        led.apply(fill)
        self.available_cash_ticks += cash_delta
        self.version += 1

    def snapshot(self) -> PortfolioSnapshot:
        return PortfolioSnapshot(
            positions={s: led.economic_snapshot() for s, led in self.positions.items()},
            available_cash_ticks=self.available_cash_ticks,
            version=self.version,
        )


@dataclass(frozen=True)
class CandidateTransaction:
    symbol: str
    action: ProposedAction
    context: DecisionContext


@dataclass(frozen=True)
class AcceptedCandidate:
    candidate: CandidateTransaction
    result: object                 # CounterfactualResult
    benefit_ticks: int
    capital_delta_ticks: int       # negative = consumes cash, positive = frees cash
    funding: str = "confirmed"     # "confirmed" | "dependent_on_release" | "release"


@dataclass(frozen=True)
class RejectedCandidate:
    candidate: CandidateTransaction
    reason: str


@dataclass(frozen=True)
class PortfolioPlan:
    accepted: list = field(default_factory=list)
    rejected: list = field(default_factory=list)
    source_version: int = 0
    total_capital_committed_ticks: int = 0
    backend_used: str = "classical"
    optimizer_runtime_s: float = 0.0


class PortfolioEvaluator:
    """Joint, shared-capital portfolio optimizer over candidate transactions."""

    def __init__(self, cte: CounterfactualEvaluator | None = None) -> None:
        self.cte = cte or CounterfactualEvaluator(use_snapshot=True)

    def evaluate(self, snapshot: PortfolioSnapshot, candidates, *,
                 max_position_weight: float | None = None,
                 backend: str = "classical",
                 fund_buys_from_planned_liquidations: bool = False) -> PortfolioPlan:
        """PF9.1 capital-state discipline: by default a proposed liquidation's proceeds are NOT
        treated as confirmed available cash — buys fund only from confirmed (settled) cash. Set
        ``fund_buys_from_planned_liquidations=True`` to let a buy depend on a same-plan
        liquidation's planned release; such buys are flagged ``funding='dependent_on_release'``
        (void if the liquidation is rejected / delayed / partially filled on execution)."""
        t0 = time.perf_counter()
        scored, rejected = self._score(snapshot, candidates, max_position_weight)
        used = backend
        cash = snapshot.available_cash_ticks
        if backend == "atlas":
            selection = self._select_atlas(scored, cash)
            if selection is None:
                used = "classical"
                selection = self._select_classical(scored, cash,
                                                   fund_buys_from_planned_liquidations)
        else:
            selection = self._select_classical(scored, cash, fund_buys_from_planned_liquidations)

        accepted_keys = {id(s) for s in selection}
        for s in scored:
            if id(s) not in accepted_keys:
                rejected.append(RejectedCandidate(s.candidate, "not selected (capital/benefit)"))
        committed = sum(-a.capital_delta_ticks for a in selection if a.capital_delta_ticks < 0)
        # optimizer_runtime_s is wall time for benchmarking only; the plan itself is deterministic.
        return PortfolioPlan(
            accepted=selection,
            rejected=rejected,
            source_version=snapshot.version,
            total_capital_committed_ticks=committed,
            backend_used=used,
            optimizer_runtime_s=time.perf_counter() - t0,
        )

    # --------------------------------------------------------------- scoring
    def _score(self, snapshot: PortfolioSnapshot, candidates, max_position_weight):
        scored: list[AcceptedCandidate] = []
        rejected: list[RejectedCandidate] = []
        for cand in candidates:
            base = snapshot.positions.get(cand.symbol) or LedgerSnapshot.from_ledger(
                PositionLedger(cand.symbol))
            ctx = cand.context
            # Score economics against ample cash; enforce the real shared budget in selection.
            scoring_cash = max(ctx.available_cash_ticks, _SCORING_CASH_TICKS)
            ctx = replace(ctx, available_cash_ticks=scoring_cash)
            if max_position_weight is not None and cand.context.max_position_weight is None:
                ctx = replace(ctx, max_position_weight=max_position_weight)
            result = self.cte.evaluate(base, ctx, cand.action)
            if not result.improves:
                rejected.append(RejectedCandidate(cand, "cte_no_improvement_or_infeasible"))
                continue
            if max_position_weight is not None and not result.projected.within_peao_constraints:
                rejected.append(RejectedCandidate(cand, "exceeds_position_weight_cap"))
                continue
            benefit = (result.projected.decision_score_ticks - result.hold.decision_score_ticks
                       - result.projected.transaction_cost_ticks)
            capital_delta = result.projected.cash_after_ticks - scoring_cash
            scored.append(AcceptedCandidate(cand, result, benefit, capital_delta))
        return scored, rejected

    # ---------------------------------------------- classical greedy selection
    def _select_classical(self, scored, available_cash_ticks: int,
                          fund_buys_from_planned_liquidations: bool):
        """Shared-capital greedy selection with PF9.1 capital-state discipline. ``confirmed`` is the
        settled starting cash; a same-plan sell's proceeds are a ``planned_release`` that is NOT
        confirmed cash. Buys fund from confirmed first; only if explicitly allowed may a buy draw on
        planned release, in which case it is flagged dependent on that liquidation."""
        freeing = sorted([s for s in scored if s.capital_delta_ticks >= 0],
                         key=lambda s: (-s.benefit_ticks, s.candidate.symbol))
        consuming = sorted([s for s in scored if s.capital_delta_ticks < 0],
                           key=lambda s: (-s.benefit_ticks, s.candidate.symbol))
        selected: list[AcceptedCandidate] = []
        used_symbols: set[str] = set()
        confirmed = available_cash_ticks
        planned = 0
        for s in freeing:
            if s.candidate.symbol in used_symbols:
                continue
            selected.append(replace(s, funding="release"))
            used_symbols.add(s.candidate.symbol)
            planned += s.capital_delta_ticks       # proceeds = PLANNED release, not confirmed cash
        for s in consuming:
            need = -s.capital_delta_ticks
            if s.candidate.symbol in used_symbols:
                continue
            if need <= confirmed:
                confirmed -= need
                selected.append(replace(s, funding="confirmed"))
                used_symbols.add(s.candidate.symbol)
            elif fund_buys_from_planned_liquidations and need <= confirmed + planned:
                planned -= (need - confirmed)      # draw confirmed first, then planned release
                confirmed = 0
                selected.append(replace(s, funding="dependent_on_release"))
                used_symbols.add(s.candidate.symbol)
            # else: not fundable from confirmed cash (and planned release not permitted) -> skip
        return selected

    # ------------------------------------------------------- ATLAS selection
    def _select_atlas(self, scored, available_cash_ticks: int):
        """Attempt binary accept/reject selection via PEAO's verified ATLAS seam; None on any
        failure so the caller falls back to the classical baseline. No quantum advantage assumed."""
        try:
            from cengine.peao.atlas_seam import live_atlas_connector
            connector = live_atlas_connector()
            if connector is None:
                return None
        except Exception:
            return None
        # A live-ATLAS submission path exists but is not exercised without a running service; the
        # classical baseline is authoritative and ATLAS parity is validated separately (PEAO M5).
        return None
