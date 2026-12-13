# PF2 — Persistent Position Lifecycle State Machine (design & decisions)

Status: DONE. Builds on PF1 `PositionLedger`. Module: `cengine/profit_funded/lifecycle_state.py`.
Tests: `tests/profit_funded/test_lifecycle_state.py` (10). Recommendation-only; submits no orders.

## Purpose

A deterministic, replay-able annotation layer that classifies where a position sits in the profit-funded
lifecycle so PF3–PF11 (sizing, scaling, harvesting, reloading, RL) can condition on a stable, auditable
state. It wraps a `PositionLedger` (one per lifecycle) and folds a unified event stream.

## States (`LifecycleState`)

CANDIDATE, TESTER, CONFIRMING, SCALING, CORE_HOLDING, PROFIT_HARVESTING, PULLBACK_MONITORING, RELOADING,
CAPITAL_RECOVERED, REDUCING, LIQUIDATING, CLOSED, INVALIDATED — exactly the directive's set.

## Key design decision: fills are reality, signals are discretionary

- **Executed fills always update the state** — a fill that already happened can never be an "illegal
  transition"; only the ledger guards economic validity (oversell / closed / quarantine). Fill-driven
  mapping: first buy from CANDIDATE → TESTER; a reload-armed buy → RELOADING; any other add → SCALING; a
  profitable partial sell (price > ordinary avg cost) → PROFIT_HARVESTING, otherwise → REDUCING; any sell
  to zero → CLOSED.
- **Discretionary control signals are legality-checked** against `_SIGNAL_LEGAL_FROM`. `confirm`→CONFIRMING
  (from TESTER); `core`→CORE_HOLDING; `pullback`→PULLBACK_MONITORING; `reload_arm` (from PULLBACK_MONITORING
  only) arms the next add to be a RELOADING add. An illegal signal raises `IllegalTransition`.
- **Independent risk directives win from any active state** (precedence, like the exit-side machine):
  `invalidate`→INVALIDATED, `mandatory_exit`→LIQUIDATING.

## Capital recovery

`capital_recovered` is a **derived** boolean (net sale proceeds ≥ total outlay while exposure remains), not a
mutually-exclusive mainline state — a recovered position keeps trading through CORE_HOLDING/HARVESTING. It is
explicitly **not risk-free**: remaining exposure stays subject to all (PF6) risk limits. `CAPITAL_RECOVERED`
remains available as an explicit annotation target where a position is held purely on recovered capital.

## Persistence / replay

Unified event stream: `Fill` (→ledger + execution transition), `LifecycleSignal` (→discretionary
transition), and `Split`/`Dividend`/`UnsupportedCorporateAction`/`ResolveQuarantine` (→ledger; auto-CLOSED if
the action zeroes the position). Idempotent on `event_id`, strict sequence order, full `Transition` history.
`PositionLifecycle.from_events` is a pure deterministic fold — replay reproduces state, ledger snapshot and
history identically.

## Out of PF2 scope

The *logic* that decides WHEN to emit each signal / size each fill is PF3–PF7 (tester sizing, confirmation
scaling, harvesting, reloading, capital-recovery/profit protection). PF2 provides only the state substrate and
legal-transition rules those milestones drive.
