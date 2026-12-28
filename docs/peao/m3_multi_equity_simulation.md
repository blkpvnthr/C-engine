# PEAO-M3 — Multi-Equity Simulation Laboratory

**Status: IMPLEMENTATION COMPLETE + genuine-data run executed. Result is a VALID NEGATIVE:
the equity-conditioned policy removes the small-account *exclusion* but does not create edge on
a no-edge baseline. Reported honestly, as the directive requires.**

Module: `cengine/peao/simulation_lab.py`. Tests: `tests/test_peao_simulation_lab.py` (7 passing).
Artifacts: `reports/peao/m3_equity_surface.json`, `reports/peao/m3_controlled_experiment.json`.
Closes gaps **G4** (multi-equity sweep) and demonstrates **G5** (whole-share exclusion) on
genuine data.

---

## 1. What was built

A driver over the mature `cengine.alpha.portfolio_replay.replay_portfolio` (unmodified). It runs
the replay once per `(initial_equity, execution_profile, config)` cell over **identical** market
data, with two configs per cell:

- **baseline** — the engine's current reality (whole-share, 10%/position, 10 concurrent).
- **optimized** — the config the M2 `EquityConditionedPolicy` resolves at that equity, with
  fractional execution where the verified M1 mechanism makes it necessary.

`run_equity_sweep(...)` produces the equity-to-performance surface; `run_controlled_experiment`
produces the mandatory **A/B/C/D** matrix ($821/$10k × paper/live). Execution profiles differ in
`cost_frac` only — a documented **calibration**, not measured live execution; partial-fill /
rejection / latency are explicitly **not modeled** (named in each profile).

## 2. Genuine-data run

- **Data:** 500,215 genuine SIP 1-minute bars, universe SPY/QQQ/AAPL/MSFT/NVDA, window
  2025-01-01 → 2025-06-30. `historical_replay` — simulated, not live.
- **Entries:** a deterministic 60-bar breakout (30-bar cooldown), 5,676 signals. A documented
  **non-optimized baseline rule — no alpha is claimed.**

### Equity surface — baseline (whole-share)

| equity | trades | total return | cap. util. |
|---:|---:|---:|---:|
| \$100 – \$821 | **0** | 0.00% | 0% |
| \$1,000 | 46 | +1.66% | 1.3% |
| \$2,500 | 2,141 | −19.67% | 15.6% |
| \$10,000 | 5,218 | −40.50% | 45.0% |
| \$100,000 | 5,255 | −46.83% | 45.4% |

### Equity surface — optimized (M2 policy + fractional)

| equity | trades | total return | fractional |
|---:|---:|---:|:--:|
| \$100 | 848 | −20.35% | yes |
| \$821 | 2,902 | −39.09% | yes |
| \$10,000 | 4,385 | −40.27% | yes |
| \$100,000 | 5,255 | −27.62% | yes |

### A/B/C/D controlled experiment

| cell | equity | exec | baseline trades / ret | optimized trades / ret |
|:--:|---:|:--:|---:|---:|
| A | \$821 | paper | 0 / 0.00% | 2,902 / −39.09% |
| B | \$821 | live | 0 / 0.00% | 2,980 / **−65.08%** |
| C | \$10,000 | paper | 5,218 / −40.50% | 4,385 / −40.27% |
| D | \$10,000 | live | 4,341 / −58.95% | 4,455 / **−65.44%** |

## 3. Findings (honest)

1. **Capital-dependent exclusion is real and severe — the strongest genuine result.** The
   baseline whole-share engine takes **zero trades below ~\$1,000** on this \$200–\$500 universe:
   the small account cannot afford a single whole share at standard sizing and is *entirely
   frozen out*. This is the M1 mechanism, confirmed on 500k genuine bars, and a concrete
   structural disadvantage for the live ~\$821 account independent of any strategy quality.
2. **The M2 equity-conditioned policy removes the exclusion.** With fractional execution the
   \$821 account takes 2,902 trades where the baseline took 0 — opportunity capture and capital
   utilization are restored.
3. **It does not create edge — VALID NEGATIVE.** The baseline breakout rule is a losing strategy
   (−40%+ at full participation). Letting the small account participate simply lets it lose like
   the large one. PEAO's demonstrated value here is **mechanical fairness (access), not
   profitability.** Per the directive, this negative optimization result is reported as a valid
   scientific result; no profitability improvement is claimed.
4. **Execution-dependent degradation and the capitalization×execution interaction are real.**
   Live-cost cells (B −65%, D −65%) are materially worse than paper (A −39%, C −40%), and the
   small live account (B) degrades most relative to its paper twin — exactly the interaction
   §6 asks us to measure. (Caveat: this is the cost *calibration*; partial-fill/rejection would
   likely widen it further and are not yet modeled.)

## 4. Conclusion

- **ACCEPT** the simulation lab as infrastructure: it runs on genuine data, reproduces the
  verified exclusion mechanism, and supports arbitrary equity levels and the A/B/C/D controls.
- **The equity-conditioned policy is QUARANTINE, not ACCEPT, for profitability:** it fixes a real
  structural inequity (small-account exclusion) but shows no edge on a no-edge baseline. Its
  genuine optimization value must be re-tested in M4 against a baseline that *has* measured edge,
  out-of-sample, with the economic gates — and on this evidence PEAO must not be sold as a
  profit improver.
- **Next (M4):** optimize the policy coefficients out-of-sample against deterministic baselines
  under the existing economic hard gates, measuring the *marginal* effect of equity conditioning
  rather than the strategy's own (absent) edge.
