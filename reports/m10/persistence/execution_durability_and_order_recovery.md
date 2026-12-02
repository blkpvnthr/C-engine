# Execution Durability & Order-Lifecycle Recovery Assessment (directive §5)

**Phase:** B.2. **Principle:** extend the order lifecycle *where necessary* — not surgery on
the critical submit path. The existing `AuditJournal` already provides most of §5's durable
lifecycle; B.2 adds the DuckDB-side recovery projection and documents the guarantees.

---

## 1. Durable order-intent *before* external submission — already satisfied

`OrderManager.submit` (`order_manager.py`) journals lifecycle events through `on_audit`
**before** calling the venue:

| order_manager.py | event | relative to `venue.submit` |
|---|---|---|
| `:416` | `created` (intent recorded) | before |
| `:421` | `risk_pending` | before |
| `:455` | `approved` | before |
| `:458` | `submitting` | **immediately before** `:461 venue.submit` |

`_audit_order` (`trade.py:2625`) calls `self.journal.append("order_event", …)`, which
**fsyncs the authoritative JSONL and computes a sha256 before returning** (`journal.py:47-50`).
So the order intent is durably recorded before any external order leaves the process — and,
with DuckDB persistence enabled, transactionally mirrored into the account DB by the sink.

## 2. "Durable recording failure prevents new submissions" — holds for discretionary orders

If the authoritative JSONL append fails (I/O error), `journal.append` raises → `_audit`
raises → `submit` aborts **before** `venue.submit`. No order is sent when its intent could
not be durably recorded. The DuckDB replica is deliberately **non-blocking** (its `write`
never raises, §4), so the replica can never *block* a submission — durability is gated on the
authoritative journal, exactly as the directive intends.

## 3. Protective exits independent of analytical writes

Protective-exit closes route through the same `OrderManager`, but their durability depends on
the **authoritative JSONL**, never on the DuckDB analytical replica (whose `write` is
swallow-and-record). A DuckDB failure cannot block a protective exit.

## 4. Stable ids, idempotency, no cross-API atomicity assumption

- **Stable client order ids:** caller-supplied or `uuid4` (`order_manager.py:366`); carried end-to-end.
- **Idempotent submission:** `DuplicateClientOrderId` guard (`:405`); `reconcile` is idempotent.
- **No cross-API atomicity:** intent is journaled *before* the external call; a crash in the
  gap leaves an `submitting` record with no terminal status → classified **ambiguous** and
  reconciled against the broker before any retry (never blindly resent).

## 5. Recovery of partial lifecycles — `ExecutionOrderStore` (new)

`cengine/persistence/order_store.py` projects the DuckDB order-event stream into per-order
current state (latest status by authoritative `sequence`):

- `in_flight()` — non-terminal orders (status ∉ {risk_rejected, filled, canceled, rejected,
  expired} and ≠ error) whose lifecycle must be recovered on restart.
- `ambiguous_submissions()` — orders stuck at `submitting` (venue.submit issued, no confirmed
  outcome) → **must be reconciled against the broker before retry**.

Read-only, additive, account-scoped, off the critical path. 7 tests incl. a drift-guard that
`TERMINAL_STATUS_VALUES` matches `order_manager.TERMINAL_STATUSES`, plus end-to-end projection
over events routed through a real `AuditJournal` → DuckDB sink.

## 6. Tested failure points

| When failure occurs | Behavior | Evidence |
|---|---|---|
| before submission (durable record fails) | submit aborts; no external order | journal fsync raises → `_audit` raises (§2) |
| after `submitting`, before ack (crash) | `submitting` persisted, no terminal → **ambiguous**; reconcile before retry | `test_ambiguous_submissions_are_stuck_at_submitting` |
| during fill processing | event stream reflects latest; projection recovers state | `test_project_reconstructs_latest_status_per_order` |
| during DuckDB commit / process kill | WAL recovery of committed rows | `test_wal_recovery_after_abrupt_termination` (Phase B) |

## 7. Deferred (documented, not fabricated)

- **Startup broker-reconcile-before-retry wiring** (consume `ambiguous_submissions()` → query
  the broker → reconcile → only then permit retry) needs **live credentials** and the
  running-engine context → deferred to the coordinated credentialed window. The data layer
  (`ExecutionOrderStore`) is complete and tested now.
- A **materialized `execution.orders` table** (vs. the current on-read projection) is Phase C
  schema work; the projection is correct and sufficient for recovery today.
