# §1 + PF9 — Portfolio-wide Snapshot, Versioning, and Joint Optimization

Status: DONE (classical baseline + ATLAS seam with fallback). Module:
`cengine/profit_funded/portfolio_evaluation.py`. Tests: `test_portfolio_evaluation.py` (9).

## §1 — OPT1 extended to portfolio scope + staleness

- `PortfolioState` — authoritative, mutable: per-symbol `PositionLedger` + cash + a monotonic
  `version` bumped on every `record_fill`. `snapshot()` → immutable `PortfolioSnapshot` (per-symbol
  OPT1 `LedgerSnapshot` + cash + version).
- **Snapshot versioning / stale detection:** `PortfolioSnapshot.is_stale(current_version)` and
  `assert_fresh(current_version)` (raises `StaleSnapshotError`). A plan built from an old portfolio
  snapshot cannot be executed without re-evaluation — the directive's guard against acting on stale
  state.
- **Parity extended to portfolio:** `test_portfolio_snapshot_cte_matches_oracle_per_position`
  confirms each position's snapshot-path CTE equals the deepcopy oracle run on its authoritative
  ledger, for a multi-position portfolio with history.
- The CTE now accepts a `LedgerSnapshot` directly (not only a live ledger), so portfolio evaluation
  runs entirely off immutable snapshots — zero mutation risk, OPT1 speed.

## PF9 — joint candidate optimization with shared capital

`PortfolioEvaluator.evaluate(snapshot, candidates, *, max_position_weight=None, backend=...)`:

1. **Score** each `CandidateTransaction` with the CTE (keys on expected NET outcome, never the
   theoretical-average level). Scoring uses an ample-cash context so an isolated cash shortfall does
   not pre-reject a buy that a same-plan sell would fund; the per-candidate capital delta is
   cash-independent, so this does not distort it. Non-improving / infeasible / weight-cap-violating
   candidates are rejected with a reason.
2. **Select** jointly under a **shared capital budget** (classical greedy, the MANDATORY baseline):
   capital-freeing actions (sells/liquidations) are applied first so their proceeds fund buys in the
   same plan; buys are then accepted by benefit while the running cash and one-action-per-symbol
   constraints hold. **Competing buys can never spend the same cash** (tested), and
   `total_capital_committed_ticks ≤ available cash`.

Incumbent-vs-challenger `REPLACE` is scored through the CTE's challenger-acquisition + capital
feasibility (from §2). The engine is never obligated to hold: a non-improving position simply isn't
selected, and cash is the default.

## ATLAS integration

Classical greedy is authoritative. `backend="atlas"` attempts selection via PEAO's **verified**
`atlas_seam` (`live_atlas_connector`) and **falls back to classical** when no live ATLAS service is
reachable (the case in this environment) — `backend_used` records which ran; `optimizer_runtime_s`
captures wall time for benchmarking. No quantum advantage is assumed; ATLAS solution-quality/runtime
parity is validated separately (PEAO M5). The binary accept/reject-under-budget selection is the
natural QUBO for a live ATLAS comparison once a service is available.

## Preserved

Recommendation-only (no orders, no RiskEngine bypass); OPT1 exactness and parity; deterministic plans
(`test_plan_is_deterministic`); strict long-only. Native promotion remains gated on re-profiling
portfolio-wide/ RL batch workloads (OPT2).

## Operational note

The `.remember` daemon reverted uncommitted edits to already-tracked files mid-session once; re-applied
and committed immediately. Commit per sub-step when touching tracked files.
