# V12 Integrated Training Readiness (M41)

Four independent gates (unchanged from M8; `ADMISSION_GATES.json`):

| Gate | Status | Basis |
|---|---|---|
| 1 Software & accounting | **PASS** | V11.2 integer ledger certified (fp64 batched==scalar); campaign/trend/microstructure tests green |
| 2 Zero-cost theoretical research | **PASS** | small positive gross OOS signal exists; bounded Stage-C RL run |
| 3 Realistic-cost economic | **FAIL** | no setup/window/conditioner net-positive OOS after 12 bps; cash dominates net |
| 4 Independent OOS certification | **FAIL** | evaluation window repeatedly inspected → exploratory; no forward holdout |

**Theoretical (zero-cost) training AUTHORIZED and exercised at bounded Stage C.** Advancing to Stages
4–7 / the full distributional DDQN·SAC·ATLAS architecture is **GATED** — Stage-C learning is weak and
non-robust, and nothing survives realistic cost. **No deployment; no live trading; no capacity scaling.**

## Transaction-cost sensitivity (frozen policy)

Across setups and the bounded Stage-C selector, empirical break-even round-trip cost is a few bps; net
expectancy is negative for every cost ≥ ~2 bps and strongly negative at the realistic 12 bps and stressed
24 bps. (Per-cost sweep: `RL_PILOT_RESULTS.json` cost_sweep; per-setup `CONDITIONAL_EXPECTANCY_REPORT.json`.)

## Requirement for genuine certification

A genuinely untouched **forward** evaluation window (e.g. forward paper period) must be established
before any performance or production claim. The 2024-12…2026-12 window is exploratory (repeatedly
inspected) and cannot certify.

## Deliverables (results_v12/)

IBS_FEATURE_REGISTRY, IBS_CONDITIONAL_STATISTICS, AUCTION_SETUP_REGISTRY, OPENING_RANGE_BENCHMARKS,
INITIAL_BALANCE_BENCHMARKS, VWAP_CONDITIONAL_STATISTICS, VOLUME_PROFILE_REGISTRY, POWER_HOUR_STATISTICS,
INTRADAY_RETURN_DECOMPOSITION, TEMPORAL_EDGE_REGISTRY, OPTIMAL_HOLDING_WINDOWS, SESSION_TIMING_STATISTICS,
MARKET_BREADTH_FEATURES, BREADTH_CONDITIONED_EXPECTANCY, TREND_CONDITIONED_SETUP_RESULTS,
CAPITAL_EFFICIENCY_REPORT, CAMPAIGN_BENCHMARK_RESULTS, RISK_SIZING_BENCHMARKS, EXECUTION_UTILITY_REPORT,
SEQUENTIAL_ALLOCATION_BENCHMARK, INTEGRATED_OBSERVATION_SCHEMA, OPTIMAL_DDQN_FEATURES, OPTIMAL_SAC_FEATURES,
FEATURE_ABLATION_RESULTS, TRAINING_RUNTIME_PROFILE, ADMISSION_GATES; + docs TRAINING_CURRICULUM.md,
SCIENTIFIC_ACCEPTANCE_REPORT.md, INTEGRATED_TRAINING_ARCHITECTURE.md.

## Reproduce
```bash
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MKL_NUM_THREADS=1
python market_research/research_v12/temporal_edge.py      # M25/M26/M30
python market_research/research_v12/auction_setups.py     # M23/M24/M27/M28
python market_research/research_v12/admission_gates.py    # M41 gates
```
