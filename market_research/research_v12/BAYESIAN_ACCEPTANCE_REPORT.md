# C-Engine Bayesian Adaptive RL — Acceptance Report (M0–M15)

Implementation on the existing repo, deterministic/cheap methods first, RL training gate kept closed
until the statistical foundation qualifies. Preserves C-Engine/ATLAS/STRIX/GLACIAL boundaries, all prior
findings, controls and checkpoints. No live trading, no orders, no credential/service changes.

## Status taxonomy (per §7) — see `CAPABILITY_MATRIX.json`
Implemented+tested this phase: `bayes.py` (M4), `mcmc.py` (M5), `decision_theory.py` (M6),
`thompson_select.py` (M7), `edge_decay.py` (M4 change-point). Reused: V11.2 integer ledger/vec-env,
V12 statistics/setups/campaign, `cengine/peao` optimizer (M9). Scaffolded/gated: distributional RL
(M10/M12), 250M model, STRIX verification, GLACIAL wiring. **28 V12 tests + V11.2 core pass.**

## Mathematical methods implemented (BMH Ch 3/5/6 — concepts, no TFP dependency)
- **Conjugate first (Ch 6):** Beta-Binomial success model (posterior, credible interval, predictive);
  prior/likelihood/posterior/predictive kept separate; each datum folded once (no double counting).
- **Decay & hierarchy (Ch 6):** exponentially-discounted Beta-Binomial (half-life) with ESS; empirical-
  Bayes hierarchical shrinkage (no indiscriminate pooling); Normal-Inverse-Gamma for return expectancy.
- **Change-point (Ch 3):** Adams–MacKay BOCPD (Beta-Bernoulli) for edge-decay detection.
- **MCMC (Ch 3):** random-walk Metropolis-Hastings + R-hat + ESS (offline; conjugate used in hot path,
  per "do not use MCMC where conjugate suffices").
- **Decision theory (Ch 5):** a* = argmin_a E_{θ|D}[L(a,θ)] with asymmetric (downside-weighted) loss and
  reward-hacking guards (cash not free vs +EV; unrealized losses penalized; no tiny-size ratio gaming).
- **Bandit (M7):** Gaussian (NIG) contextual Thompson sampling vs cash/uniform/UCB/empirical.

## Decisive empirical findings (real data, honest)
1. **Edge decay (M4, `EDGE_DECAY_REPORT.json`):** IB breakout setups had a statistically-significant
   EARLY daily edge (IB_1x early +6.33 bps, 95% CI **[+0.7, +12.0]**) that **decayed to insignificance**
   (late +0.75 bps, CI [−5.7, +7.3] — straddles 0). No setup's late-period CI is above 0. The edge is
   **non-stationary**, confirming the surgical-holdout result with proper Bayesian machinery.
2. **Bayesian strategy selection (M7, `STRATEGY_SELECTION_BENCHMARK.json`):** on the held-out test,
   zero-cost Thompson −0.26 bps/day vs cash 0; at realistic cost **cash dominates** (Thompson −2.34,
   uniform −12.35). A calibrated Bayesian selector learns to abstain but **cannot create positive net
   expectancy** from non-stationary weak signals.
3. **Decision theory (M6):** verified to prefer +EV actions over cash and to abstain when all arms are
   −EV — the correct, non-exploitable behavior given the evidence.

## Research admission gates (§5) — status
| Gate | Status |
|---|---|
| Data integrity / provenance | PASS (hashes, PIT discipline) |
| Statistical validity / posterior calibration | PASS (conjugate + diagnostics; BOCPD) |
| Minimum effective sample size | PASS (ESS tracked, decay-aware) |
| **Positive net OOS expectancy under realistic cost** | **FAIL** (nothing durable; edge decays; cash dominates net) |
| Robustness across periods | **FAIL** (IB edge decays; late CIs straddle 0) |
| Improvement over baselines | **FAIL** (Thompson ≤ cash net; empirical +0.9 bps zero-cost only, not durable) |

**Full RL training gate: CLOSED.** No strategy or policy qualifies. Reported, not engineered around —
no criteria changed, no leakage introduced, no favorable period cherry-picked. Failed strategies retained
in the registry with rejection rationale.

## Conclusion & recommended next milestone
The Bayesian layer is correct, calibrated, and cost/risk-aware — and it makes the honest result sharper,
not softer: the statistical setups' edge is **weak and non-stationary** (decays from significant to
insignificant), so neither Bayesian selection nor RL training is justified. The binding issues are
signal durability and (secondarily) cost — not model sophistication or capacity.

**Recommended next research milestone (unchanged, now Bayesian-confirmed):** either (a) a different
horizon/universe/objective where a durable edge may exist, or (b) stand up an **authorized paper-trading
forward-evaluation harness** so any future candidate is certified on a genuine untouched forward window —
the one thing every prior and current finding says is required before any promotion. Do not launch
expensive training to chase a decaying edge.

## Reproduce
```bash
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MKL_NUM_THREADS=1
python -m unittest market_research.research_v12.tests.test_bayes -v        # M4/M5/M6 (9 tests)
python market_research/research_v12/edge_decay.py                          # M4 edge-decay (~5s)
python market_research/research_v12/thompson_select.py                     # M7 selection (~14s)
```
