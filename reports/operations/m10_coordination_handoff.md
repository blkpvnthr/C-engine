# M10 Coordination Handoff — Session-Aware Execution Correction

**Directive:** C-Engine — Session-Aware Execution Correction and Duplicate Runtime Resolution §10
**Branch:** `fix/session-aware-execution-eligibility`
**Date:** 2026-12-02

This correction is intentionally **additive and M10-extensible**. It does **not**
create a divergent execution architecture and does **not** modify the active M10
worktree. M10 must **preserve** these corrections during final consolidation.

## Exact commit identifiers

| Commit | Scope |
|--------|-------|
| `d4fd83e` | Finding A canonical eligibility gate + Finding B forensic resolution + reports + regression tests |
| `d901e57` | §9 account-scoped runtime-ownership prevention + tests + report updates |

## 1. Corrected execution-eligibility interface (extend, do not duplicate)

**Module:** `cengine/execution_eligibility.py`

```python
class ExecutionEligibility(Protocol):
    def evaluate(self, *, symbol: str, side, now_ns: int) -> EligibilityDecision: ...

@dataclass(frozen=True)
class EligibilityDecision:
    allowed: bool
    reason: str          # "" | ordering_disabled | equity_session_closed | crypto_unavailable | ...
```

- **Single enforcement point:** `CandidateRouter.route()` (trade.py). Every elective
  entry path (primary, regime-intelligence, portfolio) is held to it. **Do not add
  per-strategy session checks** — route a new path through `CandidateRouter` and it
  inherits the gate for free.
- **Exits / risk-reducing closes are never gated.** The independent protective-exit
  path bypasses the router (direct to `OrderManager`) and is unaffected.
- Injected into both `self.router` and `pf_router` with `eligibility=` +
  `on_ineligible=` (health counters).

### How M10 extends it (crypto 24/7 + extended hours + §3/§4 inputs)

`SessionAwareEligibility` already has the seams:

- `asset_classifier(symbol) -> AssetClass` — **replace** `default_asset_classifier`
  (the interim `/`-heuristic) with authoritative Alpaca asset metadata (§4).
- `crypto_available_fn(symbol, now_ns) -> bool` — wire venue availability / asset
  trading restrictions; crypto is otherwise continuously eligible (equity closure
  never blocks it).
- Add the remaining §3 inputs (order type, TIF, extended-hours eligibility, halt
  status, account permissions, data freshness) **inside `evaluate()`** or behind a
  richer `ExecutionEligibility` implementation — **no call site changes needed**.

**Interim limitation (by design, §5):** extended-hours equity contracts are NOT
enabled — equity outside RTH is blocked rather than staged as an unfillable market
order. M10 §4 should add session-compatible order construction (extended-hours
limit / overnight contracts) and, at that point, relax the equity branch.

## 2. Session-aware order contracts

Interim: equity gated to RTH (holiday/early-close-aware via the engine session
gate); crypto 24/7; no extended-hours. M10 owns the full matrix (§4): regular,
pre/after-hours (limit + extended-hours TIF), overnight-eligible, crypto, and the
"closed/unavailable → do not submit unexecutable elective orders" rule. Keep the
decision centralized in the eligibility contract; keep order **construction** in the
`ExecutionPlanner`.

## 3. Duplicate-runtime ownership contract

**Module:** `cengine/runtime_ownership.py`

- `account_key(endpoint, key_id)` — account scope (paper/live/other never collide; no
  credential leaked).
- `RuntimeOwnershipGuard` — `acquire()` before financial ops, `heartbeat()`,
  `release()`, `diagnostics()`. Identity = (account, pid, process-start token).
- Wired in `trade.py _engine_composition_root` (fail-safe; opt-out
  `CENGINE_RUNTIME_OWNERSHIP=0`). The lock record carries `journal_path` → the single
  owner is the authoritative journal writer for that account.
- **M10 note:** the same binary running a **different** account is explicitly allowed
  (different lock file). Do not globalize the lock. Not a claim of exclusivity vs
  external apps (e.g. qq-trader).

## 4. Regression tests to preserve

- `tests/test_execution_eligibility.py`
- `tests/test_session_aware_execution_regression.py`
- `tests/test_session_decoupling.py` (updated to the canonical architecture)
- `tests/test_runtime_ownership.py`

## 5. Integration notes

- The correction is **inert** on the running pre-correction engine (PID 72388); it
  takes effect only on an **authorized restart** (§12). See
  `runtime_restart_validation.json`.
- Full suite green at handoff time (see commit message).
- Do **not** re-introduce an inline session check in any strategy/path — that is the
  exact anti-pattern this correction removed.
