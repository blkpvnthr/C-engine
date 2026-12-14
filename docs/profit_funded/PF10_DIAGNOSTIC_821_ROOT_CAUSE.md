# PF10 Diagnostic — Root Cause of the $821 Account Inactivity

**Status:** evidence-complete · **Method:** decision-funnel instrumentation on genuine data
**Baselines:** `results/backtests/gated_E02_821/`, `gated_E06_10k/` preserved as immutable;
diagnostic re-runs written to `results/backtests/diag_E02_821_funnel/`, `diag_E06_10k_funnel/`.

> Per directive: *"Do not assume the cause before obtaining evidence."* This report states the
> cause only after instrumenting every decision. No code path was changed to reach the conclusion;
> instrumentation is default-off and the gated artifacts are byte-reproducible.

## Dataset

- Symbols: SPY, QQQ, AAPL, MSFT, NVDA
- Range: 2022-01-01 → 2024-12-31, **780 aligned daily sessions** (common-session calendar)
- Source: Alpaca 1-min → daily resample (V13 panel, adjustment=all), native-risk-gated

## Finding (definitive)

The $821 account went inactive because of **whole-share quantization starvation**, *not*
intentional cash retention, *not* a risk-engine rejection, *not* a cash constraint.

### Decision-funnel outcome distribution — $821 account (3,900 symbol-bars)

| outcome         | count | share  |
|-----------------|-------|--------|
| **not_viable**  | 1,874 | 48.1%  |
| no_signal       | 1,806 | 46.3%  |
| hold            |    96 |  2.5%  |
| buy             |    62 |  1.6%  |
| protect_exit    |    62 |  1.6%  |
| insufficient_cash | **0** | 0.0% |
| risk_rejected   | **0** |  0.0%  |

- **Every one of the 1,874 `not_viable` outcomes carries the reason `rounds_to_zero_shares`.**
  The equity-aware tester budget (a fraction of $821) floored to **zero whole shares** for every
  symbol-bar it was evaluated on where the price exceeded that budget.
- **All 62 buys were NVDA** — the only symbol cheap enough (≈$30 in early 2022) that one whole
  share fit inside the tester budget. Once NVDA appreciated past the budget, even NVDA became
  unaffordable as a single whole share.
- **Last active session: 309 / 780.** The account then sat **fully idle for 471 sessions (60% of
  the horizon)** and ended at **$821.91** — essentially its starting value.
- `not_viable` bars: median equity **$821.91** vs median price **$315.02** — the per-position
  tester budget was an order of magnitude below a single share of SPY/QQQ/MSFT.

### Distinguishing the two hypotheses (the directive's acceptance criterion)

- **Intentional cash retention** → would appear as `hold` / `no_signal` with cash deliberately
  idle. Observed: only 2.5% `hold`.
- **Inability to construct a viable position** → appears as `not_viable: rounds_to_zero_shares`.
  Observed: **48.1%**, and `insufficient_cash = 0`, `risk_rejected = 0`.

**Conclusion: inability to construct a viable position under whole-share execution.** The native
RiskEngine never rejected an order and buying power was never the binding constraint; the binding
constraint was integer-share quantization at `fractionable = not gating` (i.e. whole-share mode was
forced on because orders were natively risk-gated).

### $10k account (contrast)

Same mechanism, less severe: **33.4% `not_viable: rounds_to_zero_shares`**, but the account could
afford whole shares of several names, stayed active through session 780, and ended **+1.12%**
($10,112.37). It too was heavily under-deployed (capital-utilization analytics to follow, §8).

## §11 — NVDA split-adjustment integrity: CLEAN

Checked for an unadjusted-split discontinuity (a ≥3× single-session price ratio):

| symbol | bars | max 1-day ratio | min 1-day ratio | verdict |
|--------|------|-----------------|-----------------|---------|
| NVDA   | 781  | 1.239           | 0.884           | CLEAN — no split artifact |
| AAPL   | 780  | 1.091           | 0.939           | CLEAN |

NVDA's 10:1 split (June 2024) is already reflected (prices range $11–$149 continuously), confirming
the archive is split + dividend adjusted. The inactivity is **not** a data artifact.

## Remediation (next, §4)

Enable **fractional-share execution** so the tester budget deploys proportionally instead of
flooring to zero. Under fractional sizing the $821 account can hold a genuine (sub-1-share) tester
position in any symbol, remain active across the horizon, and actually exercise the profit-funded
lifecycle (scale / harvest / reload / protect) the methodology depends on. Whole-share mode remains
available and is the correct model where a venue/account is genuinely whole-share only.

> Improved returns are **not** claimed and are **not** the acceptance criterion. The acceptance
> criterion is a correct simulation that can exercise the complete methodology. This diagnostic
> establishes *why* the current simulation could not, on a small account.

## §4 + §8 — Remediation result (fractional execution, genuine data)

Re-ran both accounts with `allow_fractional=True` (new dirs `diag_E02_821_frac/`,
`diag_E06_10k_frac/`; whole-share baselines untouched). Fractional orders are gated by their exact
notional through the native RiskEngine (the sole authority — no risk logic reconstructed).

| account | mode | mean capital deployed | buys | last active session | ending equity |
|---------|------|-----------------------|------|---------------------|---------------|
| $821    | whole-share (baseline) | **0.5%** (median 0.0%) | 62 (NVDA only) | 309 / 780 | $821.91 |
| $821    | fractional             | **16.9%** (median 15.9%) | 5 (all symbols) | 6 / 780 | $938.28 |
| $10k    | whole-share (baseline) | **2.0%** (median 1.8%) | 259 | 780 / 780 | $10,112.37 |
| $10k    | fractional             | **8.6%** (median 9.1%) | 263 | 780 / 780 | $10,342.51 |

- Whole-share starvation is eliminated: the $821 account now **constructs a viable position in
  every symbol** (not just NVDA) and deploys ~17% of equity instead of ~0%.
- Ending equities are **not** a performance claim — this is an uncertified integration run on a toy
  policy in a rising market; PF12 does the cost-realistic, out-of-sample validation.

### Honest limitation this exposed (motivates §6)

With fractional entry, the $821 account enters once per symbol then **holds 99.7% of the remaining
symbol-bars** — it goes "active 6/780" not because it is starved but because the *demonstration
policy* only implements **tester-entry + protective-exit**. It has no Scale / Harvest / Reload /
Rotate stages, so once each symbol holds a tester it is never flat again and never re-engaged. The
simulation can now *fund and hold* positions correctly, but it still cannot exercise the **complete**
profit-funded lifecycle. Per the directive, the full lifecycle policy in the backtester (§6) is the
prerequisite before any expensive RL training — fractional execution (§4) was the necessary first
unblock, not the finish line.
