# ATPI (M9) — Architecture

ATPI (Adaptive Temporal Pattern Intelligence) is an **advisory, shadow-only** research subsystem layered
on the existing C-Engine. It never touches the execution/risk path.

## Data flow
```
genuine SIP bronze market_bars
  → temporal_datasets.load_bars           (ticks→price, PIT availability, dedup)
  → sequences.atpi_bar_features           (geometry M9.1 ⊕ existing entry features = 21 cols)
  → sequences.build_sequences             (trailing windows, no future bars)
  → path_outcomes.compute_path_outcomes   (fwd return, MAE/MFE, barriers, −0.5% stop; conservative fill)
  → build_atpi_dataset / persist_gold     (frozen chrono splits + data-role firewall; gold + manifest)
  → representation.TemporalAutoencoder    (MLX/Metal; bottleneck embedding)      [M9.4]
  → mlx_models.MLXBinaryClassifier/MLXQuantileRegressor (barrier / return quantiles) [M9.6]
  → portfolio_replay.replay_portfolio + FrozenEconomicGates (economic arbiter)   [M9.7]
  → optimization.validation purged walk-forward + sealed Gate-G cohort           [M9.8]
  → shadow_inference.ATPIShadowModel → ATPIRecommendation (advisory) → journal   [M9.9]
```

## Responsibility split (directive §21)
- **Native C++ / Obj-C++ / Metal:** unchanged — sole risk authority, protective exit, parity maths.
- **MLX:** temporal encoder + probabilistic model training/inference on the Metal GPU (CPU fallback).
- **Python:** orchestration, dataset construction, statistics, reporting (`tools/atpi_*`).

## Data-role firewall (§2/§26/§50)
Registered *before* processing (`reports/atpi/data_role_registry.json`): 96 fresh never-consumed
symbols split into development / validation / calibration / instrument_generalization /
sealed_independent_certification, plus frozen chronological splits (TRAIN ≤2024-06, DEV, CALIB,
INDEPENDENT_HOLDOUT ≥2026-01). The sealed cohort × reserved forward period is the single Gate-G test,
logged via `certification.holdout.HoldoutSeal`.

## Safety invariants (Gate H)
ATPI exposes **no** order/broker/risk surface (verified by test). Inference failures fail **closed**.
The native RiskEngine, −0.5% protective exit + 5-second backstop, and centralized OrderManager are
untouched. Live-capital disabled; frozen gates `22136c42daa0c109` unchanged; shadow-only default.

See also: `mathematical_foundations` (geometry/patterns/labels in code docstrings),
`baseline_assessment.md`, `limitations.md`, and `reports/atpi/final_implementation_report.md`.
