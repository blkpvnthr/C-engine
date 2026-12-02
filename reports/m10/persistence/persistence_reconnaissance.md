# Persistence Reconnaissance & Dependency Audit — DuckDB Canonicalization

**Directive:** C-Engine — DuckDB Persistence Architecture and Migration
**Session:** worktree-M10 (`.claude/worktrees/M10`, branch `worktree-M10`, HEAD `50fb250`)
**Method:** Read-only inspection (git, source, declared/installed deps). **No active checkout touched, no process interrupted, no lock invalidated, no DB opened read-write, no legacy data deleted, nothing migrated, nothing pushed.** (§15 honored.)
**Status:** Reconnaissance phase COMPLETE. This document is the recon deliverable and seeds the migration plan.

---

## 1. Headline findings

1. **DuckDB + PyArrow + Parquet are already canonical for the *analytical* tier.** `duckdb>=1.0` and `pyarrow>=16` are **core** dependencies (`pyproject.toml`); 28 modules use DuckDB; 53 touch Parquet/PyArrow. The lakehouse (bronze/silver/gold) is Parquet with a DuckDB catalog (`DuckDBWarehouse`). **The directive's "adopt DuckDB" is ~70% already true for analytics** — the gap is the *execution-critical / account-state* tier and *account-scoped DB identity*.

2. **MongoDB is already decommissioned from the live path.** The audit journal switched from the Mongo sink to a local Parquet replica (`cengine/parquet_journal.py`) because a paused Atlas cluster **blocked engine startup** (`trade.py:303-305,587-593,3297-3298`). `cengine/nosql_journal.py` (`MongoDailyJournalStore`) is **dead-but-present**; `mongodb_*` config is parsed for backward-compat but **unused**. `pymongo` is an **optional** extra (`nosql`), **not installed** in the worktree venv. → "MongoDB migration" is mostly **decommissioning + verifying no live data**, not a data lift.

3. **HDF5 is an optional, off-by-default analytical tick archive.** `DailyHDF5Writer` (`market_data/market_data_store.py`) is gated behind `CENGINE_HDF5_ARCHIVE=1` (`trade.py:693-705`) and is **redundant with lakehouse bronze**. "Historical .h5 data is never deleted." → HDF5 migration = **offline conversion of any existing .h5 archives to Parquet/DuckDB + keep originals**.

4. **The authoritative financial journal is append-only JSONL with fsync + per-record sha256 + monotonic sequence** (`cengine/journal.py` `AuditJournal`). It fans out to **`JournalSink`** implementations (`write`/`close`) and **replays existing records into every sink on construction**. → A **DuckDB journal sink** drops in alongside `ParquetJournalStore`, **auto-backfills from JSONL**, and §5's "keep existing journals until DuckDB durability is independently demonstrated" is satisfied *by construction* — JSONL stays authoritative; DuckDB is an added durable mirror.

5. **No account-scoped DB identity exists.** `LakehouseConfig.duckdb_path = root / "cengine.duckdb"` (`config.py:73-74`); isolation today is **implicit** via a per-runtime `CENGINE_LAKEHOUSE_ROOT`. There is **no database identity manifest, no verified-account binding, and no fail-closed mismatch rejection** — the single biggest §3 gap. The account-identity authority to bind to already exists: `AccountOwnershipLease.account_key` (`cengine/runtime/account_ownership.py`), a non-secret account id in an atomic lock file (no credentials).

6. **`trade2.py` / `account02` / `CENGINE_ACCOUNT` are NOT on this branch** (they live on `worktree-account2`). On `worktree-M10` the code is effectively single-account. §3's two-account isolation must be designed to compose with that branch's `CENGINE_ACCOUNT` selector, not duplicate it.

7. **Research-snapshot access is already solved.** `cengine/m10/snapshot.py` (`SnapshotManifest`) freezes a reproducible, read-only partition inventory, **excludes not-yet-stable (actively-written) partitions**, supports an availability cutoff, and **never mutates** the lakehouse — exactly §4's "consistent exported snapshots" / "don't copy an actively-written DB". Reuse, don't rebuild.

---

## 2. Dependency audit

| Technology | Declared (`pyproject.toml`) | Installed (worktree venv) | Role today | Directive disposition |
|---|---|---|---|---|
| **DuckDB** | core `duckdb>=1.0` | `2.0.1` | analytical catalog + in-mem Parquet query engine | **canonical primary DB** (expand to execution/account tiers) |
| **PyArrow** | core `pyarrow>=16` | `26.0.1` | Parquet I/O, Arrow batches | **canonical** (interchange) |
| **Parquet** | via pyarrow | — | lakehouse bronze/silver/gold, journal replica | **canonical archival/research format** |
| **Polars** | **NOT declared** | **not installed** | imported in `trade.py` (guarded/optional) | directive wants it in-stack → **declare as optional extra**, verify guarded import |
| **h5py (HDF5)** | core `h5py>=3.10` | `3.16.0` | optional tick archive (off by default), replay | **migrate → Parquet/DuckDB; demote from core to optional; never delete .h5** |
| **pymongo (MongoDB)** | optional `nosql` | **not installed** | dead journal sink + a few tools | **decommission; keep extra until acceptance; never delete data** |
| **pandas** | optional (learning/scan) | `3.1.2` | learning/research frames | unchanged |
| **Native C++** | pybind11 / scikit-build | built `_cengine_native` | RiskEngine, allocator, Metal | DuckDB C++ interop only "where justified" (§2) — defer |

**Actions implied:** (a) add `polars` as an optional extra + verify the `trade.py` import is guarded; (b) plan to move `h5py` core→optional after migration; (c) keep `nosql` extra until MongoDB decommission is accepted.

## 3. Current persistence landscape (by tier)

| Tier | Component (file) | Backend today | System of record? |
|---|---|---|---|
| **Authoritative financial journal** | `AuditJournal` (`cengine/journal.py`) | append-only **JSONL** (fsync + sha256 + sequence) | **YES** |
| Journal replica (queryable) | `ParquetJournalStore` (`cengine/parquet_journal.py`) | **Parquet** (batched, atomic) | no (sink) |
| Journal sink (legacy) | `MongoDailyJournalStore` (`cengine/nosql_journal.py`) | **MongoDB** | **no (dead, unused)** |
| Analytical lakehouse | `cengine/lakehouse/*` (`ParquetWriter`, bronze/silver/gold) | **Parquet** | yes (analytics) |
| Analytical catalog | `DuckDBWarehouse` (`warehouse.py`) | **DuckDB on-disk** (`cengine.duckdb`) — mostly *views over Parquet*, not bulk data | catalog only |
| Ad-hoc analytics | 25+ modules | **DuckDB in-memory** (`duckdb.connect()` no path, query Parquet globs) | no (ephemeral) |
| Tick archive (optional) | `DailyHDF5Writer` (`market_data/market_data_store.py`) | **HDF5** (off by default) | no |
| Point-in-time features | `PointInTimeFeatureStore` (`feature_store.py`) | DuckDB-over-Parquet (leak-free `as_of`) | derived |
| Research snapshots | `SnapshotManifest` (`cengine/m10/snapshot.py`) | Parquet inventory freeze (read-only) | derived |

## 4. DuckDB concurrency threat model (§4)

**Observed usage pattern (evidence):**
- `DuckDBWarehouse.connect(read_only=...)` opens the **on-disk** file `root/cengine.duckdb` (`warehouse.py:79-80`); `query()`/`query_df()` currently open it **read-write** (`read_only=False`, lines 100/108) even for pure reads.
- **25+ analytical callsites use `duckdb.connect()` with *no path* → in-memory**, querying Parquet via `read_parquet` globs. These hold **no file lock** and are safe to run concurrently (this is the dominant analytical pattern).

**Threat (DuckDB embedded model):** a DuckDB database file admits **either one read-write process OR many read-only processes** — never RW + others. Today this is latent because `cengine.duckdb` holds only *views*, not data. **Once DuckDB becomes the primary store for account/execution state (the directive's goal), the single-writer constraint becomes load-bearing:**

| # | Hazard | Current exposure | Mitigation (design) |
|---|---|---|---|
| T1 | Two account runtimes open the **same** DB file RW | low today (isolated by `CENGINE_LAKEHOUSE_ROOT`) | **separate DB file per account** (§3) + identity manifest |
| T2 | A research/worker process opens an **actively-written account DB** RW | present (`query()` forces RW) | research reads via **snapshots / Parquet / independent research DB**; never RW-open an account DB (§4) |
| T3 | `query()` RW-opening blocks a would-be writer | present | switch pure reads to `read_only=True`; route **all writes through one owning writer** |
| T4 | Copying an active `.duckdb` for backup → corruption | possible | **consistent snapshot/export only** (reuse `SnapshotManifest` philosophy) (§4) |
| T5 | Execution-critical write blocked behind analytical batch | design risk | **dedicated persistence worker + bounded queue; serialize exec-critical, batch analytical** (§4/§12) |

**Design rule:** exactly **one writer per account DB, owned by that account's runtime** (bind to `AccountOwnershipLease`). Research = snapshots, Parquet, or an **independently owned research DB** — never a conflicting RW connection to a live account DB.

## 5. Account isolation matrix (§3)

| Dimension | account01 | account02 | research | Today | Gap |
|---|---|---|---|---|---|
| Resolver | `trade.py` immutable config | `trade2.py` (off-branch) | tools/CLIs | env `CENGINE_LAKEHOUSE_ROOT` only | **no explicit account→DB binding** |
| DB file | `root01/cengine.duckdb` | `root02/cengine.duckdb` | research root | implicit via distinct roots | works but **unverified** |
| Identity manifest | — | — | — | **none** | **MUST ADD**: {verified brokerage acct id, environment, schema version, ownership} |
| Mismatch rejection | — | — | — | **none** | **MUST ADD**: reject mismatched identity *before enabling execution* |
| Cross-account fallback | must be impossible | must be impossible | n/a | not enforced in DB layer | **MUST ADD**: fail-closed, no fallback |
| Account authority | `AccountOwnershipLease.account_key` | same | n/a | exists (`runtime/account_ownership.py`) | **reuse as identity source** |

## 6. Gap analysis vs directive (section status)

| § | Topic | Status | Note |
|---|---|---|---|
| 2 | Canonical stack (DuckDB/Arrow/Parquet/Polars) | **PARTIAL** | DuckDB/Arrow/Parquet core; Polars undeclared |
| 3 | Account DB isolation + identity manifest | **NOT STARTED** | implicit root-scoping only; no manifest/mismatch guard |
| 4 | Concurrency architecture | **PARTIAL** | in-mem pattern safe; no dedicated writer/queue; `query()` RW-opens |
| 5 | Execution durability (DuckDB sink) | **NOT STARTED** | clean `JournalSink` seam ready; JSONL stays authoritative |
| 6 | Logical schema (market/reference/features/sentiment/stochastic/predictions/simulation/portfolio/optimization/risk/execution/performance/models/audit) | **PARTIAL** | many map to existing lakehouse datasets; DuckDB-native schemas absent |
| 7 | Temporal precision / PIT integrity | **PARTIAL (strong)** | ns ints + `PointInTimeFeatureStore` exist; verify DuckDB/Arrow ns round-trip |
| 8 | Analytical performance (ASOF/windows/pushdown) | **PARTIAL** | DuckDB-over-Parquet in use; no benchmark report |
| 9 | Parquet archival + manifests | **PARTIAL (strong)** | `ParquetWriter` atomic/partitioned/checksummed; archival policy + manifest schema to formalize |
| 10 | Mongo/HDF5 migration utilities | **NOT STARTED** | both sources largely legacy/optional; utilities + reconciliation to build |
| 11 | CAPOE/CASPI integration | **PARTIAL** | per-account optimization contexts; no cross-account aggregation (preserve) |
| 12 | Resource governance (threads/mem/temp) | **NOT STARTED** | DuckDB `PRAGMA` limits + queue caps to add |
| 13 | Acceptance testing | **PARTIAL** | 1235 tests green; persistence-specific suites to add |
| 14 | Deliverables | **IN PROGRESS** | this doc covers recon/audit/threat-model/isolation-matrix/plan |

## 7. Migration plan (dependency-ordered; all offline/worktree-only)

**Phase P — Preparation (design, no code behavior change)** ✅ recon done
- This report; DuckDB architecture spec; schema catalog (§6 → existing datasets crosswalk); concurrency threat model (§4 above); migration plan (this section).

**Phase A — Account-scoped DB identity (foundation for everything)**
1. `AccountDatabaseIdentity` + manifest {verified brokerage acct id, environment, schema version, owner, created_ns} persisted next to the DB.
2. Explicit account→DB path resolution bound to `AccountOwnershipLease.account_key`; **fail-closed mismatch rejection before execution enable**; no cross-account fallback. TDD.

**Phase B — DuckDB execution-durability sink (§5)**
3. `DuckDBJournalStore(JournalSink)` (transactional, WAL, idempotent on `sequence`/`client_order_id`) wired as an **added sink** on `AuditJournal` (JSONL remains authoritative; auto-backfill via init replay). Protective-exit path must not depend on it. TDD + crash/interrupt tests.

**Phase C — Native DuckDB schemas (§6) + resource governance (§12)**
4. DDL for the execution/risk/portfolio/optimization/performance/models/audit schemas; `PRAGMA` thread/memory/temp limits; dedicated persistence worker + bounded queue + backpressure + graceful shutdown + checkpointing.

**Phase D — Migration utilities (§10)**
5. HDF5→Parquet/DuckDB converter (restartable, row-count + checksum reconciliation, ns preserved, originals untouched). MongoDB decommission verifier (confirm no live data; export anything present; keep source). Reconciliation report.

**Phase E — Archival (§9) + analytical perf (§8) + integration (§11) + acceptance (§13)**
6. Archival policy + manifest schema; ASOF/window/pushdown benchmarks; per-account CAPOE query contexts; full acceptance suite (identity, cross-account rejection, conflicting-writer prevention, rollback, crash recovery, ambiguous submission, migration reconciliation, ns preservation, replay determinism, protective-exit continuity, RiskEngine regression).

**Not now (needs authorization, §15):** production migration, deleting legacy DBs, cutover, push/merge, infra purchase.

## 8. Recommended first implementation slice

**Phase A — account-scoped DuckDB identity + manifest + fail-closed mismatch rejection.** It is the foundation for schemas, the journal sink, and every isolation test; it closes the biggest §3 gap; it's pure, offline-testable code bound to the existing `AccountOwnershipLease`; and it needs no live connection, entitlement, or authorization. TDD, additive, checkpoint-committed, no safeguard weakened.

## 9. Open items to reconcile (cannot resolve from repo evidence)
- Whether any **live MongoDB data** exists anywhere (Atlas is reportedly paused) — confirm before "migration complete".
- Whether any **`.h5` archives** exist on the operator's disks (worktree has none committed) — enumerate at cutover.
- How `worktree-account2`'s `CENGINE_ACCOUNT` selector should compose with account-scoped DB paths (merge-coordination).
- DuckDB **ns-timestamp** fidelity through Arrow for the chosen column types (verify empirically in Phase A/C).
- Whether Polars' `trade.py` import is guarded (verify) and should become a declared optional extra.
