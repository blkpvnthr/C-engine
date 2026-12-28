# Market Research V13 — Multi-Day Horizon & Volatility/Options Edge Discovery

**Mandate.** Pivot from the (exhausted) intraday equity/ETF horizon to the **multi-day horizon** where
drift and slower signals live, and probe **volatility/options**, under the standing falsification-first
rule: a strategy is false until it survives destruction. The thesis for the horizon change is specific
and sound — at monthly rebalance, the realistic liquid-ETF round-trip cost (~10 bps) amortizes to
~0.1 bp/day, so the cost drag that killed every intraday setup is no longer binding; a candidate need
only beat the right benchmark on **net risk-adjusted** terms out-of-sample.

Strictly additive package `research_v13/` (no edits to any prior code, control, or checkpoint).

## Data (M0) — genuine, total-return, regime-spanning
- **54 symbols** (broad + all 11 sector SPDRs + leveraged/inverse + bonds + commodities + 17 large caps).
- **Daily, dividend+split adjusted (`adjustment=all`)**, Alpaca SIP, **2016-01-04 → 2026-12-11** (~2,752
  days). Dividend adjustment is non-negotiable here: price-only returns would bias cross-sectional
  momentum against high-yield instruments (TLT/HYG/LQD/XLU/XLP).
- Chronological, non-overlapping splits — train 2016–2020, **validation** 2021–2022 (incl. 2022 bear),
  **evaluation** 2023–2026 (untouched during design). Regime composition reported per split; the
  evaluation window is **bull-heavy (718/990 days)**, so long-only beta is flattered there — which is
  exactly why the benchmark, not zero, is the hurdle.
- Provenance + per-symbol SHA-256 in `results_v13/DAILY_ACQUISITION_MANIFEST.json`. Raw data gitignored.

## Method — causal backtest + the right benchmark
- **1-day implementation lag** (signal at close *t* → held into *t+1*), turnover cost charged on
  **drifted** weights, cash earns 0 (conservative). Verified by integrity tests (no look-ahead:
  perturbing future prices cannot change past weights).
- **The question is never "Sharpe > 0."** In a bull holdout any long-only portfolio earns beta. Two
  benchmarks: **buy-hold SPY** (beta) and **equal-weight of the same clean universe** (the *selection-skill*
  hurdle). A real selection edge must beat **equal-weight** out-of-sample, net, with a bootstrap CI
  clearing zero — and beat a **random same-breadth placebo**.

## Findings (M1–M7) — honest and decisive

| Candidate | Eval Sharpe | vs SPY (IR) | **vs Equal-Weight (IR, 95% CI)** | Placebo p | Verdict |
|---|---|---|---|---|---|
| risk_parity_clean | +1.58 | −0.32 | **−1.44 [−2.54, −0.58]** | N/A (full-breadth) | **REJECT** |
| voltarget_risk_parity | +1.56 | −0.45 | −1.46 [−2.57, −0.59] | N/A | **REJECT** |
| equal_weight_clean | +1.62 | +1.24 | 0.00 (is benchmark) | N/A | QUARANTINE |
| ts_momentum_126 | +1.39 | +0.40 | **−0.73 [−1.57, +0.28]** | 0.98 | **REJECT** |
| voltarget_ts_momentum | +1.35 | −0.11 | −1.21 [−2.11, −0.34] | 1.00 | **REJECT** |
| xs_momentum_126_5 | +1.15 | +0.73 | +0.53 **[−0.38, +1.52]** | 0.69 | QUARANTINE |
| st_reversal_10_10 | +1.20 | +0.62 | +0.21 **[−0.71, +0.98]** | 0.80 | QUARANTINE |

**No ACCEPT.** The decisive facts:
1. **Nothing beats equal-weighting the same universe out-of-sample.** The selective strategies'
   excess-vs-EW CIs all include zero; the "winners" vs SPY (risk-parity, momentum) are actually *worse*
   than equal-weight.
2. **The selection signal loses to random.** For the genuinely selective strategies, a random
   same-breadth allocation beats the momentum/reversal pick 69–80% of the time (placebo p). The signal
   adds no value; it subtracts it.
3. **What beats cap-weighted SPY is the equal-weight/diversification tilt** — real, but non-proprietary,
   placebo-degenerate, and regime-dependent (a bull-holdout artifact, not alpha). → QUARANTINE, not edge.
4. TS-momentum was positive vs EW *in validation* (+0.97) and **negative in the holdout** (−0.73):
   the canonical non-durable, parameter-tuned result. → REJECT.

This reproduces, at the multi-day horizon and with proper benchmarking, the same scientific conclusion
every prior arc reached: **no durable selection/timing edge in this universe.**

## Volatility / Options (M6) — bounded, honest
SPY ~30-DTE ATM **short straddle**, monthly, held to expiry, net of a conservative entry spread, measured
in P&L space (Alpaca exposes no IV/greeks). **26 cycles (2024-07→2026): mean +0.85%/cycle (~+10%/yr),
69% win — but t = +1.57, p = 0.12 (not significant), worst month −6.9%.** The textbook short-vol
signature: positive mean, high hit rate, fat left tail, too few cycles to falsify. **Verdict:
NEED-MORE-DATA.** Consistent with a real volatility risk premium; not certifiable or deployable on 26
cycles with unmodeled tail/assignment/margin risk. No claim; RL gate stays closed for options.

## Forward certification (M8) — the only promotion path
`forward_certify.py` freezes the candidate set + **equal-weight benchmark** + gate (config-hashed at
cutoff 2026-12-11), and records each forward month **once, immutably**. Certification stays **PENDING**
until ≥24 genuine forward months accrue **and** a candidate's forward excess-vs-equal-weight bootstrap
CI clears zero. 0 forward months exist today (correct); machinery validated by a labelled in-sample
dry-run. This is how a QUARANTINE candidate — or the options VRP as cycles accumulate — could ever earn
promotion, on data no design choice has touched.

## RL training gate (M9) — **CLOSED**
`rl_gate.py` (reproducible, reads the frozen evidence): the RL allocator is a *capital allocator, not an
alpha source*. It may train only on an M7 **ACCEPT** or an M8 forward **PASS**. Neither exists. Training
an "allocator" on a signal that does not beat equal-weight would fit noise. **Gate CLOSED.** No threshold
was moved to open it.

## Decision
**REJECT (no deployable multi-day selection edge); options VRP = NEED-MORE-DATA.** The durable, positive,
*honest* result is narrow and non-proprietary: the equal-weight/diversification premium over cap-weighted
SPY (portfolio construction, not alpha). The promotion machinery (M8) is now in place so that any future
candidate — equity or options — is judged on genuinely untouched forward data before any RL training or
deployment. No fabrication, no benchmark softening, no cherry-picked regime.

## Reproduce
```bash
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MKL_NUM_THREADS=1
python research_v13/acquire_daily.py        # M0 (network; writes gitignored parquet + manifest)
python research_v13/run_core.py             # M1-M5 baselines + momentum/reversal + vol overlay
python research_v13/falsify.py              # M7 falsification battery (vs SPY + vs equal-weight + placebo)
python research_v13/options_vrp.py          # M6 bounded options VRP probe (network)
python research_v13/forward_certify.py      # M8 freeze + forward ledger (PENDING)
python research_v13/rl_gate.py              # M9 gate decision (CLOSED)
python -m unittest research_v13.tests.test_v13 -v    # 12 integrity tests (causality/lag/gate)
```
