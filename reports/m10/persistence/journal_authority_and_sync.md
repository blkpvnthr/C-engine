# Journal Authority, Replication, Synchronization & Recovery Specification

**Component:** `cengine/persistence/duckdb_journal.py` (`DuckDBJournalStore`)
**Directive:** DuckDB Persistence §4 (execution durability)
**Status:** IMPLEMENTED (replica). NOT promoted to authoritative — see promotion gates.

---

## 1. Authority model

| Role | Store | Guarantees |
|---|---|---|
| **Authoritative** | `AuditJournal` → append-only **JSONL** (`cengine/journal.py`) | per-record `sha256`, strictly monotonic `sequence`, `fsync` on every append, checksum-verified read, gap-checked load |
| **Durable replica** | `DuckDBJournalStore` (this spec) | transactional, idempotent, integrity-checked, account/journal-scoped mirror |
| Analytical replica | `ParquetJournalStore` | batched, atomic Parquet replica |

**Rule:** during the migration and validation period, **JSONL remains the single source of truth.** DuckDB is a transactionally maintained replica. There are **never two authoritative execution journals** (directive §4). Promotion of DuckDB to authoritative requires the gates in §6 **and explicit production-cutover authorization** (not granted).

## 2. Identity & uniqueness scoping

Every record is uniquely keyed by **`(account_key, journal_id, sequence)`** — the PRIMARY KEY of `audit_journal`. `account_key` is the non-secret account id shared with `AccountOwnershipLease`; `journal_id` identifies the logical journal (e.g. `audit`). This makes a record's identity account-scoped: two accounts' journals cannot collide even in the same file, and the same record replayed any number of times resolves to one row.

## 3. Replication / ingestion semantics

`write(record)` is the resilient `JournalSink` method invoked by `AuditJournal` (after the authoritative JSONL `fsync`). `ingest(record)` is the strict core:

1. **Integrity:** recompute the canonical `sha256` (identical scheme to `AuditJournal.append`) and compare to `record["sha256"]`. Mismatch → `JournalIntegrityError`.
2. **Idempotency / conflict:** look up the PK.
   - absent → INSERT + advance watermark (one transaction).
   - present, same `sha256` → **idempotent no-op** (`duplicate`).
   - present, different `sha256` → `JournalConflictError`; the stored row is **never overwritten**.
3. **Gap:** if `sequence > watermark + 1` (and watermark > 0) → `JournalGapError`.

All of (2)/(3) run inside an explicit `BEGIN…COMMIT`/`ROLLBACK` transaction.

**Resilient path:** `write` wraps `ingest`; integrity/conflict/gap rejections and any unexpected error are recorded to the `journal_conflicts` diagnostics table (and set `degraded`) and **never raised into the journal path** — protective exits and the critical path do not depend on this replica (directive §4). Rejections are **recorded, not silently ignored**.

## 4. Synchronization & restartable backfill

`journal_sync_watermark(account_key, journal_id, last_sequence, updated_ns)` holds the durable high-water mark. Because ingestion is idempotent, `AuditJournal`'s construction-time replay of the entire JSONL into a fresh sink is a **safe, restartable backfill**: already-present records resolve to `duplicate`, new records insert and advance the watermark. A backfill interrupted midway resumes correctly on the next construction.

## 5. Recovery

- **Transactional durability:** each `ingest` commits; committed rows survive process termination via DuckDB's WAL. Verified by `test_wal_recovery_after_abrupt_termination` (child process `os._exit(0)` after COMMIT, no clean close → row recovered on reopen).
- **Reopen consistency:** verified by `test_durable_across_reopen`.
- **Diagnostics:** `conflicts()` and `degraded` expose rejected/anomalous records for recovery review.

## 6. Promotion gates (NOT satisfied — DuckDB stays a replica)

Per directive §4, DuckDB is **not** promoted to authoritative merely because unit tests pass. Required first:
complete historical reconciliation · crash-recovery validation · order-lifecycle recovery validation · duplicate-order prevention · failure-injection testing · account-isolation validation · operational rollback capability · **explicit production cutover authorization**.

Until all are satisfied, JSONL is authoritative and DuckDB is a transactionally maintained analytical replica.

## 7. Test evidence

`tests/test_duckdb_journal.py` (11 tests): persist, idempotent duplicate, reopen durability, ns-precision (BIGINT), AuditJournal-sink + idempotent backfill, integrity rejection, conflict rejection (strict + resilient-recorded), sequence-gap detection, WAL crash recovery, account-scoping isolation.
