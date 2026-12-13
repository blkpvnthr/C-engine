# PF3 — Equity-Aware Tester Sizing (design & decisions)

Status: DONE. Module: `cengine/profit_funded/sizing.py`. Tests: `tests/profit_funded/test_tester_sizing.py`
(8). Recommendation-only — produces a `TesterPlan`, submits no orders, never touches the RiskEngine.

## Purpose

A *tester* is a deliberately partial initial entry (directive: never allocate the full intended size on
first entry). `TesterSizer.plan(...)` recommends a tester `Quantity` as a configurable fraction of the
equity-aware full target position.

## Reuse decision

The equity→per-position-weight mapping and the whole-share-vs-fractional recommendation come from the
existing PEAO `EquityConditionedPolicy` (`cengine/peao/policy.py`) — no new sizing policy is invented. PEAO
has no default constructor, so `_default_policy()` builds one from PEAO's own safe-default
`PolicyCoefficients`/`MandatoryConstraints` (no performance claim); callers inject an account-specific,
out-of-sample-optimized policy instead. **Share quantization is done here in exact `Decimal`/`Quantity`**
(not PEAO's float `quantize_allocation`) so the PF layer stays exact and consistent with PF1.

## Sizing formula (configurable, no performance claim)

```
full_target_weight = max(0, policy.resolve(equity).max_position_weight
                            − concentration_used_weight − correlated_exposure_weight)
tester_fraction    = clamp(base_fraction · confidence / (1 + uncertainty + volatility), 0, max_fraction)
intended_notional  = equity · full_target_weight · tester_fraction      (capped by available cash)
quantity           = exact Decimal(budget/price), truncated to whole shares (or 9dp if fractionable)
```

Confidence sizes the tester up; forecast uncertainty and volatility size it down; concentration and
correlated exposure shrink the target. `TesterSizingConfig(base_fraction=0.33, max_fraction=0.5,
min_viable_notional_ticks=0)` is tunable.

## Equity-dependence (the economic point)

Viability changes with equity, as the directive requires: a $300 whole-share-only name is **not viable** for
an $821 account (tester rounds to 0 whole shares) but **viable** for a $100k account; a fractional-eligible
account gets a fractional tester of the same name. `min_viable_notional_ticks` adds an optional economic
floor (spread/cost driven) independent of whole-share exclusion. `TesterPlan` reports `viable` + `reason`,
`cash_drag_fraction`, `deployed_notional_ticks`, and `fractional` so a scanner/optimizer can rank honestly.

## Naming note

The class names (`TesterSizer`, `TesterSizingConfig`, `TesterPlan`) match pytest's `Test*` collection
pattern, so tests import them under non-`Test` aliases and the top-level package `__init__` does NOT re-export
them (import from `cengine.profit_funded.sizing`). This keeps the test suite warning-free.

## Out of PF3 scope

WHEN to place a tester (opportunity ranking) is PF5/PF6-adjacent and the scanner (original directive §6);
confirmation-based *scaling* of a tester into a full position is PF4; the comparative tester-vs-full-entry
experiment is PF12 (§6 B-series).
