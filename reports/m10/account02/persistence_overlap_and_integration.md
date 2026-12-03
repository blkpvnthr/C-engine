# Persistence Overlap & Integration Dependencies (DuckDB)

**Status:** reconciliation record (per convergence directive §2 — "identify overlapping
changes and integration dependencies; avoid duplicate persistence implementations; do
not blindly cherry-pick"). Both lines are on unmerged worktree branches; `main` carries
only `.remember` auto-commits (no persistence code). Final unification at main-merge is
**operator-owned** (one operator runs both sessions).

## Two parallel DuckDB persistence lines (both derive from the shared `account_db.py`)

| Concern | `worktree-account2` (this branch, HEAD e3d23e1) | `worktree-M10` (sibling) |
|---|---|---|
| Account-DB identity | `account_db.py` (shared — cherry-picked `a090c7d`) | `account_db.py` (origin) |
| Journal replica sink | `duckdb_journal.py` → `DuckDBJournalSink` (writes `runtime_audit_events` via `TradingDatabase`; idempotent on (account_key,sequence)) | `duckdb_journal.py` → **`DuckDBJournalStore`** (journal_id scoping, sha256 integrity, `journal_conflicts` table, sequence-gap detection, durable sync watermark, WAL crash-recovery) — **more robust** |
| Operational schema | **`schema.py` (14 canonical record types) + `trading_db.py`** (idempotent transactional record/record_many, integrity_check) — matches the DuckDB addendum §3 14-table spec | (none — journal-replica focused) |
| Runtime wiring | my Phase C: `run_engine`/`MarketEngine` `persistence_identity`/`_root`/`duckdb_persistence` params + account-number-keyed identity | `runtime_identity.py` + `EngineConfig.account_key`/`brokerage_account_id`/`duckdb_persistence_enabled` |
| Order recovery | (Stage 5 — building on `trading_db` tables) | **`order_store.py`** `ExecutionOrderStore` (in_flight / ambiguous_submissions) |

## Hard conflicts (block a naive merge)
1. `cengine/persistence/duckdb_journal.py` — **same path, different content** in both branches.
2. `trade.py` MarketEngine/composition-root DuckDB wiring — two different mechanisms.

## Complementary (non-conflicting, both valuable)
- My `schema.py`/`trading_db.py` (the 14 operational record types the addendum §3 mandates) — absent on worktree-M10.
- worktree-M10's `order_store.py` (order-lifecycle recovery) + `runtime_identity.py` (identity verify) + the journal-store's integrity/watermark — absent here.

## Convergence recommendation (for the operator-owned main merge)
1. **Journal replica:** adopt worktree-M10's `DuckDBJournalStore` (integrity + conflicts table + watermark + WAL recovery) as the canonical audit-journal sink — it is strictly more robust than this branch's `DuckDBJournalSink`. Rename to avoid the file clash or replace this branch's sink at merge.
2. **Operational schema:** keep this branch's `schema.py` (14 record types) + `TradingDatabase` as the operational layer (the addendum §3 requirement), writing into the same per-account DuckDB the journal-store uses.
3. **Order recovery:** adopt worktree-M10's `ExecutionOrderStore` for Stage 5 restart reconciliation, projecting over the DuckDB order/order_events/fills tables defined in this branch's schema.
4. **Wiring:** unify on ONE composition-root entry (`runtime_identity.persistence_context_from_config` style) + ONE `MarketEngine` sink attach. Both default OFF for account01.
5. Both already agree: JSONL authoritative, DuckDB additive/not-promoted, fail-closed identity, no new MongoDB.

## Decision for THIS branch (to avoid a third divergence)
- Do **not** cherry-pick worktree-M10's conflicting `duckdb_journal.py`/wiring (would clash with this branch's green, tested Phase B/C).
- Keep this branch's 14-table operational schema (matches the explicit §3 spec).
- For Stage 5 recovery/integrity here, build an **order-lifecycle recovery projection + integrity/restart-reconcile** over this branch's own schema (informed by worktree-M10's `order_store`/watermark approach), so the capability exists without importing the conflicting modules.
- This file is the integration dependency record the merge must consult.

Provider docs incorporated elsewhere this cycle: Alpaca 24/5 trading, real-time stock pricing, streaming market data (retrieved 2026-12-02).
