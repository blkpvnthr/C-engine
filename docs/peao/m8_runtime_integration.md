# PEAO-M8 — Runtime Integration & Governance

**Status: IMPLEMENTATION COMPLETE. Wired into `trade.py`, DEFAULT-OFF, shadow-only. Zero change
to order flow when off; the 1908-test baseline is byte-identically preserved.**

Module: `cengine/peao/runtime_shadow.py`; glue `trade._maybe_wrap_peao_shadow`.
Tests: `tests/test_peao_runtime_shadow.py` — **10 passing** (8 unit + 2 trade.py glue).

## 1. The seam

PEAO attaches at the `QuantityPolicy` seam the M0 audit identified (`trade.py` composition root,
just after the sizing policy is chosen). `_maybe_wrap_peao_shadow(policy, state, instance)`:

- reads the account's PEAO mode via `resolve_peao_mode(os.environ, account_id)` —
  `CENGINE_PEAO_MODE` with a per-account `CENGINE_PEAO_MODE_<ACCOUNT>` override;
- **default-OFF**: returns the policy object **unchanged** (verified `out is inner`), so a normal
  run is byte-identical and the full regression is unaffected;
- in **shadow** mode wraps it in `ShadowQuantityPolicy`, which calls the inner policy **exactly
  once**, returns its quantity **verbatim**, and records what the equity-conditioned policy
  *would* recommend (resolved weight / concurrency / utilization / fractional) to a sink;
- is **best-effort**: any import/attribute/compute failure is swallowed and the original policy
  returned — PEAO can never break the engine or block a risk-reducing exit (directive §11).

## 2. Safety invariants (enforced, tested)

| Invariant | How |
|---|---|
| Default-OFF | `resolve_peao_mode` defaults to `OFF`; glue returns the unwrapped policy |
| No order-flow change | `ShadowQuantityPolicy` returns the inner quantity verbatim |
| No double-invocation | inner policy called exactly once (ATR-safe) |
| Live never via env | only `off`/`shadow` are env-selectable; `active` → `OFF` (M7 operator gate) |
| Failure never interrupts trading | shadow path wrapped in swallow-all try/except |
| Native RiskEngine still authoritative | PEAO proposes nothing to the order path; shadow only records |
| Account isolation | mode + policy resolved per `account_id` |

## 3. What is NOT done here (honest)

- Shadow mode **records** recommendations; it does not yet route them anywhere durable beyond the
  logger sink. Persisting shadow recommendations to the decision journal / a PEAO shadow dataset
  is a small follow-up (reuse `DecisionEventSink`).
- `ACTIVE` mode (actually sizing from PEAO) is intentionally unreachable here — it requires the
  M7 lifecycle to reach `ACTIVE` via explicit operator approval, plus paper certification. No code
  path turns it on.
- The asynchronous optimization scheduler worker-pool / backpressure (directive §11 nonblocking,
  §12 OCI budgets) is M9; M8 provides the read-only shadow decision hook only.

## 4. Enabling shadow mode (operational)

```bash
# per-account, shadow-only, records recommendations to the engine log; order flow unchanged
CENGINE_PEAO_MODE_ACCOUNT02=shadow python trade2.py
# or globally
CENGINE_PEAO_MODE=shadow python trade.py
```

Default (unset) is OFF — the engine runs exactly as before.
