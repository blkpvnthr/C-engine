# V12 Conditional Statistical Campaign Hypothesis — Review (M0–M4)

Bounded investigation on the existing minute-bar lakehouse + the real-tick pilot. No new backfill, no
multi-day pivot, no RL training. Controls preserved.

## M0 — The −93.7 OOS R² is real "no edge", with an inflated magnitude

`L1_NEGATIVE_RESULT_DIAGNOSTICS.json`. Winsorizing and de-overlapping do **not** rescue the OOS R²
(stays −85 to −107), so it is not an outlier/overlap bug. Root cause: a **genuinely ≈ zero linear
signal** — OLS fits an unstable, oversized slope so the out-of-sample prediction variance is **94× the
target variance**, which drives R² far below 0 (a known R² pathology when true signal ≈ 0). Sign
accuracy is inconsistent across sampling (0.476 overlapping vs 0.540 non-overlapping) on a small
effective N (~354) → no stable directional edge. **Verdict:** the unconditional short-horizon order-flow
hypothesis genuinely lacks edge; the −93.7 magnitude was a correct-direction but inflated symptom. The
original finding is preserved; this motivates the pivot to conditional economic expectancy.

## M1/M3 — Conditional statistical-target economic expectancy (the right gate)

`CONDITIONAL_EXPECTANCY_REPORT.json`, `STATISTICAL_TARGET_REGISTRY.json`, `TARGET_SURVIVAL_MODELS.json`.
Long-only breakout setups (causal next-open entry, statistical target, protective stop), zero-cost,
first-passage to target/stop/close, session-block bootstrap + BH-FDR. **Expected return — not accuracy —
is the gate** (a 16%-win-rate setup can be +EV with asymmetric payoff).

| setup | val gross | eval gross | eval win | net val (−12bps) | net eval |
|---|---|---|---|---|---|
| IB_breakout_1x | +4.23 | +1.93 | 0.156 | −7.8 | −10.1 |
| IB_breakout_0.5x | +2.99 | +0.32 | 0.368 | −9.0 | −11.7 |
| prior_high_breakout | +1.85 | +1.12 | 0.323 | −10.2 | −10.9 |
| OR_breakout_0.5x | +0.78 | +0.23 | 0.514 | −11.2 | −11.8 |
| OR_breakout_1x | +1.24 | −0.91 | 0.436 | −10.8 | −12.9 |

**Key result:** several conditional setups are **positive gross in BOTH phases** (BH-FDR significant) —
unlike the unconditional/microstructure hypotheses. The methodology is **not economically empty**. But
the gross edge (~1–4 bps) is an order of magnitude below the realistic ~12 bps round-trip cost → **net
negative; no setup survives cost OOS.**

## M2 — Microstructure incremental utility: none for direction; retain for execution

`MICROSTRUCTURE_INCREMENTAL_UTILITY.json`. Real-tick L1-M4 showed no short-horizon directional utility.
Reframed per spec as an **execution/confirmation** input — the only plausible channel to shrink the
effective spread paid and turn a +2–4 bps gross edge net-positive. Not admitted as a directional predictor.

## M4 — Theoretical-average campaign benchmarks (A/B/H)

`CAMPAIGN_BENCHMARK_RESULTS.json` (IB_breakout_1x, evaluation). A cash = 0. B single-entry: gross +1.93,
net −10.1 bps, CVaR₅ −273 bps. H theoretical-average campaign (tester+add+partial): gross +1.03, net
−11.0 bps, **CVaR₅ −161 bps (≈ half B's tail) and lower downside variance**. The theoretical-average
machinery (campaign.py, 7 tests) works and **reduces tail risk**, but is a risk tool, not an alpha
source; cash dominates net-of-cost. Theoretical-average reduction is never rewarded — only realized P&L.
