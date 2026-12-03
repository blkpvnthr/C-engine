# Handoff — M10-O.2 broker-resilience correction + authenticated observation

**Status: resilience correction DONE + validated; authenticated Stages 2/B done; live observation +
G12 pending RTH/overnight.** Tag `m10-canonical-resilience-validated-local` @ `311002c` on
`m10-canonical-integration`. Frozen release `m10-canonical-release-frozen-local` @ `9b1703d` UNMOVED.
Combined regression **1755 passed / 19 skipped / 0 failed**. `.env` never printed; nothing pushed.

## Broker-connectivity resilience (the main deliverable)
Fixes the DNS-blip fatal-shutdown weakness that killed account01.
- `cengine/broker_resilience.py`: `classify_failure` (transient DNS/timeout/reset/429/5xx vs
  authoritative 4xx/identity/state/unknown—fail-closed); `RetryPolicy` (bounded expo backoff + jitter
  + deadline; honors Retry-After; injectable clock/jitter); `ReconciliationRecovery` fail-closed FSM
  HEALTHY→DEGRADED→RECOVERING→RECONCILING→HEALTHY / →FAILED_SAFE.
- Wired into `trade.py._reconciliation_loop` + an appended `_connectivity_gate` eligibility check
  (no-op in HEALTHY → account01 normal op unchanged; exits never gated → protective orders preserved;
  execution restored only after successful AUTHENTICATED reconcile). Native RiskEngine still mandatory.
- 22 fault-injection tests (all 20 §10 scenarios) + engine-integration degrade→recover.
- Report: `reports/m10/operational/tranche1/BROKER_RESILIENCE.md`.

## Authenticated observation (read-only, masked)
- **G3 PASS** (account01 PAPER `****48E3`, account02 LIVE `****5963`, distinct in-process).
- **G8 PASS** — account02 LIVE SIP received **439 real-time SPY events** in 12s pre-market
  (entitlement + reception confirmed).
- **Stage 2 identity-pin PASS** (wrong expected-number refuses startup).
- **G12 BLOCKED** (overnight BOATS window closed at probe time); IEX RTH events + live
  execution-disabled observation (G10/G11/G13/G14) pending regular hours.
- Probe: `reports/m10/operational/tranche1/readonly_probe.py` (`--env-file`, `--compare`, DataFeed enum).

## Tags (all preserved)
frozen `9b1703d` → precorrection `af7327b` → resilience-validated `311002c`.

## Important coordination note
The integration branch `integration/m10-persistence-on-account2` is **still actively advancing** (it
moved to `112a44a` during this session). All canonical work stays in the isolated `m10-canonical`
worktree; never operate on the integration worktree/ref directly. Adopting the canonical line onto
integration is an operator re-merge.

## Next
RTH: IEX/SIP event reception (G10) + live execution-disabled observation via `ReadOnlyExecutionVenue`
(G11/G13/G14). Overnight (20:00–04:00 ET): BOATS probe (G12). Stages F–L need separate authorization.
