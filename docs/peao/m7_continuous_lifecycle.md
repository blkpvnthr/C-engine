# PEAO-M7 — Continuous Optimization Lifecycle

**Status: IMPLEMENTATION COMPLETE.** Modules: `cengine/peao/lifecycle.py`,
`cengine/peao/triggers.py`, `cengine/peao/promotion.py`. Tests: 7 + 6 + 7 = **20 passing**.

## 1. Lifecycle state machine (`lifecycle.py`)

A strict whitelisted transition graph for an equity-conditioned policy, mirroring
`cengine/learning/registry/maturity.py`:

```
CANDIDATE → VALIDATED → SHADOW → PAPER_CERTIFIED → PROMOTION_ELIGIBLE → ACTIVE → MONITORED
safety sinks (from any non-terminal): DEGRADED · ROLLED_BACK · (RETIRED / REJECTED terminal)
```

- The **single live-authority edge** `PROMOTION_ELIGIBLE → ACTIVE` is approval-gated:
  `check_transition(..., approved=False)` raises `PromotionError`. Nothing the autonomous loop
  does reaches `ACTIVE` on its own — its ceiling is `SHADOW`/`PAPER_CERTIFIED`.
- `is_live` is true only for `ACTIVE`.
- Rollback is a safety sink, **always legal without approval** from any non-terminal stage.

## 2. Triggers / scheduler decision logic (`triggers.py`)

`evaluate_triggers(...)` decides *when* to re-optimize without blocking the trading loop and
without over-reacting to noise:

- a **cooldown** suppresses every trigger until enough time has elapsed;
- a **minimum-evidence gate** (`min_new_observations`) suppresses the opportunistic triggers
  (`material_equity_change`, `scheduled_reevaluation`, `sufficient_new_observations`);
- the **risk trigger** `drawdown_deterioration` bypasses the evidence gate (but still respects
  cooldown — re-optimization is a research action; the native `RiskEngine` owns actual risk).

It schedules nothing and submits nothing; it returns the fired reasons. A quiet market produces
no triggers.

## 3. Promotion / rollback controller (`promotion.py`)

`PolicyLifecycleController` ties the M2 `PolicyRegistry` to the state machine with **per-account,
durable, atomic** stage tracking:

- a registered policy starts at `CANDIDATE`; `advance(account, stage, approved=)` moves it across
  legal edges only; an illegal advance raises and does **not** mutate state;
- `ACTIVE` requires `approved=True`;
- `rollback(account, reason)` is always legal and records the reason in a per-account log;
- accounts are isolated (per-account stage file, path-traversal-guarded) and state survives
  restart.

## 4. Boundary

All of M7 is governance/record-keeping. No module submits orders or grants financial authority;
live activation remains the explicit operator gate. Champion/challenger candidate *scoring* is
M4's `optimize_policy`; this milestone governs the maturity of the winner and the cadence of
re-evaluation. The full asynchronous scheduler process (worker pool, backpressure) is M8/M9;
M7 provides the deterministic decision logic it will call.
