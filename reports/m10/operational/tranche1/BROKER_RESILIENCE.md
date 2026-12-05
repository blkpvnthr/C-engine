# Broker-Connectivity Resilience Correction (M10-O.2 §7–§10)

A narrowly-scoped correction to the runtime reconciliation shutdown weakness, performed in the
isolated canonical worktree derived from the frozen release (`9b1703d`, unmoved). Pre-correction
checkpoint: `m10-canonical-precorrection-local` (`af7327b`).

## 1. Root cause (evidence)
account01's last journal entry (~Dec 2 17:53) was
`runtime reconciliation failed: <urlopen error [Errno 8] nodename nor servname provided, or not known>`
— a **transient DNS resolution failure** during broker reconciliation.

## 2. Existing (pre-correction) behavior
`MarketEngine._reconciliation_loop` caught **any** exception → `kill_switch()` + `raise` → the whole
engine shut down. A single momentary DNS/network blip was therefore fatal, with **no retry/backoff**
and no distinction between a transient connectivity error and an authoritative broker-state problem.

## 3. Failure classification (`cengine/broker_resilience.classify_failure`)
| Class | Triggers | Action |
|---|---|---|
| **TRANSIENT** | `socket.gaierror` (DNS); `TimeoutError`/`ConnectionError`/`ConnectionResetError`; OSErrno 8/11/51/54/60/61/64/65; HTTP 408/425/429/500/502/503/504; message markers ("nodename nor servname", "name or service not known", "timed out", "connection reset", …) | bounded retry + backoff |
| **AUTHORITATIVE** | HTTP 400/401/403/404/409/422; markers ("identity mismatch", "unauthorized", "position/state disagreement", …); **any unknown error (fail-closed default)** | immediate FAILED_SAFE (no retry) |

Unknown errors default to AUTHORITATIVE so nothing is retried indefinitely or drives a speculative
replacement.

## 4. Retry policy (`RetryPolicy`)
Bounded exponential backoff with full jitter (50–100% of the raw delay) + an overall deadline budget.
Defaults (env-overridable): `max_retries=5` (`CENGINE_RECONCILE_MAX_RETRIES`), `base_delay=1s`
(`…BASE_DELAY_S`), `max_delay=30s` (`…MAX_DELAY_S`), `deadline=120s` (`…DEADLINE_S`). A provider
`Retry-After` header (429/503) overrides the computed backoff. Clock + jitter are injectable → tests
are fully deterministic.

## 5. Fail-closed recovery state machine (`ReconciliationRecovery`)
```
HEALTHY ──transient fail──▶ DEGRADED ──retry──▶ RECOVERING ──attempt──▶ RECONCILING ──success──▶ HEALTHY
   │                                                                                          ▲
   └───────────────── authoritative error OR retry budget exhausted ──▶ FAILED_SAFE ──────────┘ (terminal; kill_switch)
```
- **New-order submission is SUSPENDED in every non-HEALTHY state** via an appended eligibility
  extra-check (`_connectivity_gate`). The gate is a **no-op in HEALTHY**, so normal operation
  (including account01) is unchanged; it applies to both accounts (shared runtime).
- **Exits are NEVER gated** (the eligibility contract short-circuits exit sides before extra-checks),
  so protective risk reduction always proceeds.
- Execution eligibility is restored **only after a successful AUTHENTICATED reconciliation** returns
  the machine to HEALTHY — a bare network reconnect does not restore it.
- Backoff waits are **stop-aware** (shutdown during backoff exits promptly).

## 6. Order-lifecycle guarantees (§9)
- Existing **broker-side protective orders are never cancelled** as a recovery action.
- **No speculative replacement** orders are issued while degraded (new orders suspended).
- Local position state is **not assumed authoritative** during degradation; ambiguous/unknown
  outcomes are AUTHORITATIVE → FAILED_SAFE, forcing explicit reconciliation before any action.
- The recovery machine **issues no orders itself** (no submit/cancel/replace surface).
- The native **C++ RiskEngine remains the mandatory execution authority** throughout.
- Market-data ingestion/analytics continue during degradation (the gate is execution-eligibility,
  not an ingestion gate).

## 7. Fault-injection results (§10) — `tests/multi_account/test_broker_resilience.py`
**22 passed** (deterministic clocks, no network, no brokerage mutation), covering all 20 scenarios:
transient DNS→recovery; repeated DNS→FAILED_SAFE; timeout; reset; 429+Retry-After; 5xx→recovery;
deadline-budget exhaustion; 401/403→FAILED_SAFE; identity mismatch; position disagreement; ambiguous
unknown→fail-closed; partial-fill suspension; protective-exit-never-gated; recovery-issues-no-orders;
execution-suspended-until-reconciled; concurrent-account isolation; shutdown-during-backoff;
persistence-untouched; gates-ordering-not-ingestion; ReadOnlyExecutionVenue-blocks-in-every-state.
Plus an **engine-integration** test driving the real `_reconciliation_loop` through
degrade→retry→recover (no crash, eligibility restored on HEALTHY).

## 8. Remaining limitations
- While brokerage connectivity is unavailable, protective-order **monitoring** cannot confirm fills;
  existing broker-side protective orders remain in force, but local confirmation is deferred until
  reconciliation resumes. Documented, not newly solved here.
- The final per-iteration reconciliation sleep remains a plain interval sleep (bounded; stop-aware
  backoff covers the failure path).
- The correction classifies errors heuristically (type + HTTP status + message markers); exotic
  provider error shapes default to AUTHORITATIVE (fail-closed) by design.

## 9. Recovery / rollback
- Rollback the correction: `git reset --hard m10-canonical-precorrection-local` (`af7327b`), or the
  frozen release `git reset --hard m10-canonical-release-frozen-local` (`9b1703d`).
- Validated tag: `m10-canonical-resilience-validated-local` (created after full validation).
- `m10-canonical-release-frozen-local` is preserved, unmoved.

## 10. Gate reassessment (resilience-relevant)
- **G18** (emergency controls): reinforced — connectivity degradation suspends new exposure while
  preserving protective exits, complementing the per-account emergency controls.
- **G19** (operational concurrency/resilience): 22 deterministic fault-injection tests + engine
  integration; combined regression 1,755 passed / 19 skipped / 0 failed.
- G8–G15 unaffected by the correction except that reconciliation no longer fatally stops on a
  transient feed/broker blip.
