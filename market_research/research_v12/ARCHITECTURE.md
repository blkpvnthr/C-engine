# V12 Architecture

Statistically-informed, variance-optimized hybrid DDQN/SAC intraday trading research engine. Strictly
additive to `market_research/`; reuses the certified V11.2 execution core and validated upstream research.

## Layers
1. **Execution core (reused, certified — V11.2)** — INT64 microshare/whole-share inventory, FP64 cash,
   vectorized multi-portfolio env, batched Metal inference, exact action masks, fill auditing, session
   checkpoints, scalar-vs-batched + scalar-vs-vectorized parity (fp64-cpu authoritative, fp32-mps 99.999%).
2. **Statistical intelligence (M2 — built)** — `statistics.py`: causal OR (09:35) / IB (10:30) / daily-range
   / prior-session structure; Beta-Binomial posteriors with monthly point-in-time snapshots; dynamic
   statistical-target registry schema; cited-probability test; directional-edge gate.
3. **Campaign accounting (M4 — built)** — `campaign.py`: theoretical-average B=A−(R−C)/Q from actual fills;
   tester/core/tactical; MFE/MAE; break-even distinct from equity loss.
4. **Observation architecture (M3/M10 — schema)** — 14 branches (RL_OBSERVATION_SCHEMA.json) organized by the
   statistical-trading methodology; availability masks enforce 09:35 / 10:30 causality.
5. **Distributional RL (M6 — scaffolded, reused V11.2)** — QR-DQN (64 quantiles) dueling value head +
   TQC quantile twin critics; CVaR/variance risk objectives; `dist_model.py` + `dist_trainer.py` +
   `risk_select.py`, correctness verified on synthetic MDP.
6. **Portfolio optimization (M6/ATLAS)** — reuse `cengine/peao` equity-aware optimizer (V11.2 M4 adapter) +
   ATLAS classical/QUBO reference; independent risk constraints preserved; no quantum-advantage claim.
7. **Reward** — r_t = 10000·(E_{t+1}−E_t)/E_session_start (bps), γ=1, finite episode, reconciles to daily P&L.

## Gate
Economic edge must be demonstrated (directional/conditional) before M6–M10 training. Current gate:
**NOT MET** (see ACCEPTANCE_REPORT.md) — OR breakout continuation ≈ 51%, gross intraday expectancy ≈ 0.

## Reuse map
V3/V4 candle geometry · V5 directional/quantile/barrier · V6 MLE/Ridge/QUBO · V7 Bayesian · V8 cross-instrument ·
V9/9.1 PCA/UMAP/FFNN/regime · V10 execution sim · V11.1 LightGBM/SHAP/DDQN+SAC · V11.2 numerical execution core.
