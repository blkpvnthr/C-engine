# Feature Audit (V12 M3 — initial)

## QUBO-8 subset is volatility/risk, not directional

The previously selected QUBO-8 features:

| Feature | Nature |
|---|---|
| `1m_last_range_pct` | range / volatility |
| `1m_std_return` | dispersion / volatility |
| `5m_last_range_pct` | range / volatility |
| `5m_mean_range_pct` | range / volatility |
| `5m_std_range_pct` | range dispersion / volatility |
| `15m_last_range_pct` | range / volatility |
| `bayes_barrier_15_0_timeout` | barrier survival / timeout (volatility-driven) |
| `bayes_barrier_30_0_timeout` | barrier survival / timeout (volatility-driven) |

**Verdict: all 8 are volatility/range/survival features — none encode return direction or momentum.**
A subset optimized for supervised (barrier/range) forecasting is therefore *not* expected to be optimal
for an RL economic/directional objective. This matches the directional-edge gate result: the system can
characterize *how much* price moves (volatility) far better than *which way* (direction).

## Available representations to audit (deferred to full M3, gated)
Raw-304, expanded-1534, QUBO-8/16, balanced, mutual-information, PCA, UMAP, FFNN, V11 native, LightGBM
predictions, Bayesian posteriors, joint-instrument predictions, barrier/survival, candle geometry.

## Method plan (when edge gate is met)
Pearson/Spearman IC, conditional mutual information, LightGBM+TreeSHAP, grouped ablation, permutation
importance, LASSO/Elastic-Net, Bayesian shrinkage, redundancy clustering, PCA/UMAP, FFNN reps, QUBO,
regime-conditioned stability, walk-forward selection — scored against the *economic/directional* objective,
at feature budgets 8/16/32/64/128/256/512/full, with continuous-vs-sparse availability distinguished and
no future-derived interpolation. Deliverables: FEATURE_REGISTRY.json, FEATURE_IMPORTANCE.csv,
FEATURE_REDUNDANCY.csv, FEATURE_STABILITY.csv, FEATURE_LEAKAGE_AUDIT.json, OPTIMAL_{DDQN,SAC}_FEATURES.json.

Status: **gated** on a demonstrated conditional edge (ACCEPTANCE_REPORT.md).
