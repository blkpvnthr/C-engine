# PF10 — Hybrid Backtesting Harness: Interface Design + Performance Instrumentation

Status: INTERFACE + Tier-2 Python oracle + instrumentation DONE (started in parallel with PF8, as the
directive requested). Full Tier-3 fidelity, native kernels, and multi-asset portfolio simulation are
gated on the measured results below. Module: `cengine/profit_funded/simulation/`.
Tests: `tests/profit_funded/test_simulation.py` (5).

## Interface design (versioned)

`SIMULATION_CONTRACT_VERSION = "pf10.v1"`. Coarse-grained boundary interfaces only — never fine-grained
per-event Python/native crossings: `run_episode` (implemented), plus the declared contracts
`run_batch` / `evaluate_counterfactuals` / `step_vectorized` and native-candidate `Protocol`s
(`ReplayKernel`, `FillEngine`, `CounterfactualBatchEngine`, …). The Python reference implementations are
the **parity oracle**: any future native kernel must reproduce them event-for-event and tick-for-tick.

Three tiers (directive): Tier 1 fast vectorized screening; **Tier 2 deterministic event-driven portfolio
sim — implemented here as the oracle** and the economic-validation tier; Tier 3 higher-fidelity
quote/trade sim (interface only). A strategy is never certified from Tier 1.

## Conservative OHLC fill handling

`ConservativeFillModel` treats an OHLC bar as NOT evidence of a known intrabar path: a market buy pays up
from the close by the half-spread (bounded by the bar high), a market sell receives down (bounded by the
low), and a protective sell stop gaps through at the worse of the stop and the open. The Tier-2
`run_episode` uses the SAME `PositionLifecycle` + ledger + (future) RiskEngine interfaces intended for
production and is fully deterministic (no wall-clock, no randomness) — byte-identical replay (tested).

## Measured performance of the Python reference (before any native migration)

`run_default_instrumentation(scale=4000)` on this host (macOS ARM64, CPython 3.11):

| Hotspot | Throughput | Per-op |
|---|---|---|
| `PositionLedger.clone()` (deepcopy) | ~5,990 /s | **167 µs** |
| CTE evaluation (clone + simulate + metrics) | ~5,030 /s | **199 µs** |
| Fill application (fresh ledger) | ~359,583 /s | ~2.8 µs |
| End-to-end episode | ~581,568 bars/s | — |

**Headline finding (directly answers the directive's question):** the full-ledger `deepcopy` in
`clone()` is the dominant cost — **~167 µs of the ~199 µs per CTE evaluation (~84%)**. Fill application and
episode stepping are two orders of magnitude cheaper. So counterfactual-heavy workloads (PF9 portfolio
combinatorics, PF11 RL rollouts) are clone-bound at ~5k CTE/s, not accounting-bound.

## Implication for native promotion (data-driven, not assumed)

The bottleneck is allocation/copy, not arithmetic — so the highest-value optimizations, in order:

1. **Copy-on-write / compact immutable snapshots / transaction deltas** for the counterfactual path — a
   pure-Python win is likely available before any native code (the ledger state is a handful of ints plus
   two small dicts; a structural-sharing snapshot avoids deepcopying `_applied`).
2. **`CounterfactualBatchEngine`** (native candidate #5) — batch many counterfactuals behind one coarse
   call, amortising the boundary and enabling a native hot loop.
3. `ReplayKernel` / `FillEngine` are NOT yet justified: fill/episode stepping is already fast in Python.

Native promotion remains gated on the directive's bar: measured ≥3× component speedup or a material
end-to-end win, exact fixed-point + event-by-event parity against this oracle, property/differential
tests, full regression, macOS+Linux ARM64 portability, documented memory/maintenance cost. None of those
are claimed yet — this milestone produces the *measurement* that will decide them.

## Next

Optimize the counterfactual clone path (COW snapshot) and re-measure; wire the Tier-2 runner into PF9
(PEAO portfolio combinations) and PF12 (B0–B9 economic validation) once multi-asset portfolio accounting
and corporate-action/partial-fill replay are added.
