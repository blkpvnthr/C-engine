# Runtime Ownership Threat Model (M10 §3)

Guard: `cengine/runtime_ownership.py` — `RuntimeOwnershipGuard` + `account_key()`; atomic writes, identity = (account, pid, process-start token), heartbeat TTL (30s default), fail-closed conflict, stale/dead reclaim. Local, cooperative, same-host (documented limitation — not a defense against external/uncooperative apps).

## Threats & required behavior

| # | Threat | Baseline behavior (`7c1f0da`) | Required (M10) |
|---|---|---|---|
| T1 | Two runtimes, **same account, same key** | Excluded (same `account_key`) ✅ | preserve |
| T2 | Two runtimes, **different accounts** | Allowed (distinct `account_key`) ✅ | preserve — concurrent OK |
| T3 | Two runtimes, **same brokerage account via DIFFERENT API keys** | **NOT excluded** ❌ — different key_id → different `account_key` | **key on verified `account_number` + canonical env** so both map to one lock |
| T4 | Recycled PID of a dead owner | Reclaimed (start-token mismatch) ✅ | preserve |
| T5 | Wedged owner (live PID, stale heartbeat) | Reclaimed after TTL ✅ | preserve |
| T6 | Torn/corrupt lock file | Treated as absent → reclaimable ✅ | preserve |
| T7 | Lock-infra error | Degrades to warning, never blocks trading ✅ | preserve (but log prominently) |
| T8 | Disrupting the **live** account01 lock | risk if path changes | **do not invalidate** PID 17177's active lock; keep legacy lock filename for acct01 |
| T9 | Cross-host owner | Not adjudicated (conservatively "alive") ✅ | preserve; document limitation |

## Hardening design (T3)

1. On startup, after credentials resolve, perform an authenticated read-only `GET /v2/account` → `account_number` (+ canonical env paper/live).
2. Compute the ownership key from **`account_number` + environment** (stable across key rotation / multiple keys for one account), not from the API key id.
3. Acquire before any financial operation; heartbeat on the reconciliation cadence; release on shutdown; **fail-closed** on an active different owner.
4. **Backward compatibility:** retain the existing `account_key(endpoint, key_id)`-named lock for account01 so the live guard is not invalidated; the account-number key is the authoritative check layered on top.

## Validation (to be demonstrated in M10.16)
- T1 same-account/same-key → 2nd refuses;
- T2 different accounts → both acquire;
- **T3 same account / different keys → 2nd refuses (new property)**;
- T4/T5/T6 reclaim paths;
- acquire/heartbeat/release isolated per account;
- account01 live lock untouched.
