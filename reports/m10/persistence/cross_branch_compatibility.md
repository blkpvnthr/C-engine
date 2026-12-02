# M10 Cross-Branch Compatibility Crosswalk — `worktree-M10` (DuckDB persistence) vs `worktree-account2` (multi-account foundation)

**Method:** READ-ONLY git inspection (`git show <ref>:<path>`, `git diff`, `git merge-base`, `git ls-tree`). No worktree modified. Date 2026-12-02. Key claims independently re-verified by this session (persistence-package overlap, `account_db.py` identity).

## Commit anchors
| Ref | Commit | Subject |
|---|---|---|
| `worktree-M10` tip | `4aa40c4` | Phase B.2 durable order-lifecycle store |
| `worktree-account2` tip | `e3d23e1` | M10 Stage 7: overnight + composable execution-eligibility gates |
| **merge-base(M10, account2)** | **`c789c37`** | common M10 baseline |
| merge-base(account2, fix/session-aware) | `0645509` (= fix tip) | **`fix/session-aware-execution-eligibility` is fully contained in account2, absent from M10** |

## Summary verdict
Both branches diverge from `c789c37`. **`worktree-account2` is the authoritative account-identity + session/feed/overnight branch AND already carries a complete DuckDB persistence package.** `worktree-M10` built a parallel persistence stack. They are reconcilable (shared, identical identity foundation) but have real conflicts.

**VERIFIED overlap in `cengine/persistence/` — both branches have:** `account_db.py` (**byte-identical**), `duckdb_journal.py` (**different designs — ADD/ADD conflict**), `schema.py` (**different**), plus account2-only `trading_db.py`. `cengine/runtime/account_ownership.py` is byte-identical on both.

- account2 `duckdb_journal.py` = `DuckDBJournalSink` → writes `runtime_audit_events` via `TradingDatabase`; idempotent on `(account_key, sequence)`.
- M10 `duckdb_journal.py` = standalone `DuckDBJournalStore` with integrity/conflict/gap/watermark semantics; idempotent on `(account_key, journal_id, sequence)`.

## Per-concern crosswalk
| Concern | worktree-M10 (4aa40c4) | worktree-account2 (e3d23e1) | Status |
|---|---|---|---|
| `CENGINE_ACCOUNT` selector | inline `EngineConfig.account_key=_env_str("CENGINE_ACCOUNT","default")`; NOT fail-closed | `cengine/instance_config.py` validates vs `("account01","account02")`, fail-closed, per-account cred isolation (`ALPACA_API_KEY2`, zero fallback) | **CONFLICTING — account2 authoritative** |
| Per-account credentials | none (single global key pair) | full isolation + masked repr | **account2 authoritative** |
| Verified brokerage identity | `runtime_identity.verify_brokerage_identity` (best-effort, DuckDB-gated) | `execution.py::AccountIdentity.fetch_account_identity` (wired) | OVERLAPPING/compatible |
| `AccountOwnershipLease` wired? | file present (identical), NOT wired | identical lease present but superseded by wired `RuntimeOwnershipGuard` (`cengine/runtime_ownership.py`, account2-only) | account2 superior |
| `account_db.py` DB-identity binding | fed raw `CENGINE_ACCOUNT` string | fed `account_ownership_key(verified_account_number, env)` (hashed) | **file identical; the account_key fed to it CONFLICTS (semantic)** |
| composition root | adds optional DuckDB persistence block | adds instance selection + ownership guard + identity mismatch refusal + `_build_database_identity` | **OVERLAPPING/CONFLICTING (superset = account2)** |
| `trade2.py` | absent | present (pins `CENGINE_ACCOUNT=account02` then delegates to shared `trade.main`) | account2-only, compatible |
| `execution_eligibility.py` | absent | Stage-7 extended (overnight gates) | account2-only |
| `OrderManager` / `journal.py` / native RiskEngine | unchanged from base | unchanged from base | shared/compatible |
| account-scoped persistence | `<lakehouse>/accounts/<CENGINE_ACCOUNT>/cengine.duckdb` | per-account namespaced `state_dir`/`lakehouse_root`; `<state_dir>/accounts/<hash>/cengine.duckdb` | **CONFLICTING scoping** |
| crypto/multi-asset, `order_store.py`, `runtime_identity.py`, DuckDB `resources.py` | M10-only | absent | M10-only (valuable to port) |

## Hazards (diffs measured from merge-base `c789c37`)
- **`trade.py`** edited on both (M10 +72/−2; account2 +442/−32) → guaranteed textual conflicts in `EngineConfig`, `config_from_env`, `_engine_composition_root`, journal-sink block.
- **`cengine/persistence/duckdb_journal.py`** ADD/ADD, incompatible designs.
- **Semantic:** same `AccountDatabase` fed different `account_key` derivations → divergent on-disk paths + identity tuples. Must be *reconciled*, not merged.

## Recommended integration (prior directive §8 "isolated integration worktree off a verified baseline")
Replay M10's engine internals **onto account2** (account2 identity model is the floor):
1. `git worktree add -b integration/m10-persistence-on-account2 <path> worktree-account2`.
2. Verify shared foundation identical (`account_db.py`, `account_ownership.py`) — confirmed today.
3. Port M10-only value: crypto/multi-asset modules, `order_store.py` (durable order-lifecycle recovery), DuckDB journal **integrity/conflict/gap/watermark semantics** folded onto account2's `TradingDatabase`/`DuckDBJournalSink`; `resources.py`.
4. Resolve `duckdb_journal.py` ADD/ADD → keep account2's `TradingDatabase`-backed sink as canonical; graft M10's integrity semantics.
5. Resolve `trade.py` by hand on account2 base; **drop M10's raw-`CENGINE_ACCOUNT` account_key path**; re-express `duckdb_persistence_enabled` via account2's toggle.
6. **Single account-key authority = `account_ownership_key(verified_account_number, env)`** everywhere (ownership guard + DB agree).
7. Run the **union** of both test suites; all green before integration.

## account2 identity is authoritative — binding chain to preserve
```
CENGINE_ACCOUNT → account_id_from_env() → resolve_instance_config() (fail-closed creds, namespaced roots)
  → fetch_account_identity() (read-only GET /v2/account) → verified account_number
    → account_ownership_key(account_number, env)   [the ONE non-secret account_key]
      ├─ RuntimeOwnershipGuard(account_key=…)       (exclusive lease)
      └─ _build_database_identity → DatabaseIdentity(account_key=…) → AccountDatabase.bind()
           → <state_dir>/accounts/<safe(account_key)>/cengine.duckdb  (fail-closed on mismatch)
```
M10 must NOT introduce a second identity mechanism; its `EngineConfig.account_key` string path is a placeholder to be replaced by account2's derivation at integration.
