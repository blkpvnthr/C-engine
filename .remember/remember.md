# Handoff — M11.3 canonical execution acceptance (done + validated)

**Status: M11.3 complete + independently validated. M11.0–M11.2, M11.3, M11.5 done; M11.4/6/7/8/9 remain.**

Checkpoint tag `m11-execution-acceptance-validated-local` @ `3e677af` on branch
`m11-portfolio-accounting` (isolated worktree `.claude/worktrees/m11`), built directly ON
`m11-accounting-remediation-local` @ `9155c29` (**which is UNMOVED**, as the M11.3 directive required),
itself based at `m11-baseline-local` @ `311002c`. History is clean/linear:
`311002c → 9155c29 → 3e677af`.

Full regression **1775 passed / 19 skipped / 0 failed**. Delta vs the 1766 baseline is exactly **+9**
= the new `tests/test_execution_acceptance.py`. Ruff clean on all 6 touched files (only the 4
pre-existing ATPI E501s remain in trade.py, lines 2766/2768/2823/2824, commit 83688a6d — not mine).
No secrets/binaries in the diff. No native changes, no DB migration, no production
service/brokerage/account state touched, no risk control weakened, no push/merge to main.

## What M11.3 fixed + built
Pre-M11.3 `reconcile_execution` applied economic effects from the **raw** `update.last_fill_quantity`
downstream, while `OrderManager.reconcile` is the canonical cumulative-fill authority
(`fill_delta = update.cum − order.cum`, order_manager.py:554; rejects regression/over-fill/out-of-order
544–606). A re-delivered fill (reconnection snapshot / at-least-once replay / cancel-fill race) carries
a repeated last-fill with unchanged cumulative → OrderManager = no-op, but downstream **double-applied**
positions + strategy inventory. Malformed updates could also crash the reconciliation loop.

Fix = ONE authoritative execution-acceptance contract, applied at one chokepoint:
- **`cengine/execution_acceptance.py` (NEW)** — `ExecutionOutcome{ACCEPTED_FILL, ACCEPTED_STATUS_ONLY,
  DUPLICATE, STALE, REJECTED}`; frozen `ExecutionAcceptance` (authoritative `incremental_quantity ≥ 0`,
  signed downstream by side; `is_economic_fill`; `as_record()`); `ExecutionAcceptanceLedger`
  (account-scoped idempotency keyed `(account_key, client_order_id)` + per-account monotonic watermark
  + quarantine); `classify_acceptance(...)`. Incremental derived from the ACCEPTED cumulative BEFORE vs
  AFTER `OrderManager.reconcile` — **reuses** the existing canonical authority, not a competing
  pipeline. Never infers a fill from FILLED/PARTIALLY_FILLED status alone.
- **`trade.py reconcile_execution`** rewritten as the single chokepoint: snapshot prior cum/status →
  reconcile (ReconciliationError → REJECTED + quarantine + journal; **engine NOT torn down**) →
  classify → register in ledger; on ACCEPTED_FILL apply ONLY the canonical incremental to
  PositionBook (`apply_accepted_fill`) + StrategyState (`reconcile_accepted`) + strategy notification
  (non-StrategyName routing ids like `protective_exit` still skipped); else `track_order` with zero
  economic effect (+ `record_rejection` on REJECTED/RISK_REJECTED). Account key =
  `getattr(instance, "account_id", None) or "account01"`, resolved once at construction.
- **`cengine/portfolio.py`** — `apply_accepted_fill(order, incremental, price_ticks, event_ns)` +
  shared `_apply_signed` so the accepted and raw (`apply_execution`) paths share exactly ONE
  economic-application code path; M11.5 `_allocate_fill` ownership allocation unchanged.
- **`cengine/strategy_state.py`** — `reconcile_accepted(order, incremental)` + `record_rejection`.
- **`tests/test_execution_acceptance.py` (NEW, 9)** — exercise the REAL OrderManager + classifier +
  ledger + PositionBook + StrategyState composed as the chokepoint composes them.
- **`tests/test_reconcile_execution_strategy_id.py`** — rewritten to the corrected contract (notify
  owning strategy only on an accepted economic fill); documented semantic correction, intents
  preserved, no test deleted to hide a failure.
- **`reports/m11/M11_EXECUTION_ACCEPTANCE.md`** — full report with honest limitations.

## Honest limitations (NOT claimed complete — read §6/§9/§13 of the report)
- Ledger is **in-memory** → idempotent at-least-once within a process; **NO exactly-once claim**
  (directive's explicit caution honored). DuckDB `execution_acceptance` + `recovery_watermark`
  persistence + startup rehydration = the next increment; **no schema created/migrated** this checkpoint.
- Cross-restart crash-recovery proof deferred (depends on the above).
- Native-boundary dedup argued structurally (native RiskEngine derives from the now-idempotent
  PositionBook; no native change); a direct native-exposure dedup assertion needs a native harness.

## MERGE HAZARD (carry into M10-C.2 convergence)
This lineage fixes the DIA defect in parallel with the SAME fix already on `main` @ `8f24b1b`
(tag `m11-p0-runtime-restored`). Two fixes, one defect, two lineages → convergence must be a
**deliberate reviewed merge** (range-diff the two `replace_from_broker` histories), NOT a fast-forward.
The M11.3 acceptance layer is additive on top and should carry forward intact.

## Remaining M11
- **M11.4** canonical fractional quantity (Python + C++ fixed-point across native boundary — needs
  native rebuild + overflow analysis).
- **M11.6** decision-attribution correlation collisions.
- **M11.7** account-scoped exclusive execution + quarantine (extends `cengine/runtime_ownership.py`).
- **M11.8** certification + read-only brokerage evidence on the historical DIA incident.
- **M11.9** consolidated release-candidate tag.
- Boundaries: no brokerage mutation / deploy / service-restart / account-activation /
  protective-order change / risk-weakening / push-merge-to-main without operator approval.
