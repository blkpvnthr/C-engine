# OPT1 — Counterfactual Evaluator Optimization (immutable economic snapshot)

Status: DONE. Target (≥3× CTE acceleration) exceeded. Module: `cengine/profit_funded/snapshot.py`.
Tests: `tests/profit_funded/test_snapshot_parity.py` (5, incl. a 300-case randomized differential test).

## Problem

PF10 instrumentation measured `PositionLedger.clone()` (deepcopy) at ~84% of CTE cost, and the cost
**grows with lifecycle history** (167 µs at 20 events → 1601 µs at 200) because deepcopy copies the
idempotency dict `_applied` and the full event bookkeeping — none of which a single hypothetical fill
needs. Counterfactual-heavy workloads (PF9 combinatorics, PF11 RL rollouts) were clone-bound.

## Solution: `LedgerSnapshot`

A frozen (`slots=True`) dataclass holding ONLY the compact fixed-point economic scalars (quantity,
cost basis, realized/gross, expenditure, proceeds, dividends, MFE/MAE trackers, closed/quarantined
flags). `ledger.economic_snapshot()` builds it in O(1) regardless of history. `with_fill(side, qty,
price, fee)` projects one hypothetical fill and returns a NEW snapshot (structural sharing is trivial —
just ints), replicating `PositionLedger._apply_fill` arithmetic exactly (same `ROUND_HALF_UP`
basis-removed rule). It mirrors the ledger's read-only economic API so the CTE's metric computation is
unchanged. The authoritative ledger is immutable throughout — snapshots are separate objects.

`CounterfactualEvaluator(use_snapshot=True)` is the new default; `use_snapshot=False` keeps the deepcopy
clone+apply path as the **reference oracle** (directive requirement: retain deepcopy for parity).

## Acceptance — parity (exact, verified)

`test_cte_snapshot_path_exactly_matches_oracle_randomized`: 300 randomized lifecycles (varying history
length, fractional nano-share quantities, fees, **corporate actions in history**) × {ADD, TRIM,
LIQUIDATE, REPLACE} × varying contexts (cash, entry/exit bps, fixed cost, spread, tail, expected
return, challenger). Asserts **every `ScenarioMetrics` field of `hold` and `projected`, and the
`improves` verdict, are identical** between the snapshot path and the deepcopy oracle. No mutation of
authoritative state (tested across all action types). Snapshot is immutable (frozen). The existing 104
PF tests pass unchanged under the snapshot default (exact-value assertions reproduced).

## Measured speedup (macOS ARM64, CPython 3.11, history = 200 events)

| Operation | Oracle (deepcopy) | OPT1 (snapshot) | Speedup |
|---|---:|---:|---:|
| `clone()` / `economic_snapshot()` | 624 /s (1601 µs) | 470,934 /s (2.1 µs) | **~755×** |
| CTE evaluation | 613 /s (1632 µs) | 28,701 /s (34.8 µs) | **~47×** |

The snapshot CTE is **O(1) in history** (~35 µs flat); the oracle degrades with history. Even at short
history (~20 events) the CTE improves ~5–6× (199 µs → ~35 µs). The ≥3× engineering target is exceeded
across all tested history lengths, with exact economic parity.

## Decision: native (C++) not yet justified for the ledger/CTE

Per OPT2's benchmark-driven gate, this **pure-Python** win removes the bottleneck the directive
flagged, so a native `ProfitFundedLedger`/`ReplayKernel`/`CounterfactualBatchEngine` is **not yet
justified**. Re-profile after PF9 (portfolio-wide combinatorics) and PF11 (RL rollouts) at realistic
batch sizes; promote to C++ only if a batched workload still clears the measured-3×/parity/ARM64 bar.
The coarse `evaluate_counterfactuals` batch interface (PF10 contracts) is the insertion point if so.

## Preserved invariants

Mandatory risk exits still bypass the CTE (§2); negative theoretical average still never zeroes
exposure/risk; authoritative ledger still rejects counterfactual-prefixed fills; exact conservation and
deterministic replay unchanged. OPT1 changes only *how* a hypothetical is evaluated, never *what* the
economics are.
