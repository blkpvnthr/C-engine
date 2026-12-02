# Runtime Initialization Sequence (DuckDB directive §3)

**Scope:** composition-root identity integration (Phase A.2) in the shared runtime
(`trade.py`; `trade2.py`/account02 reuses the same composition root — it lives on
`worktree-account2`). **Default OFF** (`CENGINE_DUCKDB_PERSISTENCE` unset) → identical
legacy behavior (authoritative JSONL + Parquet replica) per §13, until explicit cutover.

---

## Required sequence → implementation status

| # | Step | Status | Where |
|---|------|--------|-------|
| 1 | Resolve immutable account configuration | ✅ | `config_from_env()` → `EngineConfig.account_key` (`CENGINE_ACCOUNT`, default `default`), `brokerage_account_id`, `duckdb_persistence_enabled` |
| 2 | Inject account-specific credentials | ✅ (compose) | existing `ALPACA_API_KEY/SECRET`; per-account selection via `CENGINE_ACCOUNT` is the `worktree-account2` seam — no duplication here |
| 3 | Verify brokerage identity via authenticated **read-only** request | ✅ best-effort | `_engine_composition_root`: when enabled + no explicit id, `verify_brokerage_identity(TradingClient.get_account)` → `replace(config, brokerage_account_id=…)`. Failure is non-fatal (falls back to `account_key`); a genuine mismatch is caught at bind time |
| 4 | Resolve canonical brokerage environment | ✅ | `resolve_environment(ALPACA_TRADING_BASE_URL)` → `live`/`paper` |
| 5 | Acquire account-specific runtime ownership | ⚠️ **GAP (documented)** | `AccountOwnershipLease` (`cengine/runtime/account_ownership.py`) exists but is **not yet wired into `trade.py` startup** on this branch. Wiring is deferred pending the `CENGINE_ACCOUNT` selector seam (cross-branch, `worktree-account2`) so the lease `account_key` and DB `account_key` are guaranteed identical. See blocker register |
| 6 | Resolve the account-specific database path | ✅ | `resolve_account_db_path(root, account_key)` → `root/accounts/<key>/cengine.duckdb` |
| 7 | Bind + validate the database identity manifest | ✅ | `AccountDatabase.bind()` — **fail-closed** on brokerage/environment/schema mismatch, no cross-account fallback |
| 8 | Initialize persistence & recovery services | ✅ | `DuckDBJournalStore` attached to `AuditJournal` sinks in `MarketEngine.__init__`; construction-time replay = restartable backfill |
| 9 | Reconcile authoritative brokerage state | ✅ (existing) | `venue.startup_reconcile` in `MarketEngine.run()` (unchanged) |
| 10 | Initialize account-specific strategy/portfolio/risk contexts | ✅ (existing) | existing `MarketEngine.__init__` wiring |
| 11 | Evaluate execution eligibility | ✅ (existing) | `cengine/execution_eligibility.py` (preserved) |

## Fail-closed & safe-release semantics

- **Identity mismatch blocks execution:** `persistence_context_from_config` → `AccountDatabase.bind` raises `DatabaseIdentityError`, which `MarketEngine.__init__` re-raises (never swallowed) → engine does not start against another account's database.
- **Non-identity init failure degrades, never blocks:** any other persistence-init exception is logged and the engine continues on JSONL + Parquet only (the DuckDB replica is non-essential; protective exits never depend on it, §4).
- **Resource release:** the DuckDB sink is an `AuditJournal` sink, so `AuditJournal.close()` closes it on shutdown; a failed bind raises before the sink is attached, leaking nothing.

## Both entrypoints, one composition root

`trade.py` and `trade2.py` share `_engine_composition_root` / `MarketEngine` — no subprocess delegation, no duplicated runtime init. Per-account divergence is only the resolved `account_key` + credentials + DB path.

## Test & verification evidence

- `tests/test_runtime_identity.py` (14): environment resolution, read-only identity extraction, fresh/mismatch bind (fail-closed), `attach_to`, disabled→None, **end-to-end with a real `AuditJournal`** (append lands in the account-scoped DuckDB — the exact `__init__` path).
- `tests/test_engine_feed_config.py` (+2): `config_from_env` persistence-field population (default-off and enabled).
- `trade.py`: `py_compile` clean; ruff clean on changed lines; full regression **1308 passed / 19 skipped / 0 failed** with default-OFF.

## Coverage boundary (honest)

A flag-**ON** *full* `MarketEngine` construction cannot be exercised offline: the execution venue (`AlpacaExecutionVenue`) requires live Alpaca credentials. The `__init__` persistence block is a thin wrapper over `persistence_context_from_config` (fully tested incl. the AuditJournal end-to-end path), so the logic is proven; a credentialed flag-ON smoke test is deferred to the coordinated connectivity window (same external blocker as live streaming). No fabricated evidence.
