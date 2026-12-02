# M10 Persistence Convergence Report

**Integration branch:** `integration/m10-persistence-on-account2` (isolated worktree)
**Base (authoritative):** `worktree-account2` @ `e3d23e1` (M10 Stage 7). Note: account2 has since advanced to `4bd5f21`; this integration is based on `e3d23e1` **as the directive specified** — a later rebase onto the account2 tip is an outstanding item (see blockers).
**Converged checkpoint:** `7e6ed88`, tag `m10-account2-persistence-converged-local`.
**Scope:** local isolated convergence only. No push/merge/cutover; neither source worktree modified; both locked worktrees untouched.

## 1. Source lineage inventory & baselines
| Lineage | Tip | Inherited regression |
|---|---|---|
| account2 (authoritative base) | `e3d23e1` | **1327 passed, 19 skipped** (measured in integration worktree) |
| worktree-M10 (improvement source) | `f26a4b5` (tag `pre-convergence-m10`) | 1329 passed, 19 skipped |
| merge-base | `c789c37` | — |
| **converged** | `7e6ed88` | **1346 passed, 19 skipped, 0 failed** (account2 1327 + 19 grafted) |

## 2. Account-identity reconciliation (directive §5 — mandatory gate)
**account2's model is authoritative and retained unchanged.** The canonical non-secret `account_key` derives from the **verified brokerage account number + canonical environment** via `account_ownership_key(...)`, so the ownership guard (`RuntimeOwnershipGuard`) and the DuckDB database (`AccountDatabase`/`TradingDatabase`) bind to the **same** key. Different API keys authenticating to the same brokerage account resolve to the same ownership domain (resists the two-keys-one-account bypass). `CENGINE_ACCOUNT` selects credentials/namespace (fail-closed via `instance_config.py`), not ownership.

**M10's raw-`CENGINE_ACCOUNT`-string `account_key` path was deliberately NOT ported** (it was a placeholder). No second identity mechanism is introduced. `account_db.py` is byte-identical across lineages and left unchanged.

## 3. Conflict resolution register
| Item | account2 behavior | worktree-M10 behavior | Canonical decision | Reason | Retained improvement / removed redundancy | Tests |
|---|---|---|---|---|---|---|
| `account_db.py` | identity bind, fail-closed | identical | **keep account2 (identical)** | byte-identical; no rewrite | — | account2 suite |
| `account_key` derivation | `account_ownership_key(verified acct, env)` | raw `CENGINE_ACCOUNT` string | **account2** | resists two-keys-one-account; ownership↔DB agree | removed M10 raw path | identity chain (account2) |
| Journal store | `DuckDBJournalSink`→`TradingDatabase` (silent `ON CONFLICT DO NOTHING`) | standalone `DuckDBJournalStore` (integrity/conflict/gap/watermark) | **account2 store + M10 semantics grafted** (`IntegrityVerifyingJournalSink`) | one canonical store; add verification | +sha256 verify, +conflict rejection (recorded, not silent), +gap detection, +watermark; removed duplicate standalone store | `test_journal_integrity.py` (7) |
| Order recovery | (none) | `ExecutionOrderStore` over `audit_journal` | **M10, ported onto `runtime_audit_events`** | account2 lacked it | in_flight()/ambiguous_submissions() restart recovery | `test_execution_order_store.py` (6) |
| Resource governance | (none) | `resources.py` | **M10, wired into `TradingDatabase.open`** | account2 lacked it; env-gated no-op default | memory/threads/temp limits | `test_persistence_resources.py` (6) |
| `schema.py` | 14 canonical tables, `SCHEMA_VERSION`, fail-closed | migration registry (Migration/SchemaRegistry) | **account2 TABLES canonical; migration framework = outstanding graft** | avoid breaking account2's working schema now | see blockers | account2 suite |
| `duckdb_journal.py` (ADD/ADD) | `DuckDBJournalSink` | `DuckDBJournalStore` | **account2 `DuckDBJournalSink` retained**; M10 semantics live in `journal_integrity.py` | single sink architecture | — | both |

## 4. Persistence interface crosswalk (canonical, post-convergence)
- **Identity:** `AccountDatabase` (resolve/bind, fail-closed) ← `account_ownership_key(verified acct, env)`.
- **Store:** `TradingDatabase` (single-writer per account DB; versioned schema; idempotent `record`/`record_many`; `query`; `integrity_check`; resource limits applied on open).
- **Journal replica:** `IntegrityVerifyingJournalSink(TradingDatabase)` → `runtime_audit_events` (+ `runtime_audit_conflicts` diagnostics). JSONL `AuditJournal` AUTHORITATIVE; DuckDB = verified replica (not promoted).
- **Order recovery:** `ExecutionOrderStore(db_path, account_key)` read-only projection.
- **Resources:** `ResourceLimits.from_env()` + `apply_resource_limits`.

## 5. Convergence acceptance gate (directive §7) — status
| Criterion | Status |
|---|---|
| Both inherited regression suites reconciled; unique tests preserved | ✅ 1346/19/0 (account2 + M10 grafts) |
| Canonical account identity (offline) | ✅ account2 model retained; M10 raw path dropped |
| Journal replication + recovery (integrity/conflict/gap/watermark) | ✅ `test_journal_integrity.py` |
| Order-lifecycle recovery / ambiguous reconcile inputs | ✅ `test_execution_order_store.py` |
| Cross-account persistence isolation | ✅ `TradingDatabase` account_key stamping + rejection; order_store account-scoped |
| Native C++ RiskEngine regression | ✅ (account2 suite green) |
| Protective-exit continuity (not dependent on replica) | ✅ by design (resilient sink; JSONL authoritative) |
| No unexplained regression failures / unresolved critical conflicts | ✅ |
| Shared runtime composition validated with mocked brokerage (both entrypoints) | ⚠️ PARTIAL — account2 suite covers composition; a dedicated mocked 13-step end-to-end harness is outstanding |
| Schema migration framework | ⚠️ OUTSTANDING (account2 version-stamped schema retained; migration registry not yet grafted) |

## 6. Remaining work (honest — NOT complete)
- **Schema migration registry** graft (reconcile M10 `SchemaRegistry` with account2 `TABLES`; add 1.0.0→1.1.0 for `runtime_audit_conflicts`).
- **Crypto/multi-asset module port** (`cengine/m10/*`, `market_data/crypto_*`, `multi_asset.py`, `decision_events` additive members) + tests.
- **Persistence worker** (dedicated writer thread + bounded queue + backpressure + graceful shutdown) — Phase C.
- **Phase D** HDF5→Parquet converter + migration reconciliation (Mongo decommission already verified, doc present).
- **Phase E** Parquet archival + manifests + analytical/contention benchmarks + CAPOE persistence interfaces + full acceptance suite.
- **Alpaca 24/5 addendum** (feed registry, entitlement-aware selection, session calendar, overnight asset eligibility, Stage-7 overnight execution-gate re-audit, BOATS aggregation, acceptance-gate reclassification) — on the converged base; extend `cengine/execution_eligibility.py`, do not duplicate.
- **Mocked 13-step runtime initialization** end-to-end harness.
- **Credentialed acceptance runbook** (authenticated verification window).

## 7. Checkpoint inventory
- `pre-duckdb-canonicalization` (worktree-M10 pre-work baseline).
- `pre-convergence-m10` (`f26a4b5`), `pre-convergence-account2` (`e3d23e1`).
- `m10-account2-persistence-converged-local` (`7e6ed88`).

## 8. Outstanding blockers
- account2 advanced to `4bd5f21` after `e3d23e1`; integration is based on `e3d23e1` per directive — a rebase onto the current account2 tip needs authorization (cross-branch).
- Authenticated brokerage verification, production migration, cutover, push/merge: all gated (require authorization).
- Confirm whether live MongoDB historical data exists before any server teardown (open item from decommission verification).
