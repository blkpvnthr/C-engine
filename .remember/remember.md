# Handoff — M11.3-B durable execution acceptance + crash recovery (done + validated)

**Status: M11.3-B complete + independently validated. M11.0–M11.3, M11.3-B, M11.5 done;
M11.4/6/7/8/9 remain.**

Checkpoint tag `m11-execution-durability-validated-local` @ `7e1617d` (tree `ed4534e`) on branch
`m11-portfolio-accounting` (isolated worktree `.claude/worktrees/m11`), built directly ON
`m11-execution-acceptance-validated-local` @ `3e677af` (**UNMOVED**), which sits on
`m11-accounting-remediation-local` @ `9155c29` (**UNMOVED**) and `m11-baseline-local` @ `311002c`.
Clean linear history: `311002c → 9155c29 → 3e677af → 7e1617d`.

Full regression **1811 passed / 19 skipped / 0 failed** (+36 vs the 1775 baseline = the new
durability tests; every prior test preserved). Ruff clean except the 4 pre-existing ATPI E501s in
trade.py (`83688a6d`). No secrets/binaries. No native rebuild (no defect at the boundary), no
production DB migration, no service/brokerage/account state touched, no push/merge to main.

## What M11.3-B delivered (makes M11.3 acceptance DURABLE)
Pre-M11.3-B the acceptance ledger was in-memory: idempotent within a process only. M11.3-B persists
it to the canonical per-account DuckDB with cross-restart idempotency, projection recovery, verified
identity, enforced quarantine, and direct native-boundary validation.

- **Schema (`cengine/persistence/schema.py`)**: 4 ADDITIVE append-only tables in a SEPARATE
  `EXECUTION_DURABILITY_TABLES` dict (NOT merged into `TABLES`, so `schema_migrations._V1` — which
  renders `schema.TABLES` dynamically — keeps a stable checksum). Wired into
  `TradingDatabase._ensure_schema` (creates them on open → seamless additive forward migration for
  M10/M11.3 DBs at the SAME `SCHEMA_VERSION`, no fail-close) + `_stamp` + a frozen `_V3` migration.
  Tables: `execution_acceptances` (idempotency PK account_key,client_order_id,cumulative_accepted),
  `execution_recovery_watermarks` (SCOPED per-order — the provider sequence orders per-order, an
  account-max is NOT a valid replay cursor), `execution_quarantine` (append-only event log, latest
  event = state), `execution_projection_state` (idempotent projection completion).
- **`cengine/persistence/execution_acceptance_store.py` (new)** `DurableExecutionAcceptanceStore`:
  single-account, append-only, idempotent (`ON CONFLICT DO NOTHING`), max()/presence reads, reuses
  the single writer. APIs: accepted_cumulative / already_applied / watermark / quarantine /
  release_quarantine / mark_projection_applied / accepted_fills / incomplete_projections.
- **`cengine/execution_acceptance.py`**: `ExecutionAcceptanceLedger(store=)` write-through on
  register + rehydrate on construction; `ExecutionAcceptance` now carries
  `cumulative_avg_price_ticks` (authoritative provider average, §8). `store=None` path is
  byte-identical to the old in-memory ledger (all 9 original acceptance tests unchanged).
- **`cengine/execution_acceptance_recovery.py` (new)** `reconstruct_projections`: rebuilds strategy
  attribution + inventory from durable accepted facts BOUNDED by the broker-authoritative net
  (`PositionBook.reattribute_within_net` + M11.1 containment); a contradiction (durable attribution
  not contained in the broker net) is QUARANTINED, never fabricated. Also added
  `PositionBook.reattribute_within_net` and `StrategyStateBook.restore_inventory`.
- **`trade.py`**: §4 `resolve_acceptance_account_key` → acceptance `account_key` == the verified DB
  identity (`account_ownership_key(account_number, environment)`, hashed) so a DB/account mismatch
  fails CLOSED at `AccountDatabase.bind`; durable store created when persistence on. Chokepoint
  `reconcile_execution` seeds `prior_cum = max(OrderManager, durable accepted)` (cross-restart
  idempotency) and durably marks each projection. §7 `_recover_execution_acceptance` runs in `run()`
  between READY (2144) and RUNNING (2147), fail-safe (error → kill switch, stays non-RUNNING). §9
  `_quarantine_gate` APPENDED to `SessionAwareEligibility.extra_checks` (blocks entries, never exits;
  durable + rehydrated at startup; release needs an explicit reconciliation reason).

## Tests (+36, all real components / isolated DBs)
`test_execution_durability_store.py` (9), `test_execution_crash_recovery.py` (5, incl. subprocess
`os._exit(9)` against an isolated DB), `test_execution_durability_identity.py` (7),
`test_native_risk_acceptance_boundary.py` (5, real `_cengine_native.RiskEngine`),
`test_execution_quarantine_and_lifecycle.py` (10). 10 `multi_account` feed-transition tests updated
for the appended §9 quarantine gate (len 3→4; `[_connectivity, _quarantine]`) — documented semantic
addition, no test deleted. Report: `reports/m11/M11_EXECUTION_DURABILITY.md` (consumer traceability
matrix + three-lineage inventory).

## Honest limitations (read §13 of the report)
- At-least-once, NOT exactly-once (no such claim).
- Durable store active only when DuckDB persistence is on (account01 default-off = in-memory).
- Strategy-attribution recovery bounded by broker net; contradictions quarantined (need
  authoritative reconciliation to release).
- OrderManager registry not persisted (open orders re-pulled from broker).
- Quantity still integer-ticks (fractional = M11.4).

## THREE-LINEAGE CONVERGENCE (§16, read-only inventory — NO merge performed)
Directive's commit refs were STALE. Actual tips: `main` @ `56c0551` (contains the P0 DIA fix
`8f24b1b` = tag `m11-p0-runtime-restored`, but LACKS the ~60-commit M10 integration baseline);
`m10-canonical-integration` @ `60c090d`; this lineage `m11-portfolio-accounting` @ `7e1617d`. 3-way
merge base `7c1f0da`; `mb(m10ci, m11)=311002c`. **Parallel DIA fix is a real semantic conflict** in
`PositionBook.replace_from_broker`: main = fixed-baseline `self._unattributed` dict +
`unattributed_quantity()` (rejects unexplained broker increase); m11 = residual `Position.unattributed`
field + `unattributed()` (absorbs, guarded by `_attributed_contained`). M10-C.2 convergence must be a
DELIBERATE reviewed merge (pick/reconcile one invariant + unify accessor), NOT a fast-forward; the
M11.3 + M11.3-B layers are additive and carry forward. Details:
scratchpad `m11_3b_lineage_inventory.md` + report §11.

## Remaining M11
- **M11.4** canonical fractional quantity (Python + C++ fixed-point across native boundary — needs
  native rebuild + overflow analysis). Do NOT start until M11.3-B is accepted.
- **M11.6** decision-attribution correlation collisions.
- **M11.7** account-scoped exclusive execution + quarantine (extends `cengine/runtime_ownership.py`).
- **M11.8** certification + read-only brokerage evidence on the historical DIA incident.
- **M11.9** consolidated release-candidate tag.
- Boundaries: no brokerage mutation / deploy / service-restart / account-activation /
  protective-order change / risk-weakening / production DB migration / push-merge-to-main without
  operator approval.
