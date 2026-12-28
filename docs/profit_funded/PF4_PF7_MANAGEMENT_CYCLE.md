# PF4–PF7 — Cohesive Profit-Funded Position-Management Cycle (design & decisions)

Status: DONE. Modules: `cengine/profit_funded/counterfactual.py` (backbone) + `management.py`.
Tests: `test_counterfactual.py` (10) + `test_management.py` (11, incl. an integrated multi-session cycle).
All recommendation-only — no orders, no native RiskEngine access.

## The shared decision interface: Counterfactual Transaction Evaluator (CTE)

The mandated evaluator. Before any ADD/TRIM/RELOAD/LIQUIDATE/REPLACE, it clones the live
`PositionLedger` (`ledger.clone()`, deep copy — the original is provably never mutated), applies a
synthetic fill, and returns `hold` vs `projected` `ScenarioMetrics` across: theoretical average,
executable break-even (`B / (1 − exit_rate)`), net unrecovered capital, realized/unrealized/total P&L,
remaining quantity, market exposure, tail loss (`exposure · tail_fraction`), expected net P&L, transaction
cost, cash-after, opportunity cost, profit giveback, and PEAO weight constraint.

**Decision functional** (transparent baseline; PF8/PF11 refine the *inputs*, not this shape):
`decision_score = expected_forward_pnl − risk_aversion·tail_loss − opportunity_cost`;
`improves = (Δscore − transaction_cost − threshold) > 0`. It is **forward-looking and never keys on the
theoretical-average level** — the program's central falsification guard, encoded in code: an action that
only moves the accounting average, with no expected net edge, does not "improve". A negative theoretical
average never zeroes exposure or tail risk.

## PF4 ScalingPolicy

Gates on fresh evidence (`momentum_persistence ≥ min`, `posterior_improved`, `forecast_uncertainty ≤ max`),
then requires `CTE(ADD).improves`. Adding merely to lower the average is rejected because the CTE sees zero
expected edge minus a real cost. "Never add merely to improve an accounting metric" — enforced, tested.

## PF5 HarvestingPolicy

Triggers on `price_extension` / `momentum_exhaustion` / `pullback_probability` thresholds. Sizes the trim
but **preserves a configurable core** (`core_fraction`, default 0.5 — never trims below it). Then requires
`CTE(TRIM).improves` (i.e. harvesting beats holding on the net picture: locks profit / cuts tail without
destroying expected value). Compares harvest vs hold exactly as the directive requires.

## PF6 ReloadingPolicy

**Structural deterioration blocks a reload outright** (distinguishes a temporary retracement from a broken
thesis). Otherwise requires `CTE(RELOAD).improves` vs holding. The full harvest-and-reload cycle economics
live in the single `PositionLedger` lifecycle (cumulative realized + total P&L across all harvests/reloads),
so the cycle's true net effect is always visible, not just a lower average.

## PF7 ProfitProtectionPolicy

Integrates with the **existing** adaptive-exit infrastructure (`cengine/optimization/exits/adaptive.py`
`volatility_adjusted_stop`) for the ATR trailing-stop distance, plus a profit-giveback limit
(`profit_giveback > max_giveback_fraction · campaign_mfe`). Triggers → propose protective LIQUIDATE
(or TRIM `protect_fraction`), CTE-gated so a still-strong trend is not prematurely liquidated. **A negative
theoretical average never suppresses protection** — triggers use market price, ATR and giveback, not
break-even (verified). Mandatory risk stops remain the native C++ RiskEngine's authority; PF7 is the
discretionary profit-protection layer.

## Integrated multi-session test

`test_integrated_multi_session_lifecycle` drives tester → confirm → scale → harvest → pullback → reload →
full liquidation across sessions: conservation holds at every step, capital is genuinely recovered mid-cycle
(proceeds ≥ outlay with exposure remaining), the terminal state is CLOSED, and the whole event stream is
replay-deterministic.

## Hypothesis discipline

The CTE is the mechanism by which the program's primary hypothesis — *superior position management can
improve compounded net return even when selection signals are weak* — will be tested WITHOUT self-deception:
every recommended action must beat HOLD on expected net economics, never on a lower theoretical average. The
economic test itself is PF12 (B0–B9, out-of-sample, cost-realistic). Nothing here claims alpha.
