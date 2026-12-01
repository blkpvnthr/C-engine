# M9 → M10 Handoff

**Milestone 9 — Adaptive Temporal Pattern Intelligence (ATPI) + M9 runtime execution restoration — consolidated into `main`.**

> Final commit / tag / regression numbers are filled in the "Consolidation result" section at the bottom after validation. This report reflects **actual** implementation and executed verification. No unsupported predictive or economic certification is claimed.

## 1. Branch reconciliation (how two divergent lineages were merged)
Two M9 lineages diverged from common ancestor **`a3f6418`** (M8 tip):
- **origin/main (`76d8898`)** — carried, via PR merges: dynamic-universe rotation, the P0 execution-pipeline restoration (P0.1–P0.9), the no_strategy_candidates confirmation-feature fix, live-order-execution stabilization, session-gating decouple, and the NYSE holiday/early-close gating fix.
- **ATPI branch (`b42062a`)** — the full ATPI subsystem (M9.0–M9.12) on top of the m9-runtime base.

A `git range-diff a3f6418..origin/main a3f6418..<m9-branch>` demonstrated (not assumed) the correspondence: **11 commits equivalent on both** (all P0.x + session/holiday gating — preserved as the rebase base), **17 origin/main-only** (dynamic-universe — preserved as base), and the genuinely M9-only work = **11 ATPI commits + 5 substantive m9-runtime commits** absent from origin/main.

Reconciliation = **rebase the 11 ATPI commits onto `origin/main`** + **cherry-pick the 5 otherwise-dropped m9-runtime commits** (verified absent from origin/main):
- `SAFETY P0: never block a risk-reducing (protective) close on an unrelated missing quote` (financial-safety)
- `P0: emit per-fill delta + side so gold builds realized outcomes`
- `§7: EvidenceProvenance taxonomy + GENUINE_LIVE-only profitability gate`
- `test: reconcile target_universe_size fallback test`
- `docs: M9 execution-restoration reports + README milestone`

No blanket ours/theirs. Pre-rebase lineage preserved as recovery branch **`feature/m9-atpi-prerebase`**. No published history rewritten (origin/main is the base; only unpublished commits were replayed/added on top).

## 2. Preserved capabilities (both lineages)
**From origin/main:** dynamic universe rotation (`cengine/dynamic_universe/`, gated `CENGINE_DYNAMIC_UNIVERSE_ROTATION=1`); P0 execution-pipeline restoration (local Parquet journal, feed-aware SIP coverage, PAPER_RESEARCH tier, confirmation-feature pipeline 0→2252 candidates, dashboard panel); live paper execution; session/market-data decouple; NYSE holiday/early-close gating.
**From M9/ATPI:** deterministic OHLCV geometry + 21 candlestick patterns; point-in-time multiscale temporal sequences; path/barrier/MAE-MFE/−0.5%-stop labels; genuine MLX-trained temporal autoencoder + barrier classifier + return-quantile; 37M-bar genuine SIP corpus + 96 fresh never-consumed symbols; capital-constrained backtests; 5-fold purged walk-forward; sealed Gate-G OOS; prediction journaling; ATPI advisory integration into the `trade.py` runtime (detached, shadow-only); off-session research orchestration; exclusive brokerage-ownership lease; plus the recovered risk-reducing-close safety fix, per-fill delta emission, and EvidenceProvenance taxonomy.

## 3. Runtime composition
Single entry point **`./.venv/bin/python trade.py`** — one unified engine (`MarketEngine`), no application-level DATA_SHADOW/PAPER_EXECUTION/LIVE_EXECUTION modes; the Alpaca credentials + endpoint determine the account environment (C-Engine uses its own paper account `PKOF…`, independent of qq-trader `PKVB…`). ATPI participates in the normal pipeline as **detached, shadow-only** advisory tasks (`MarketEngine._run_atpi_shadow` / `_run_atpi_research`), excluded from the `FIRST_COMPLETED` set, executor-backed, fail-closed, with **no order/broker/risk surface**. Native C++ RiskEngine remains sole authority; mandatory −0.5% protective exit + 5-second backstop independent; centralized OrderManager sole broker path; broker reconciliation preserved.

## 4. Interfaces & contracts
- **Native C++:** `native_adapters.load_native_adapters` → (`risk_engine`, `venue`); `_cengine_native` (DiscoveryEngine, BarWindow[closes/highs/lows/volumes/counts], RiskEngine, MetalRuntime). Loads and parity-validated.
- **Metal:** `cengine/metal_runtime.py`, `metal_validation.py` (CPU-reference parity template); `metal_cpu_ref.py`.
- **MLX:** `cengine/learning/supervised/mlx_models._MLXBase` (AdamW/Metal training loop) → `MLXBinaryClassifier`, `MLXQuantileRegressor`; ATPI `TemporalAutoencoder` (`cengine/learning/representation/`). `DevicePolicy` placement + CPU fallback.
- **ATPI feature/model schemas:** `ATPI_FEATURE_VERSION=atpi-bar-features-1.0.0` (21 cols), `PATH_OUTCOMES_VERSION`, `GEOMETRY_VERSION`, `PATTERN_PARAMS_VERSION`; gold `GOLD_TEMPORAL_SCHEMA_VERSION=atpi-gold-temporal-1.0.0`.
- **Model registry:** `cengine/learning/registry/model_registry.ModelCard` + `ArtifactStore` (checksummed npz); artifacts under `data/lakehouse/_learning_models/`; registry JSONL `_learning_models/registry.jsonl`.
- **Optimization/experiment:** `cengine/optimization/{experiments,contracts,memory,search,validation}.py`; purged walk-forward `optimization/validation.purged_walk_forward`.
- **Lakehouse:** bronze/silver/gold Parquet + DuckDB under `data/lakehouse/`; `temporal_datasets.load_bars/load_bars_fresh/build_atpi_dataset/persist_gold`.
- **Holdout firewall:** `certification/holdout.HoldoutSeal`; frozen gates `certification/gates.FrozenEconomicGates` fingerprint **`22136c42daa0c109`** (unchanged).
- **Market data:** Alpaca SIP (`CENGINE_ALPACA_FEED=sip`), IEX default when unset (no silent SIP→IEX); historical via `cengine/lakehouse/historical.py` + `historical_warmup.make_sip_fetch_fn`.

## 5. Data coverage & consumed holdouts
Genuine SIP `market_bars`: **1Min 17 symbols / 15.4M bars; 5Min 127 symbols / 21.6M bars; ~37M total, 2020-01-01 → 2026-11-30**, OHLC/point-in-time clean. Consumed holdouts (permanently): M7 5-symbol (AAPL/MSFT/NVDA/SPY/QQQ, 1Min), M8 26-instrument 5Min cohort, and the ATPI 17-symbol sealed Gate-G cohort. Data-role firewall: `reports/atpi/data_role_registry.json` (96 fresh symbols; frozen chronological splits).

## 6. Economic & predictive research findings (preserved, honest)
**No deployable economic edge.** On a 462,632-row genuine dataset, **cash/NO_TRADE dominates every active arm** across dev, chronological-holdout, cross-sectional-generalization, and the sealed symbol+time-OOS Gate-G cohort. Barrier-order classifiable (hist-GBM AUC ≈ 0.71) but forward-return rank-IC ≈ 0 (volatility selection, not alpha); temporal-representation value **H1 rejected** (incremental AUC +0.0002); top-decile net expectancy negative in all 5 walk-forward folds. One nominal gate pass (holdout, n≈43) failed on the sealed cohort → multiple-testing noise. **Economic certification: NOT_CERTIFIED.** Reproduces the M7/M8 negative findings. NO_TRADE remains the economically preferred policy.

## 7. Known defects / deferred / limitations
- L1 microstructure (ATPI-12): `INSUFFICIENT_DATA` (~3 days genuine quotes/trades) — infrastructure present; forward accumulation required.
- Independent economic certification: deferred (requires genuine forward evidence; the prediction journal accumulates it).
- Live shadow session: integrated + verified; activates on the next clean `trade.py` start.
- `load_bars_fresh` scans per symbol (~1s); ATPI shadow cadence set to 5 min (batched scan is a follow-up).
- Priority-1/2 ATPI models (TCN, masked pretraining, regime MoE, offline RL): deferred.

## 8. Brokerage ownership & supervision
C-Engine runs on its own Alpaca paper account (`ALPACA_API_KEY` PKOF…), independent of qq-trader (`APCA_API_KEY_ID` PKVB…) — separate accounts, no SIP-connection or account contention. qq-trader is launchd-supervised (`com.quantumquant.trader925`, KeepAlive) in a different repo (`/Users/blkpvnthr/qq-trader`); **untouched**. Exclusive-ownership lease (`cengine/runtime/account_ownership.AccountOwnershipLease`) guards against two C-Engine execution runtimes on one account (local-lock limitation documented).

## 9. Reusable components for M10
Everything above is reusable: ATPI geometry/patterns/sequences/path-labels, `temporal_datasets` loader + gold builder, `_MLXBase` + encoder, `portfolio_replay` (capital-constrained replay + `resolve_exit`), `failure_attribution` (MAE/MFE), `purged_walk_forward`, `HoldoutSeal`, `FrozenEconomicGates`, regime engine, transaction-cost model, Metal parity template, model registry/artifact store, inference service with abstention, `shadow_inference`/`runtime_service`, ownership lease. M10 (multi-asset, microstructure, cross-asset) extends these — no duplicate engines/registries/lakehouses/authorities.

## 10. Reproduction commands
```bash
source .venv/bin/activate
python tools/atpi_baseline_audit.py
python tools/atpi_build_universe.py
python tools/atpi_research.py build && … baselines && … train
for s in dev holdout generalization sealed; do python tools/atpi_research.py backtest --split $s; done
python tools/atpi_research.py walkforward && … select
python tools/atpi_premarket_check.py
python tools/atpi_runtime_acceptance.py
python trade.py --validate      # integrated readiness
python -m pytest -q             # full regression
```

## Consolidation result
- Final consolidated commit: the tip of `main` after this handoff commit — resolve with `git rev-parse m9-atpi-integrated`.
- Recovery tag: **`m9-atpi-integrated`** (annotated), pinned to that commit; pushed to origin.
- Pre-rebase recovery branch: `feature/m9-atpi-prerebase` (preserved, not deleted).
- Reconciled lineage: `origin/main` (76d8898) + 11 ATPI commits + 5 recovered m9-runtime commits.
- Local/remote `main` synchronization: verified equal (see consolidation_report / git output).
- **Full regression: 1,222 passed, 0 failures** (reconciled lineages; ~81 s).
- Native `_cengine_native` loads; `metal_available=True` (Metal GPU hardware validated via parity suite).
- MLX artifacts reload-verified: autoencoder / barrier-classifier / return-quantile = 3/3.
- Integrated startup `python trade.py --validate` → READY.
