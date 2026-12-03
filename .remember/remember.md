# Handoff — M11 portfolio accounting remediation (core done)

**Status: core defect fixed + validated (M11.0–M11.2, M11.5); M11.3/4/6/7/8/9 remain.**
Checkpoint tag `m11-accounting-remediation-local` @ `9155c29` on branch `m11-portfolio-accounting`
(isolated worktree `.claude/worktrees/m11`), based at `m11-baseline-local` @ `311002c`. Full
regression **1766 passed / 19 skipped / 0 failed**; ruff clean; no native changes; no production
service/brokerage state touched; no risk control weakened.

## Defect + fix
Root cause: `PositionBook.replace_from_broker` required `sum(strategy_ownership) == broker.quantity`,
which fails whenever a position has exposure not owned by any strategy (broker imports / external
trades / corporate actions) — the reproduced DIA case.
- **M11.1** explicit `Position.unattributed`; invariant `quantity == sum(strategy_quantities) +
  unattributed`; ownership only from fills; `unattributed = broker − attributed`; unexplained
  discrepancies (attributed exceeds/contradicts broker) FAIL via `_attributed_contained()`.
- **M11.2** atomic reconciliation (build+validate candidate before commit; failure leaves state
  unchanged).
- **M11.5** `_allocate_fill()` — reducing fills reduce existing exposure (own → unattributed →
  others), never book artificial `protective_exit = −N`.
- TDD regression-first: `test_portfolio_unattributed.py` (new), `test_broker_reconciliation.py`
  (rewritten to corrected semantics, not deleted). Report: `reports/m11/M11_ACCOUNTING_REMEDIATION.md`.

## Remaining M11 (substantial; several need native rebuild / live access)
- **M11.3** typed execution acceptance (accepted/status-only/duplicate/stale/rejected + idempotent
  projections + durable watermarks across PositionBook/StrategyState/native-risk/protective/metrics/
  audit/lakehouse).
- **M11.4** canonical fractional quantity accounting (Python + **C++** fixed-point across the native
  boundary — needs rebuild + overflow analysis).
- **M11.6** decision-attribution correlation collisions.
- **M11.7** account-scoped exclusive execution + symbol-local quarantine (extends
  `cengine/runtime_ownership.py`).
- **M11.8** certification across RiskEngine/Alpaca/portfolio-intelligence/audit/HDF5/lakehouse/
  learning/telemetry + read-only brokerage evidence on the historical DIA incident.
- **M11.9** consolidated release-candidate tag after the above.

## Other open items (prior milestones)
- M10-C.2 convergence: `trade.py` Workstream-A graft against a settled integration tip (see
  `reports/m10/convergence/M10C2_CONVERGENCE_ANALYSIS.md`); resilience release `311002c` immutable.
- M10-O operational: live full-session observation, overnight BOATS (G12), RTH feed reception.
