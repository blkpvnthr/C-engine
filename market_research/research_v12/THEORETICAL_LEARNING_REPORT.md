# V12 Theoretical Learning — Revised Gates, Reference Policies & Bounded RL Pilot (M8–M16)

Preserves commit `8f3acd2` / tag `mr-v12-conditional-gate` and all prior findings. Separates theoretical
RL-research readiness from economic deployment readiness. Zero theoretical cost, strictly long-only,
no margin/short, leverage ≤ 1, cash-constrained, causal. No live trading. No capacity scaling.
Negative realistic-cost results are NOT reinterpreted as positive performance.

## M8 — Four independent admission gates (`ADMISSION_GATES.json`)

| Gate | Status | Basis |
|---|---|---|
| 1 Software & accounting | **PASS** | V11.2 ledger + V12 campaign + microstructure tests pass; integer↔float reconcile ≤3e-5; M7 cert fp64 batched==scalar |
| 2 Zero-cost theoretical research | **PASS** | conditional setups positive gross OOS both phases (BH-FDR sig) |
| 3 Realistic-cost economic | **FAIL** | no setup survives ~12 bps round-trip OOS (net −8…−13 bps) |
| 4 Independent OOS certification | **FAIL** | evaluation window repeatedly inspected → exploratory, not a clean holdout |

→ **Theoretical (zero-cost) training AUTHORIZED** (gates 1–2). **Deployment / profit claims NOT authorized** (gates 3–4). The earlier gate wrongly conflated these.

## M11 — All eight reference policies A–H, exposure-matched (`CAMPAIGN_BENCHMARK_RESULTS.json`)

IB_breakout_1x, evaluation (exploratory), zero training cost, per-$-deployed:

| policy | gross bps | net (−12bps) | CVaR₅ bps | win |
|---|---|---|---|---|
| A cash | 0 | 0 | 0 | — |
| B target-only | +2.13 | −9.87 | −302 | 0.51 |
| C +fixed stop | +1.93 | −10.07 | −273 | 0.50 |
| D +trailing stop | +1.75 | −10.25 | −259 | 0.48 |
| E tester+expand | −12.5 | −24.5 | −281 | 0.46 |
| F core/tactical | −13.0 | −25.0 | −267 | 0.50 |
| G partial+reaccum | −13.0 | −25.0 | −280 | 0.47 |
| H full theoretical-avg | −13.0 | −25.0 | −265 | 0.45 |

**Findings:** (1) Tail-risk (CVaR) reduction comes from **protective stops** (B→C +29 bps, C→D +14 bps),
**not** from theoretical-average staging. (2) **Staged entry (E–H) is detrimental** — adding on strength
(entry+½) buys near local tops in this mean-reverting regime → negative gross. (3) **No policy is
net-positive; cash dominates net.** (4) Results are rule-sensitive / noise-dominated, as expected with no
robust underlying edge. Theoretical-average accounting is correct (campaign.py, 7 tests) and is a
risk tool, not an alpha source. Theoretical-average reduction is never rewarded.

## M12–M15 — Bounded Stage-C RL pilot (`RL_PILOT_RESULTS.json`)

Curriculum Stage C (discrete opportunity selection/abstention). Distributional contextual selector
(QR, 64 quantiles, **26,560 params** — small by design; the spec forbids scaling before demonstrated
learning), 106,720 setup instances, train→validation→evaluation, 3 seeds. Policy: take iff the
CVaR-distorted score > 0; risk-neutral (predicted mean > 0) reported as the primary selection test.

- **Risk-neutral selector**: improves mean zero-cost reward over take-all by **+1.83 bps (val, std 1.38)
  / +0.96 bps (eval)**, abstaining from ~39% of setups → features carry *some* conditional opportunity
  information. **But the improvement is within cross-seed noise (std ≈ magnitude; not all 3 seeds
  positive) → not a robust learned edge.**
- **Risk-averse (CVaR) selector**: abstains from everything (every setup has a negative lower tail).
- Selected-subset gross (~1–4 bps) ≪ realistic 12 bps → still net-negative.

**Verdict:** a weak, non-robust Stage-C learning signal. It does **not** justify scaling toward the
5–10M/250M architecture (a larger network cannot manufacture absent signal) nor advancing to stages D–G.
Honest result; no failure concealed; no capacity substituted for evidence.

## M16 — Cost sensitivity (`RL_PILOT_RESULTS.json` cost_sweep)

Net mean of the selected set turns negative between ~0–2 bps round-trip; empirical break-even is a few
bps, far below the realistic 12 bps. Passive-fill modelling (queue, adverse selection) is out of scope
and not assumed; Level 1 SIP does not establish queue position.

## Bottom line

The revised gates correctly authorize bounded zero-cost theoretical RL research while blocking any
deployment claim. The reference-policy and Stage-C pilot evidence is consistent: the statistical
methodology has a small, non-robust gross signal, risk structure reduces tails but adds no alpha, and
nothing survives realistic cost. **The next justified step is NOT more capacity or more stages** — it is
either (a) a bounded execution-cost-reduction experiment (the binding constraint), or (b) establishing a
genuine forward holdout, or (c) redirecting horizon/universe/objective. Full RL training remains gated.

## Reproduce
```bash
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MKL_NUM_THREADS=1
python market_research/research_v12/admission_gates.py       # M8
python market_research/research_v12/campaign_benchmark.py    # M11 A-H + CVaR decomposition
python market_research/research_v12/rl_pilot.py              # M12-M16 Stage-C pilot (3 seeds, ~45s)
```
