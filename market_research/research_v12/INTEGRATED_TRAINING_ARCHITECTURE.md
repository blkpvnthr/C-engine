# V12 Integrated Training Architecture (M17–M22) — three foundations, honest status

Three foundational methodologies, each tested falsification-first on the existing minute-bar lakehouse
(no tick backfill), zero theoretical cost, strictly long-only, causal, 24 GiB Metal budget:

1. **Conditional intraday statistics** (statistics.py / target_expectancy.py) — statistical targets +
   economic expectancy. Small positive GROSS OOS (~1–4 bps), net-negative after 12 bps cost.
2. **Theoretical-average campaign management** (campaign.py) — exact B=A−(R−C)/Q accounting. A risk tool
   (halves tail CVaR; stops, not staging, drive the reduction), not an alpha source.
3. **Multiscale trend following** (trend.py) — causal daily SMA60/SMA260 + intraday SMAs. **Tested and
   falsified at the intraday horizon** (this section).

## M17 trend features
`TREND_FEATURE_REGISTRY.json`, `MULTISCALE_TREND_STATISTICS.json`. Daily SMA60/SMA260 from strictly-prior
RTH session closes (excludes the current incomplete daily close); derived slope/accel/distance/crossover-
age/vol-normalized; intraday completed-bar SMA spreads; ≥260-session warmup, availability-masked. 67,313
of 106,720 setup instances have a defined daily trend.

## M18/M22 trend-conditioned expectancy — the gate (`TREND_CONDITIONED_EXPECTANCY.json`)
Conditioning the long breakout setups on the instrument's own daily trend runs **opposite** to the
trend-following hypothesis: long breakouts fare **worse** in bullish daily trends and **better** in
bearish ones (IB_breakout_1x eval: bullish −0.86 vs bearish +11.40 bps; strong-uptrend tercile negative
across all setups) — an intraday mean-reversion signature. **After BH-FDR correction, no trend-
conditioning difference is significant.** Timing-vs-drift (setup minus passive buy-and-hold) is small.
→ Trend conditioning does **not** robustly improve intraday economic expectancy.

## M19 trend benchmarks (`TREND_FOLLOWING_BENCHMARKS.json`)
Standalone long-when-bullish daily trend = passive market **drift (beta)**, reported separately from
intraday timing per M22. The intraday agent still liquidates by session end; the multi-day trend
strategy is kept distinct from the intraday environment.

## M20 trend observation branch (`TREND_OBSERVATION_SCHEMA.json`)
Daily (10) + intraday (4) trend features, causal/masked; DDQN use = selection/abstention, SAC use =
sizing/protective/retention. **Admission status: OPTIONAL CONTEXT — not load-bearing.**

## M21 trend-feature RL ablation (`TREND_FEATURE_ABLATION.json`)
Stage-C selector, base vs base+trend features, 3 seeds: adding the trend branch changes
improvement-over-take-all by **−0.04 bps (val) / +0.05 bps (eval)** — zero within cross-seed noise. Trend
features add **no reliable RL selection utility**, consistent with M18.

## Integrated verdict
All three foundations are implemented, reconciled, and tested. Conditional statistics provide a small
non-robust gross signal; theoretical-average campaigns manage tail risk; **trend following adds no
intraday edge** (falsified as a conditioning variable, an RL feature, and a standalone alpha — it is
beta). Published long-horizon trend evidence does **not** transfer to this intraday universe. The
binding constraint remains execution cost; the admission gates are unchanged: bounded zero-cost
theoretical research is authorized, deployment is not. No capacity scaling, no full training, no
fabricated results, controls preserved.
