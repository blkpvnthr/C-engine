# M11.3 — Canonical Execution Acceptance, Idempotent Accounting and Durable Recovery

Validated checkpoint. A single authoritative execution-acceptance contract now validates, classifies
and **accepts** every execution update **before any economic state changes**, so duplicate / stale /
status-only / malformed updates can no longer modify positions, strategy ownership, native risk,
protective state, P&L, metrics or analytical records. Isolated worktree `m11` (branch
`m11-portfolio-accounting`), based at the prior M11 checkpoint `m11-accounting-remediation-local`
(`9155c29`). No production service, brokerage state, native binary, or other worktree touched. No
risk control weakened. No push/merge to `main`.

Full regression: **1775 passed / 19 skipped / 0 failed** (baseline was 1766/19/0). The **+9** is
exactly the new `tests/test_execution_acceptance.py`; the 3 `test_reconcile_execution_strategy_id.py`
tests were rewritten in place under a documented semantic correction (see §Regression).

---

## 1. Gap addressed

Before M11.3, `MarketEngine.reconcile_execution` applied economic effects straight from the **raw
provider fields** of each update:

```python
order = await self.order_manager.reconcile(update)
self.portfolio.apply_execution(order, update)        # used update.last_fill_quantity
self.strategy_state.reconcile(order, update)         # used update.last_fill_quantity
```

`OrderManager.reconcile` is already the canonical cumulative-fill authority — it computes
`fill_delta = update.cumulative − order.cumulative` and rejects regressions, over-fills and
out-of-order updates (`order_manager.py:544–606`). But the **downstream economic consumers** did not
consume that authority: they re-derived the delta from `update.last_fill_quantity`. A provider that
re-delivers a fill (reconnection snapshot, at-least-once replay, cancel/fill race) carries a
*repeated* `last_fill_quantity` with an *unchanged* cumulative. `OrderManager` correctly treats it as
a no-op (`fill_delta == 0`), but `apply_execution`/`reconcile` would re-apply `last_fill_quantity`
anyway — **double-applying a position and strategy-inventory effect that the order book already
recorded as not-new.** A malformed update raising `ReconciliationError` also propagated out of the
reconciliation loop and could tear down the engine (and its independent protection).

M11.3 closes both: a typed acceptance derived from the **accepted cumulative before vs after**
`OrderManager.reconcile`, applied at one chokepoint, with malformed updates quarantined rather than
fatal.

## 2. Affected economic-state consumers (inventory)

Economic state that an execution update can touch, and how each is now gated behind acceptance:

| Consumer | Pre-M11.3 input | Post-M11.3 |
| --- | --- | --- |
| `PositionBook` net + strategy ownership | raw `last_fill_quantity` | `apply_accepted_fill(incremental)` only on `ACCEPTED_FILL` |
| `StrategyStateBook` inventory | raw `last_fill_quantity` | `reconcile_accepted(incremental)` only on `ACCEPTED_FILL` |
| Legacy strategy notification (`strategies.on_position`) | every reconcile | only on `ACCEPTED_FILL` (non-`StrategyName` routing ids still skipped) |
| Native C++ `RiskEngine` exposure | derived from `PositionBook` | unchanged authority; now idempotent because `PositionBook` is (see §9) |
| Protective state / protective-exit ownership | M11.5 reducing allocation | unchanged; still only reached via an accepted fill |
| Audit journal | `execution_update` | adds `execution_acceptance` provenance record per update |
| Order lifecycle (`track_order`) | implicit in apply | explicit on every non-fill outcome (status/duplicate/stale) |

## 3. Typed acceptance contract (§4)

`cengine/execution_acceptance.py` (NEW, ruff-clean). `ExecutionOutcome` ∈
`{ACCEPTED_FILL, ACCEPTED_STATUS_ONLY, DUPLICATE, STALE, REJECTED}`. `ExecutionAcceptance` is a frozen
slotted dataclass carrying the account-/order-/execution-scoped identity plus the **authoritative
incremental economic magnitude** (`incremental_quantity ≥ 0`, signed downstream by `side`), the
accepted cumulative, price/time/sequence and a structured `reason`. `is_economic_fill` is true **only**
for `ACCEPTED_FILL` with `incremental_quantity > 0` — *the contract never infers a new economic fill
from a FILLED / PARTIALLY_FILLED status alone* (directive §4), only from a cumulative increase.

`classify_acceptance(*, account_key, update, prior_cumulative, order_after, prior_status, error)`:

- `error is not None` → `REJECTED` (reason = the `ReconciliationError` text).
- `incremental = order_after.cumulative − prior_cumulative`; `> 0` → `ACCEPTED_FILL`.
- `incremental < 0` → `STALE` (defensive; `OrderManager` rejects regressions first).
- `incremental == 0` + status advanced → `ACCEPTED_STATUS_ONLY`.
- `incremental == 0` + repeated priced last-fill with a sequence → `DUPLICATE`.
- otherwise → `ACCEPTED_STATUS_ONLY`.

## 4. Fill-delta semantics (§5)

The incremental is derived from the **provider cumulative contract reconciled against previously
accepted state**, not re-computed in a competing pipeline. `OrderManager.reconcile` remains the single
arithmetic authority (first/partial/final fills, duplicate suppression, out-of-order rejection,
cumulative-regression rejection, cancel/fill race). The acceptance layer reads the accepted cumulative
**before** (`snapshot`) and **after** that call and takes the difference. Consequences, each covered by
a test exercising the real `OrderManager` (not a stub):

- First / multiple partial / final fills → incrementals that sum to the total.
- Exact replay of an already-accepted fill → `DUPLICATE`, zero economic effect.
- Out-of-order / lower-sequence → `DUPLICATE`/`STALE`, ignored.
- Reconnection snapshot re-delivering the cumulative → no new economic fill.
- Cumulative regression (moves backwards) → `ReconciliationError` → `REJECTED` + quarantined; prior
  economic state untouched.

## 5. Account-scoped execution identity (§6)

`ExecutionAcceptanceLedger` is keyed by `(account_key, client_order_id)`. The engine resolves
`self._acceptance_account_key = getattr(self._instance, "account_id", None) or "account01"` once at
construction, so identical client/strategy/venue identifiers in **account01 vs account02** and
**PAPER vs LIVE** never collide. `already_applied(account, coid, cumulative)` returns true for one
account and false for another with the same `coid` — the idempotency boundary is the account, proven
by `test_account_scoped_identity_isolation`.

## 6. Durable acceptance state + recovery watermarks (§7) — scope & honesty

Implemented **in-memory** this checkpoint: per-`(account, order)` accepted cumulative, a per-account
monotonic `watermark` (max accepted `venue_sequence`), and a quarantine set. `register()` advances
cumulative only on an increase and never records economic state for a `REJECTED` update (it goes to
quarantine). `already_applied()` is the idempotent-recovery predicate a post-restart replay consults
before applying an effect. `ExecutionAcceptance.as_record()` emits the exact provenance tuple a
durable store needs.

**Not yet durable across process restart.** Per the directive's explicit caution — *"Do not claim
exactly-once delivery where the provider/storage boundary only supports at-least-once"* — this report
does **not** claim exactly-once. The ledger provides **idempotent at-least-once** semantics within a
running process; persisting it to the canonical per-account DuckDB (schema `execution_acceptance`
mirroring `as_record()`, plus a `recovery_watermark(account_key, venue_sequence)` row) and rehydrating
it on startup is the documented next increment (see §Limitations). No DuckDB schema was created or
migrated in this checkpoint (prohibited: production DB migration).

## 7. Ownership invariant preservation (§8) and allocation (§9/§10)

The M11.1 invariant `quantity == sum(strategy_quantities) + unattributed` is preserved: economic
effects still flow through `PositionBook`'s M11.5 `_allocate_fill`, now reached **only** via
`apply_accepted_fill` on an accepted fill. The raw `apply_execution` and shared `_apply_signed` were
refactored so there is **exactly one economic-application code path** (`_apply_signed`), eliminating
drift between the legacy and accepted paths. Reducing fills still reduce existing exposure
(own → unattributed → others) rather than fabricating `protective_exit = −N`; protective-exit and
cross-strategy allocation are unchanged and still only reachable through an accepted fill. The
original DIA divergence remains fixed **through the acceptance path**
(`test_dia_defect_fixed_through_acceptance_path`).

## 8. Downstream projection idempotency (§10) and native authority (§11)

`StrategyStateBook.reconcile_accepted` applies the canonical incremental (not raw last-fill), so
duplicate/stale updates cannot double-count strategy inventory; `record_rejection` counts a rejected
order with **no** economic effect. The native C++ `RiskEngine` remains the mandatory exposure
authority and is **unchanged** — it derives exposure from `PositionBook`, which is now idempotent, so
a duplicate execution event cannot produce duplicate native exposure **without any native code
change** (satisfying §11 at the Python boundary). No native rebuild was required or performed.

## 9. Crash-recovery boundary (§12) — honest scope

Within a process, acceptance is idempotent across all consumers at the chokepoint. A full
crash-recovery proof across restart (rehydrate ledger from DuckDB → replay provider backlog →
assert no double-apply) depends on the durable persistence of §6 and is **documented as the next
increment, not claimed complete** here. This is called out explicitly rather than asserted.

## 10. Persistence / schema changes (§14)

**None this checkpoint.** No DuckDB schema created, altered or migrated; no Parquet/artifact written;
no Mongo/HDF5 touched. The only persistence surface changed is the in-process audit journal, which
now also receives an `execution_acceptance` record per update (additive; same `JournalSink` seam).

## 11. Regression (§13 mapping, §16 results)

Full suite **1775 passed / 19 skipped / 0 failed** in ~50s. Ruff clean on all six touched files;
the only `trade.py` ruff findings are the 4 pre-existing ATPI E501s (lines 2766/2768/2823/2824,
commit `83688a6d`) — none in the M11.3 region. No secrets or binary artifacts in the diff.

The §13 requirements are satisfied by tests that **exercise the real runtime components**
(`OrderManager.reconcile`, `classify_acceptance`, `ExecutionAcceptanceLedger`,
`PositionBook.apply_accepted_fill`, `StrategyStateBook.reconcile_accepted`) composed exactly as the
engine chokepoint composes them — not standalone-helper tests (directive §13):

| §13 requirement | Test |
| --- | --- |
| Initial / final accepted fill | `test_initial_accepted_fill` |
| Duplicate delivery does not double-apply | `test_duplicate_fill_does_not_double_apply` |
| Status-only update, no economic effect | `test_status_only_update_has_no_economic_effect` |
| Multiple partial fills → canonical incrementals | `test_multiple_partial_fills_sum_to_total` |
| Stale / out-of-order ignored | `test_stale_out_of_order_update_ignored` |
| Cumulative regression → rejected + quarantined | `test_cumulative_regression_is_rejected_and_quarantined` |
| Long→short reversal via accepted fills | `test_reversal_via_accepted_fills` |
| Account-scoped identity isolation (acct01/02, PAPER/LIVE) | `test_account_scoped_identity_isolation` |
| Original DIA defect fixed through acceptance path | `test_dia_defect_fixed_through_acceptance_path` |
| Real-engine chokepoint: accepted fill notifies owning strategy | `test_reconcile_legacy_strategy_notifies_coordinator`, `..._regime_intelligence_...` |
| Real-engine chokepoint: non-`StrategyName` routing id (protective_exit) never crashes / never notifies | `test_reconcile_protective_exit_does_not_crash_and_skips_coordinator` |

Supporting existing regression (unchanged, still green) that the acceptance layer builds on:
`test_broker_reconciliation.py` (3), `test_portfolio_unattributed.py` (10),
`test_execution_reconciliation.py` (7), `test_execution_exit_independence.py` (4).

**Documented semantic correction (directive §16 — "preserve existing tests unless a documented
semantic correction requires rewriting them").** `test_reconcile_execution_strategy_id.py` asserted
the engine's reconcile behaviour under the **old** signature (apply on every reconcile, minimal mocks
for the pre-M11.3 contract). M11.3 changes that contract: the owning strategy is notified **only on an
accepted economic fill**, through the acceptance ledger. The three tests were rewritten to the
corrected contract — same intents preserved (protective_exit skips the coordinator; turtle and
regime_intelligence notify with the post-fill quantity) — because the behaviour they pinned is the
behaviour M11.3 deliberately corrects. No test was deleted to make a failure disappear.

## 12. M10-C.2 convergence and the merge hazard

M11.3 sits on the same lineage as the M11.0–M11.2/M11.5 accounting remediation, which is a **parallel
fix of the same DIA defect** already landed on `main` as `8f24b1b`
(tag `m11-p0-runtime-restored`, memory `m11-p0-runtime-restored-main`). That main commit fixed the
`replace_from_broker` divergence directly; this worktree's lineage fixes it via explicit unattributed
accounting + atomic reconciliation + (M11.3) the acceptance contract. **These are two fixes of one
defect on two lineages — a real merge hazard.** Convergence toward M10-C.2 must reconcile them as a
deliberate, reviewed merge (range-diff the two `replace_from_broker` histories), **not** a
fast-forward; the M11.3 acceptance layer is additive on top and should carry forward intact. This
checkpoint does not attempt that reconciliation (prohibited: push/merge to `main`).

## 13. Limitations / remaining M11.3 depth (honest)

Done: typed contract; canonical cumulative-derived incremental; chokepoint integration across all
in-process economic consumers; account-scoped in-memory idempotency + watermark + quarantine;
engine-crash-safety on malformed updates; full regression green.

Deferred, explicitly **not** claimed complete:

- **Durable watermark persistence (§7)** — ledger is in-memory; DuckDB `execution_acceptance` +
  `recovery_watermark` tables and startup rehydration are the next increment. No exactly-once claim.
- **Cross-restart crash-recovery proof (§12)** — depends on the above.
- **Native-boundary dedup test (§11)** — argued structurally (native derives from an idempotent
  `PositionBook`); a direct native-exposure dedup assertion would require a native harness, out of
  scope for a no-native-change checkpoint.
- **Persistence validation (§14)** — n/a this checkpoint (no schema changed by design).

Per directive §18/§19: no expansion into M11.4; integration completed across all affected in-process
economic-state consumers before declaring M11.3 complete (not stopped at a standalone classifier).

## 14. Checkpoint

- Branch `m11-portfolio-accounting`, worktree `m11`, based at `m11-accounting-remediation-local`
  (`9155c29`) — **which is NOT moved**.
- New tag on the M11.3 commit: `m11-execution-acceptance-validated-local` (created only after the
  independent full-regression validation above).
- No production service interruption, brokerage mutation, real-money execution, account activation,
  protective-order modification, risk-control change, DB migration/deployment, or push/merge to main.
