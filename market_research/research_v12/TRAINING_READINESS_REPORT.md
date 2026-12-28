# V12 Training Readiness — M7 Research Admission Gate

**Decision: GATE NOT MET. Do not launch full RL training.** Document the failure (per spec) rather than
bypass it. The investigation was bounded, causal, and cost-aware; controls preserved; no training run.

## Gate requirements vs findings

| Requirement | Finding | Pass |
|---|---|---|
| Causal feature availability | OR≥09:35, IB≥10:30, prior@open enforced; no future info | ✅ |
| Valid accounting / inventory reconciliation | integer ledger + campaign.py (7 tests); fills exact | ✅ |
| Positive **theoretical** economic expectancy (gross) | Yes — IB/prior-high breakouts +1–4 bps gross OOS, BH-FDR significant | ✅ |
| Comparison vs cash + simple references | cash=0 dominates **net**; single-entry & campaign net-negative | ⚠️ |
| Quantified uncertainty | session-block bootstrap CIs + BH-FDR (q=0.1) | ✅ |
| Robustness across chronological partitions | gross positive in val **and** eval for IB/prior-high; OR unstable | ⚠️ |
| **Separate realistic-cost sensitivity** | **FAILS** — gross +1–4 bps ≪ 12 bps round-trip ⇒ net −8 to −13 bps | ❌ |
| Advantage not isolated to one instrument/session | pooled across 50 instruments incl. inverse ETFs; broad but tiny | ✅ |
| Evaluation = genuine untouched holdout | **No** — 2024-12…2026-12 repeatedly inspected ⇒ EXPLORATORY | ❌ |

## Verdict

The intended **conditional statistical-target + theoretical-average campaign methodology is NOT
economically empty** — it shows small, OOS-consistent, statistically-significant **positive gross**
expectancy where the unconditional and microstructure hypotheses showed none, and the theoretical-average
campaign structure measurably **reduces tail risk (CVaR)**. This vindicates the hypothesis pivot.

However it **fails the cost-realism gate**: the ~1–4 bps gross edge is an order of magnitude below the
~12 bps realistic round-trip cost, so it is net-negative and cash dominates. Statistical significance at
n≈6,000 is not economic significance at this magnitude. Committing RL-training compute now is not
justified.

## Scientifically-supported next steps (bounded, not training)

1. **Execution-cost reduction is the binding constraint**, not signal discovery. The only path to
   net-positive is paying far less than a full spread — i.e. microstructure-conditioned *patient/passive*
   entry. Design a bounded event-window execution experiment (does L1 order flow time entries to capture
   rather than pay the spread?) before any training. This is the one authorized use of additional,
   bounded SIP retrieval.
2. **Establish a genuine future untouched holdout** (forward paper window) before any performance claim —
   the current evaluation window is exploratory.
3. If (1) cannot plausibly close an ~10 bps gap, the honest conclusion is that this universe/horizon has
   no deployable intraday edge, and research effort should redirect (horizon, universe, or objective),
   not scale model capacity.

## Deliverables produced (results_v12/)
`L1_NEGATIVE_RESULT_DIAGNOSTICS.json`, `STATISTICAL_TARGET_REGISTRY.json`,
`EVENT_CONDITIONED_FEATURE_REGISTRY.json`, `CONDITIONAL_EXPECTANCY_REPORT.json`,
`TARGET_SURVIVAL_MODELS.json`, `MICROSTRUCTURE_INCREMENTAL_UTILITY.json`,
`CAMPAIGN_BENCHMARK_RESULTS.json`, `RL_FEATURE_ADMISSION_REGISTRY.json`, + `CONDITIONAL_HYPOTHESIS_REVIEW.md`.
Code: `target_expectancy.py`, `campaign_benchmark.py`, `microstructure/l1_negative_diagnostics.py`
(reusing `statistics.py`, `campaign.py`, the V11.2 execution core).

## Reproduce
```bash
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MKL_NUM_THREADS=1
python market_research/research_v12/microstructure/l1_negative_diagnostics.py   # M0
python market_research/research_v12/target_expectancy.py                        # M1/M3 + cost gate
python market_research/research_v12/campaign_benchmark.py                       # M4 A/B/H
```
