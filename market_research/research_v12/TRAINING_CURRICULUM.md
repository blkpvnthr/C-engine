# V12 Staged Training Curriculum (M38) — status & gating

Staged, smallest-first; each stage gated on measurable incremental learning. Zero-cost, long-only.

| Stage | Scope | Status |
|---|---|---|
| 1 Statistical/temporal pretraining | trend/target/time-to-target/quantile representations | features built + tested (statistics/trend/target_expectancy); no robust edge |
| 2 Auction setup recognition | ORB/IB/VWAP/volume-profile/power-hour/prior-session | setups implemented + economic expectancy measured (auction_setups); causal labels |
| 3 Opportunity selection / abstention | DDQN take/abstain | **bounded Stage-C pilot RUN** (rl_pilot): weak, non-robust (+1.8/+0.96 bps zero-cost; not all seeds) |
| 4 Risk & position sizing | SAC size/stops/targets/risk-budget | **GATED** — schema (RISK_SIZING_BENCHMARKS); scaling not justified by Stage 3 |
| 5 Campaign management | tester/core/tactical/theoretical-avg | accounting built + benchmarked (campaign.py, A–H); **training GATED** |
| 6 Temporal & capital allocation | competing opportunities, exposure duration | analyzed (temporal_edge, sequential-allocation); **training GATED** |
| 7 Joint distributional optimization | DDQN+SAC+ATLAS+campaign+risk | **GATED** — no robust Stage-3 learning; do not scale toward 250M |

**Gate to advance past Stage 3:** a robust (all-seed-positive, out-of-cross-seed-noise) zero-cost
improvement over take-all. Current Stage-3 result is within cross-seed noise → **do not advance or scale.**
A larger network cannot manufacture absent signal; capacity is not increased.
