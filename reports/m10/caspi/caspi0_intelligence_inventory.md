# CASPI.0 — Intelligence Implementation Inventory

**Mode:** read-only git inspection. **Refs:** `integration/m10-persistence-on-account2` @ `d460a30`
(canonical), `main`, `feature/sentiment-intelligence-regime-engine` @ `f35fb4b`.
**Topology:** the sentiment branch forks from a **pre-M10** base (`f4a5c27`); `cengine/sentiment/`
is a clean additive subtree absent from integration/main, but its shared-file edits (trade.py,
conftest.py, pyproject.toml) sit on a pre-M10 base.

## EXISTING (present, exercised)
- **Sentiment subsystem (sentiment branch only), ~4,080 LOC / 24 modules / 69 tests, advisory/shadow:**
  `cengine/sentiment/service.py` `SentimentIntelligenceService`; NLP ensemble (`nlp/ensemble.py`
  FinBERT 60%/RoBERTa 25%/FinVADER 15%, entity/cashtag extraction, semantic dedup); 8-dimension
  quant sentiment (`quant/dimensions.py`) + `CompositeSentimentEngine` with explicit
  `evidence_coverage` (missing ≠ neutral) + abstention; 8-regime sentiment-first classifier
  (`regime.py`, hysteresis + vol-shock); advisory feed manager (`feed/manager.py`); sources
  (RSS/CNN Fear&Greed, circuit breakers, point-in-time `event_timestamp_ns`/`available_at_ns`);
  `SentimentLakehouse` (bronze/silver/gold, reuses ParquetWriter); governed learning hooks
  (bounded spaces; runner DEFERS/returns None); attribution/scheduler/dashboard. Verdict: **no
  edge claimed; no live orders; no learned param promoted.**
- **Regime (integration+main):** deterministic `regime_engine.py` (authoritative, 4×4, hysteresis);
  `regime_strategy_pipeline.py`; `learning/regime_models/transition_model.py` (first-order Markov,
  Dirichlet-smoothed — NOT a learned HMM).
- **Indicators:** `indicators.py` (SMA/momentum/Wilder DMI/VWAP, look-ahead-safe) + Metal
  `indicators`/`technical_indicators` + native `analytics/features.cpp`.
- **ATPI (frozen M9):** `cengine/alpha/temporal/*` shadow-only; **no economic edge** (AUC≈0.71=vol,
  H1 rejected, cash dominates). Not an alpha source.
- **Portfolio (integration+main):** `portfolio_optimizer.py` (CVXPY RegimeMarkowitz / native
  fallback), `portfolio_optimization/state/analytics/replacement/constraints/pipeline`,
  `capital_reservation`, native `risk/portfolio_allocator.*`. Advisory; RiskEngine+OrderManager authority.
- **Native/Metal/MLX:** `risk_engine`, `portfolio_allocator`, orderbook/market_depth/statArb/
  volatility; Metal `covariance/imbalance/market_breadth/reductions/opportunity_*/monte-carlo`;
  MLX `learning/supervised/mlx_models.py` (guarded, CPU fallback).

## PARTIAL
- **News:** RSS + CNN only (sentiment branch); real + point-in-time, but **no streaming**, no revisions.
- **Options:** only a derived `options_sentiment` quant dimension; no OPRA/indicative/MessagePack/analytics.
- **Monte Carlo:** `metal/monte-carlo.metal` **is implemented + dispatched** (`opportunity_discovery/
  metal_runtime.mm` `portfolio_scenario_pnl`) and **consumed for portfolio VaR/ES** by
  `portfolio_analytics.py scenario_losses` (CPU fallback, CPU/GPU parity). BUT kernel registries
  (`metal_backend.py`, `kernel_registry.cpp`) still mark it "blocked" — **stale-registry
  documentation lag** (reconcile, don't re-implement). Remaining MC kernels genuinely unwired.
- **Sentiment live-feed verification:** offline only; live SIP entitlement/failover not verified.

## DUPLICATE / OVERLAP
- Sentiment `feed/manager.py` (advisory SIP↔IEX) overlaps integration's canonical execution-grade
  `feed_registry.py`/`feed_transition.py`/`session_feed.py` — must stay advisory, subordinate to canonical.
- Regime vocabularies across deterministic / Markov / sentiment engines — need an explicit precedence contract.
- `trade.py`/`conftest.py`/`pyproject.toml` edited on both (pre-M10 base) — see conflicts.
- **This session's `cengine/caspi/monte_carlo.py`** complements (GBM + block bootstrap + MAE/MFE +
  prob-positive scenario generation) the existing portfolio-VaR `scenario_losses`; a future step may
  unify VaR/ES. Not a strict duplicate (different purpose), but noted for §9.

## MISSING (confirmed absent on all refs)
- Alpaca **news websocket** (`/v1beta1/news`), article revisions.
- **OPRA/indicative options streaming**, MessagePack options decoding, options analytics.
- **Kalman filter, particle filter, state-space/Gaussian-process** inference — zero hits.
  ("Bayesian" exists only as LinUCB posterior + Dirichlet in the Markov model + TPE search option.)
- **Gaussian HMM** — existed only as a sentiment-branch *candidate* (`regime_candidates.py` hmmlearn,
  causal). **This session added a dependency-free `GaussianHMM` on integration** (`learning/regime_models/gaussian_hmm.py`).
- `cengine/caspi/` package — greenfield (**created this session**).

## INTEGRATION CONFLICTS vs canonical integration branch
1. `trade.py` — MAJOR: integration +687 vs sentiment +267 off the same pre-M10 base; sentiment's 6
   hooks (`CENGINE_SENTIMENT`-gated construction + detached `_run_sentiment` loop + dashboard merges)
   must be **hand re-applied** onto M10 trade.py (cherry-pick will not apply cleanly).
2. `conftest.py`, `pyproject.toml` — overlapping additive edits (merge both).
3. `.env.example` — clean.
4. **Account isolation:** sentiment reads generic `ALPACA_*` + writes a GLOBAL `data/lakehouse/sentiment/`;
   must be routed through account2's `instance_config.py` (fail-closed per-account creds + namespaced
   lakehouse) so account02 never shares/leaks creds or data.
5. Feed authority: sentiment FeedManager must consume the canonical `feed_registry` and stay advisory.
6. Execution-eligibility: sentiment already routes via `ExecutionAuthorization.NONE` (aligned) — keep shadow.
7. Persistence: sentiment lakehouse writes should flow through the M10 persistence worker, not a parallel sink.

## INTEGRATION GUIDANCE (history-preserving)
- **Clean path-scoped cherry-pick:** `cengine/sentiment/**`, `tests/test_sentiment*`, `tests/test_feed_manager.py`,
  `docs/MILESTONE_9*`, `.env.example` block, pyproject optional-deps groups.
- **Hand re-apply:** trade.py sentiment hooks; conftest reconcile; `SentimentConfig`/`SentimentLakehouse`
  → account-scoped `InstanceConfig` + persistence worker; FeedManager subordinated.
- **Do NOT bring:** pre-M10 runtime-stabilization commits (superseded by M10) + `run_m9.py`.

## NEGATIVE FINDINGS TO PRESERVE
- Sentiment: no deployable edge claimed; deterministic classifier authoritative; learned params DEFERRED.
- CPU beats MPS for short-sequence FinBERT (12.9ms vs 29.6ms) — benchmark, don't assume GPU.
- Genuine point-in-time historical news sentiment cannot be manufactured → prospective shadow only.
- ATPI (M9): no economic edge (AUC≈0.71=vol, H1 rejected) — not an alpha source.
- HMM/GBM regime models are non-authoritative candidates; deterministic/Markov stack authoritative.
- `scenario_losses` is explicitly "gaussian_simulation_not_a_forecast".
