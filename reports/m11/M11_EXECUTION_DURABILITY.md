# M11.3-B — Durable Execution Acceptance and Crash-Recovery Completion

Completes the durability / recovery half of M11.3. The in-process acceptance contract validated at
`m11-execution-acceptance-validated-local` (`3e677af`) is now **durable** in the canonical
per-account DuckDB, with cross-restart idempotency, projection recovery, verified brokerage
identity, enforced quarantine, and direct native-boundary validation — all exercised against REAL
isolated databases and fresh runtime instances (including a subprocess abrupt-termination test).

Isolated worktree `m11` (branch `m11-portfolio-accounting`), built ON `m11-execution-acceptance-
validated-local` (`3e677af`) which is **unmoved**. No production service, brokerage state, account
activation, protective-order change, production DB migration, or push/merge to main. No native code
change (the native extension was not rebuilt — no correctness defect was found at its boundary).

Full regression **1811 passed / 19 skipped / 0 failed** (baseline 1775/19/0; **+36** = the new
durability tests). Ruff clean on all touched files except the 4 pre-existing ATPI E501s in trade.py
(`83688a6d`). No secrets or binary artifacts in the diff.

---

## 1. Remaining M11.3 requirements — status

| Requirement (M11.3-B §) | Status |
| --- | --- |
| Durable execution-acceptance persistence (§5) | **Done** — DuckDB `execution_acceptances` |
| Durable recovery watermarks (§5) | **Done** — scoped per-order, `execution_recovery_watermarks` |
| Cross-restart idempotency (§6/§12/§13) | **Done** — durable `already_applied` + `max(prior_cum, durable)` |
| Interrupted projection recovery (§6) | **Done** — `execution_projection_state` + `reconstruct_projections` |
| Direct native-boundary validation (§11) | **Done** — real `_cengine_native.RiskEngine` tests |
| Verified brokerage identity scoping (§4) | **Done** — acceptance key = verified DB identity, fail-closed |
| Execution quarantine enforcement (§9) | **Done** — eligibility gate blocks entries, persists across restart |
| Complete economic projection certification (§12) | **Done** — consumer traceability matrix below |

## 2. Verified account identity (§4)

`trade.py` previously scoped the acceptance ledger by the bare runtime **label**
(`getattr(self._instance, "account_id", None) or "account01"`). Replaced by
`resolve_acceptance_account_key(persistence_identity, instance)` (trade.py): the acceptance
`account_key` is the **verified, hashed brokerage identity** of the open account database —
`DatabaseIdentity.account_key` == `account_ownership_key(account_number, environment)` (SHA-256,
never exposing the raw number). Consequences:

- The acceptance identity is **exactly** the database identity, so a database/account mismatch
  fails **closed** at `AccountDatabase.bind` (`DatabaseIdentityMismatch`) before any acceptance is
  recorded. Tests: `test_db_account_identity_mismatch_fails_closed`,
  `test_incorrect_expected_account_key_fails_closed`.
- PAPER vs LIVE (same account number, different environment) never collide
  (`test_paper_live_identities_differ_for_same_account_number`); distinct accounts differ; and the
  same account authenticated by different credentials collapses to one identity
  (`test_credentials_do_not_affect_identity`) — keyed on the account number, not the API key.
- The label fallback survives only for the non-authenticated / default-off / isolated-test path
  (deterministic synthetic identity), where no durable guarantee is claimed
  (`test_label_fallback_only_without_verified_identity`).
- No complete brokerage account number is logged (the key is pre-hashed).

## 3. Durable acceptance schema (§5) and transaction boundaries

Four **additive, append-only** tables extend the canonical schema
(`cengine/persistence/schema.py`, `EXECUTION_DURABILITY_TABLES`), created by the live
`TradingDatabase._ensure_schema` and reused via the single writer (`record` / `record_many`,
`INSERT ... ON CONFLICT DO NOTHING`, transactional). No second database, no second writer.

| Table | Primary key | Purpose |
| --- | --- | --- |
| `execution_acceptances` | (account_key, client_order_id, cumulative_accepted) | the accepted economic fill fact; replay rebuilds attribution/inventory/cost basis |
| `execution_recovery_watermarks` | (account_key, scope_kind, scope_id, venue_sequence) | scoped replay watermark |
| `execution_quarantine` | (account_key, scope, event_seq) | append-only quarantine event log; latest = current state |
| `execution_projection_state` | (account_key, projection, client_order_id, cumulative_accepted) | idempotent projection-completion tracking |

**Append-only by design**: current state is a `max()` / latest-row / presence read, so there is no
in-place UPDATE and a crash can never leave a half-written row. Idempotency is the primary key +
`ON CONFLICT DO NOTHING` (verified by `test_accepted_fill_idempotent_and_cumulative`). Writes run
through the existing transactional `record`/`record_many`.

**Sequence scope (§5, explicit).** The provider `venue_sequence` orders **per order**
(`OrderManager.reconcile` validates out-of-order per `client_order_id` and treats
`venue_sequence <= last` as stale). The watermark is therefore persisted **scoped**
(`scope_kind='order'`), and an account-wide maximum sequence is **not** treated as a valid universal
replay cursor. A reconnect that resets the sequence below the per-order high-water causes those
updates to be held as stale (never double-applied); the broker **snapshot** reconciliation
(`replace_from_broker`) is the authoritative backstop that restores the true net. Tests:
`test_scoped_watermark_is_per_order`, `test_sequence_reset_after_reconnect_is_stale_safe`.

## 4. Projection recovery lifecycle (§6) and startup rehydration (§7)

Chokepoint order (`MarketEngine.reconcile_execution`): `OrderManager.reconcile` → `classify` →
**durable register (acceptance persisted BEFORE projections)** → projections, each **durably marked
applied after it runs** (`execution_projection_state`). `prior_cumulative` is seeded from
`max(OrderManager-known, durable accepted cumulative)` so a replay after restart — when OrderManager
has forgotten the order — classifies as DUPLICATE/STALE and never double-applies.

Startup recovery (`MarketEngine._recover_execution_acceptance`) runs in `run()` **between READY and
RUNNING** — after broker reconciliation (net authoritative in the PositionBook) and before new-order
eligibility (ordering is disabled in READY, so recovery cannot race entries). It calls
`reconstruct_projections` (`cengine/execution_acceptance_recovery.py`), which rebuilds strategy
attribution + inventory from durable accepted facts **bounded by the broker net** and seeds symbol
quarantine. A recovery failure keeps the engine non-RUNNING (fail-safe).

**Recovery boundary (honest).** The broker is authoritative for the **net**; durable fills supply
the **attribution** of that net. Reconstruction re-attributes *within* the net
(`PositionBook.reattribute_within_net`, enforcing the M11.1 containment invariant) and never replays
fills on top of the reconciled snapshot. A contradiction (durable attribution not contained in the
broker net — e.g. the position was externally reduced) is **quarantined, not fabricated**
(`test_recovery_quarantines_contradictory_attribution`).

Crash-interruption windows and their recovery (directive §13):

| Interruption point | Recovery |
| --- | --- |
| Before acceptance persistence | update is simply re-delivered; nothing applied |
| After durable acceptance, before projection | `incomplete_projections` detects it; reconstruct re-applies (idempotent) |
| After PositionBook, before StrategyState | per-projection marks; strategy_state rebuilt from durable facts |
| Before/within native exposure | native derives from the restored PositionBook (auto) |
| Repeated provider delivery during recovery | durable `already_applied` / `max` prior_cum → no double-apply |

## 5. Price and notional accounting (§8)

The typed `ExecutionAcceptance` now carries `cumulative_avg_price_ticks` — the **authoritative
cumulative average execution price** computed by the OrderManager cumulative-fill authority — and the
durable record stores it alongside the last-fill price. The engine records the provider's blended
average (`test_cumulative_average_price_is_authoritative_not_fabricated`:
(100·1+200·1)/2 = 150) and **does not fabricate per-lot cost basis**. Realized P&L is broker-sourced
live and reconstructed offline by FIFO in the gold lakehouse layer (see §6 matrix); it is never
invented at the acceptance boundary. Where sufficient economic detail cannot be reconstructed the
affected scope is quarantined (§9) rather than booked on a guess. The current integer-ticks
quantity representation is preserved (no fractional change this checkpoint).

## 6. Downstream consumer traceability (§12)

| Consumer | Authoritative input | Execution identity | Idempotency | Persistence | Recovery | Tests |
| --- | --- | --- | --- | --- | --- | --- |
| OrderManager | provider cumulative | client_order_id | cumulative monotonic (`reconcile`) | journaled lifecycle | re-pulled open orders from broker | existing + acceptance |
| PositionBook NET | broker snapshot | symbol | `replace_from_broker` atomic | no (RAM) | **broker-authoritative** | broker_reconciliation |
| PositionBook ATTRIBUTION | durable accepted fills | (account,coid,cum) | PK + contained-in-net | `execution_acceptances` | **rebuilt, bounded by net** | crash_recovery, native_boundary |
| StrategyState inventory | durable accepted fills | (account,coid,cum) | absolute set on recovery | via acceptances | **rebuilt from durable facts** | crash_recovery |
| Native RiskEngine | PositionBook (per-evaluate) | n/a (pull) | derived; no push | n/a | **auto from restored book** | native_risk_acceptance_boundary |
| Protective exit | PositionBook | n/a | derived | n/a | auto from restored book | existing exit-independence |
| Realized P&L | broker (live) / FIFO gold (offline) | n/a | n/a | gold Parquet | broker / offline rebuild | existing gold |
| Unrealized P&L | PositionBook mark | n/a | derived | journaled snapshot | auto | existing metrics |
| Fill counters / trade metrics | — | — | — | — | — | **N/A: no fill-derived counter** (EngineHealth) |
| Audit journal | every acceptance/update | sequence | sha256 + append-only | **JSONL+fsync** (+DuckDB replica) | authoritative replay | existing journal |
| DuckDB (durability tables) | accepted facts | PK | `ON CONFLICT DO NOTHING` | **DuckDB** | rehydrate ledger + reconstruct | durability_store, crash_recovery |
| HDF5 | market events only | n/a | n/a | optional, default-off | **N/A to execution facts** | existing (market-only) |
| Lakehouse (bronze→silver→gold) | decision/fill events | correlation id | dataset keys | Parquet (offline) | rebuilt offline | existing lakehouse |
| Portfolio intelligence / attribution | gold position_outcomes | n/a | n/a | gold Parquet | offline | existing attribution |
| Learning / telemetry | gold/silver Parquet | n/a | n/a | model artifacts | offline | existing learning |

Consumers marked **N/A** were inspected with file-level evidence (HDF5 is market-data-only and
default-off; there is no fill-derived trade counter) and are documented, not assumed validated.

## 7. Native-boundary evidence (§11)

Direct Python↔native tests against the REAL `_cengine_native.RiskEngine` (the `.so` built in the
venv), both through the production `NativeRiskAdapter` and by driving the raw engine with exposure
sourced from the fill-updated PositionBook (`tests/test_native_risk_acceptance_boundary.py`):
accepted-fill exposure reaches native **once**; a **duplicate** delivery leaves the PositionBook
unchanged so the native projection is unchanged (no double exposure); status-only and partial fills
reflect exactly once; reversal projects the signed net; a **rejected** update leaves native exposure
intact; and **restart reconstruction** yields the same native-visible position. Because native
exposure is a fresh projection of the PositionBook on every `evaluate` (the engine owns no durable
fill state), idempotent positions ⇒ idempotent native exposure — demonstrated directly, not merely
argued. No native correctness defect was found, so the extension was not rebuilt.

## 8. Quarantine enforcement (§9)

Quarantine now affects **execution eligibility**, not just the audit log. A `_quarantine_gate`
(appended to the engine's `SessionAwareEligibility.extra_checks`) blocks elective **entries** for a
quarantined symbol (`"symbol_quarantined"`) while **exits/closes are never gated** (a quarantined
position can still be reduced/flattened) and other symbols/accounts are unaffected (narrowest safe
scope). Quarantine is durable and rehydrated on restart; **release requires an explicit
authoritative-reconciliation reason** — a network reconnect alone does not clear it (the store only
changes state on an explicit `release_quarantine` call). Tests:
`test_quarantined_symbol_blocks_entry_but_not_exit`, `test_quarantine_release_restores_entry`,
`test_quarantine_survives_restart`, `test_release_requires_explicit_reason_network_reconnect_insufficient`.
Independent account operation and existing broker-side protective orders are preserved; no
speculative protective-order replacement is performed on unverified state.

## 9. Crash-recovery results (§13)

`tests/test_execution_crash_recovery.py` uses **real isolated DuckDB** and **fresh runtime
instances** (close the file, rebuild every in-memory component from persisted state — never a dict
clear): cross-restart attribution/inventory reconstruction; replay-after-restart does not
double-apply; quarantine survives restart; contradictory attribution is quarantined not fabricated;
and a **subprocess abrupt `os._exit(9)`** against an isolated DB proves the durable fact survives an
ungraceful kill and reconstructs correctly in the parent.

## 10. Schema migration evidence (§15)

- **Clean init** — a fresh DB creates all 14 canonical + 4 durability tables (`integrity_check`).
- **Migration from the M10/M11.3 schema** — a DB built with only the 14 canonical tables at the same
  `SCHEMA_VERSION` gains the 4 durability tables on open (additive `CREATE IF NOT EXISTS`), with
  existing data preserved (`test_forward_migration_adds_tables_to_legacy_db`). No coarse-version bump
  that would fail-close the open.
- **Migration registry** — a new `_V3` migration carries the same DDL (defined from the separate
  `EXECUTION_DURABILITY_TABLES` dict so `_V1`, which renders `schema.TABLES`, keeps a stable
  checksum); `apply()` returns `[... ,3]` and `validate()` passes with no drift
  (`test_migration_registry_applies_v3`). The existing `test_schema_migrations.py` remains green.
- Account-identity enforcement, single-writer, uniqueness constraints and transaction rollback are
  the existing `TradingDatabase` guarantees, exercised by `tests/test_trading_db.py` (unchanged).
- **Production databases are NOT migrated** (prohibited). No exactly-once claim is made: the store
  provides idempotent at-least-once semantics over the provider/storage boundary.

## 11. Three-lineage convergence implications (§16, read-only)

Current tips (the directive's commit refs were stale — `main` advanced past the P0 fix):

| Lineage | Tip | Note |
| --- | --- | --- |
| Main production-restoration | `main` = `56c0551` | contains the P0 DIA fix `8f24b1b` (tag `m11-p0-runtime-restored`) |
| M10 integration | `m10-canonical-integration` = `60c090d` | CASPI/CAPOE/options/news/sentiment/runtime-DI |
| M11 accounting + acceptance | `m11-portfolio-accounting` (this) | + M11.3-B durability |

- 3-way merge base = `7c1f0da`; `mb(main, m11)=7c1f0da`, `mb(m10ci, m11)=311002c`.
- `main`'s 23 commits since the root are **22 `.remember` auto-commits + one substantive commit**
  (`8f24b1b`, the P0 DIA fix); it LACKS the ~60-commit M10 integration baseline. The M10/M11 line
  carries all of M10 (+ M11) but LACKS main's P0 commit. `8f24b1b` IS an ancestor of `main`;
  `311002c` is NOT.

**Parallel DIA fix — real semantic conflict** (both edit `PositionBook.replace_from_broker`):

| Dimension | main `8f24b1b` | m11 `9155c29` |
| --- | --- | --- |
| Unattributed storage | separate `self._unattributed` dict | `Position.unattributed` field |
| Semantics | baseline **fixed at first observation** | **residual** `broker − attributed`, recomputed |
| Unexplained broker increase | **rejected** (baseline fixed) | absorbed into unattributed, guarded by `_attributed_contained` |
| Accessor | `unattributed_quantity()` | `unattributed()` |
| Execution acceptance / durability | absent | present (this lineage) |

Convergence toward M10-C.2 must be a **deliberate, reviewed merge** (pick/reconcile one unattributed
invariant; unify the accessor), **not** a fast-forward. The M11.3 acceptance layer + M11.3-B
durability are additive on top of the M11 lineage and should carry forward intact.
**No merge was performed; the active production checkout was not modified** (§16/§20).

## 12. Regression (§17)

- Full Python suite **1811 passed / 19 skipped / 0 failed** (+36 vs 1775 baseline = the new
  durability tests; every prior test preserved). The 10 `multi_account` feed-transition tests that
  pin the eligibility-check composition were updated for the appended §9 quarantine gate — a
  documented semantic addition (the gate is required; it is appended so the pre-existing gates keep
  their order and index). No test was deleted to hide a failure.
- Native-marked tests pass; DIA reproduction + original 9 acceptance tests pass.
- Ruff clean except the 4 pre-existing ATPI E501s (`83688a6d`). No secrets / binary artifacts.
- No native C++ rebuild (no defect found); the native suite runs via pytest `-m native`.

New test evidence (36): `test_execution_durability_store.py` (9), `test_execution_crash_recovery.py`
(5), `test_execution_durability_identity.py` (7), `test_native_risk_acceptance_boundary.py` (5),
`test_execution_quarantine_and_lifecycle.py` (10).

## 13. Remaining limitations (honest)

- **At-least-once, not exactly-once.** Durable idempotency makes replay safe; the provider/storage
  boundary is at-least-once and no exactly-once delivery is claimed.
- **Durable store active only when DuckDB persistence is on.** account01's default-off path keeps the
  in-memory ledger (no durable guarantee claimed there); durability is active for the identity-
  verified (account02 / persistence-on) path.
- **Strategy-attribution recovery is bounded by the broker net.** When durable attribution
  contradicts the broker net (external reduction) the symbol is quarantined rather than reconciled
  automatically — authoritative reconciliation (operator / broker evidence) is required to release.
- **OrderManager registry is not itself persisted** (open orders are re-pulled from the broker);
  durable recovery targets the economic projections (attribution/inventory/quarantine), which is
  where the cold-restart gap was.
- **Quantity representation unchanged** (integer ticks); fractional canonicalization is M11.4, out
  of scope here (§20 prohibits M11.4 expansion).

## 14. Checkpoint

Built ON `m11-execution-acceptance-validated-local` (`3e677af`, **unmoved**). New tag
`m11-execution-durability-validated-local` created only after the full independent validation above.
Exact commit/tree hashes are recorded in the commit and the handoff. No push/merge to main; no
production state touched.
