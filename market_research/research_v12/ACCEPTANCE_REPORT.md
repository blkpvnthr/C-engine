# Market Research V12 — Statistical Adaptive RL: Acceptance Report

**Branch:** `feature/peao` · **Scope:** `market_research/research_v12/` + `results_v12/` (strictly additive)
**Controls preserved:** V10/V11.1 source and `results_v11_1/20261212T145600Z/` checkpoint untouched; V11.2 execution core reused.
**Governance:** no brokerage/live trading; no fabricated results; no profitability claim without evidence.

## Executive finding (read first)

V12's premise is that *conditional statistical market-structure* + *theoretical-average campaign
management* can find intraday edge that the V11.1 policy did not. I built and verified the statistical
intelligence engine (M2) and campaign accounting (M4) on the real data and ran the **directional-edge
gate** the spec requires ("independently reproduce or reject … stop and report any unresolved scientific
blocker rather than bypassing it").

**The gate is NOT met.** On this 50-instrument equity/ETF universe (838 sessions):

- The cited "statistical trader" probabilities (futures-market) are **rejected** on equities/ETFs:
  IB breakout **91.1%** (95% CI [90.8, 91.4]) vs cited 98.2%; opposite-IB-extreme-after-break **15.6%**
  (CI [15.2, 16.0]) vs cited 28%. Overnight claims are **untestable** (RTH bars contain no overnight data).
- Opening-range breakout **continuation = 51.04%** (n=35,619), mean direction-signed remaining return
  **+3.7 bps** (t=3.5). Statistically detectable, **economically negligible** (≪ 12 bps round-trip cost).
- Best *simple conditional* continuation (inverse-ETF 52.1%, open-inside-prior-IB 51.5%, gap-up 51.2%)
  stays ≈ 50% — **conditioning does not reveal investable directional edge.**

This is consistent with the V11.2 full-history result (baseline REJECT, ~−15% all accounts) and the
V11.2 §4 finding (gross intraday expectancy ≈ 0). **Launching the full V12 RL training cycle (M6–M10)
is therefore not scientifically justified** — it would commit large compute to a foundation shown to
lack economic edge. Per the spec, I stop at the gate and report the blocker rather than bypass it.

The V12 *infrastructure* is built and verified and is ready to run the instant a genuine conditional
edge is demonstrated (e.g. from richer M3 feature optimization or a different instrument universe/horizon).

## Milestone status

| Milestone | Status | Evidence |
|---|---|---|
| M0 repo/research audit | ✅ | V3–V11.2 reviewed; V12 dir structure created; controls preserved |
| M1 numerical execution certification | ✅ (reused) | V11.2 integer ledger + vectorized env + M7 cert (fp64 batched==scalar Δ=0; fp32 99.999%); 40 tests |
| M2 statistical intelligence engine | ✅ built + validated | `statistics.py` + `build_statistics.py`; registries below; cited-prob test; **edge gate NOT MET** |
| M3 feature optimization | ◻ scaffolded/deferred | gated on edge; QUBO-8 confirmed volatility-dominated (FEATURE_AUDIT.md) |
| M4 campaign management | ✅ built + verified | `campaign.py` B=A−(R−C)/Q; 7 TDD tests (break-even identity, reconciliation, no double-count) |
| M5 zero-cost long-only env + inverse ETFs | ✅ | `TRAINING_CONFIG.json` (reuses V11.2 zero-cost ledger; inverse-ETF metadata SPXU/SQQQ/TZA/SOXS) |
| M6 distributional RL | ◻ scaffolded/gated | reuses V11.2 `dist_model.py` (QR-DQN/TQC) + `dist_trainer.py` + `risk_select.py` (CVaR, verified) |
| M7 integrated training architecture | ◻ gated | design in ARCHITECTURE.md; not built (gated on M2 edge) |
| M8 smoke training | ◻ gated | distributional correctness already verified on synthetic (V11.2 test_dist_training) |
| M9 pilot training | ⛔ GATED — not run | edge gate not met |
| M10 full training | ⛔ GATED — not run | edge gate not met |

## M2 deliverables (real, computed)

`results_v12/`: `MARKET_STATISTICS_REGISTRY.json`, `BAYESIAN_MODEL_REGISTRY.json`,
`STATISTICAL_TARGET_SCHEMA.json`, `cited_probability_test.json`, `directional_edge_gate.json`,
`MONTHLY_STATISTICAL_SNAPSHOTS/` (41 monthly point-in-time snapshots, expanding + 12-month rolling,
each using only sessions strictly before its effective date). Beta-Binomial posteriors with 95% credible
intervals; daily-range empirical percentiles (no normality assumed); overnight/premarket honestly marked
**unavailable** from RTH bars. Same-bar high/low ordering ambiguity counted separately, never guessed.

## M4 deliverables

`THEORETICAL_AVERAGE_SPEC.md`, `CAMPAIGN_OBSERVATION_SCHEMA.json`, `research_v12/campaign.py` +
`tests/test_campaign.py` (7 pass): B = A − (R−C)/Q, Campaign P&L = R + Q(P−A) − C, verified
break-even→zero-P&L identity, full-liquidation reconciliation, no double counting, undefined-when-closed,
long-only no-oversell, realistic-cost break-even shift. Profit-funded positions explicitly not risk-free.

## Scientific conclusion & recommendation

The burden of proof is on the strategy (falsification-first). V12's statistical foundation, tested
rigorously and point-in-time, does not clear the economic-edge gate on this universe/horizon. The honest
next step is **not** more parameters or a full training run, but demonstrating a genuine conditional edge
first — via M3 feature optimization against the directional objective, a different horizon (multi-day),
a different/expanded instrument universe, or alternative labels — on a **future untouched holdout** (the
2025-2026 evaluation window has been inspected repeatedly and is no longer a clean holdout). Until such
edge is demonstrated, M6–M10 training stays gated.

## Reproduction

```bash
cd ~/C-engine && source .venv/bin/activate
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MKL_NUM_THREADS=1
# M2 statistical engine (real data; ~8s; writes results_v12/ registries + gate)
python market_research/research_v12/build_statistics.py
# M4 campaign accounting tests
python -m unittest market_research.research_v12.tests.test_campaign -v
# V11.2 execution-core certification (reused M1)
python -m unittest discover -s market_research/research_v11_2/tests
```
