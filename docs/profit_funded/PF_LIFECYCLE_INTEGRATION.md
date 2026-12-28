# PF — Complete Profit-Funded Lifecycle Integration

**Status:** integrated & exercised on genuine data · **Not** economic certification.

Replaces the simplified tester-entry + protective-exit demonstration with the complete PF3–PF7
intelligence running inside the historical simulation path — the same policy, accounting, lifecycle
semantics and native-risk governance intended for eventual paper and live operation.

## What was built (reuse-only orchestration)

| Component | Role | Reuses |
|-----------|------|--------|
| `cengine/profit_funded/lifecycle_policy.py` `UnifiedLifecyclePolicy` | one per-(symbol,bar) decision across the full lifecycle | TesterSizer (PF3), CTE, Scaling (PF4), Harvesting (PF5), Reloading (PF6), ProfitProtection (PF7) — **reconstructs none of them** |
| `cengine/profit_funded/simulation/signals.py` `baseline_signals` | injectable BASELINE price-only MarketInputs provider | — (research-only heuristic, NOT validated alpha; PF8.1 Bayesian replaces it) |
| `cengine/profit_funded/simulation/lifecycle_episode.py` `run_lifecycle_episode` | drives the policy bar-by-bar through the authoritative ledger + fractional native risk gate | PositionLedger/Lifecycle, SimulatedRiskGate (§4), canonical reporting engine |

**Invariants honored:** every discretionary action is CTE-gated on expected NET outcome (never the
theoretical-average level); a mandatory risk exit is evaluated first and can never be CTE-vetoed;
long-only; exact fixed-point accounting; **no arbitrary end-of-day liquidation** (positions carry
across sessions, timing is the policy's); deterministic replay; recommendation-only (the policy
submits no orders — the episode runner applies fills through the authoritative ledger and native
risk gate).

## Deterministic transition coverage (§12)

`tests/profit_funded/test_lifecycle_policy.py` — 12 fixtures prove the policy exercises **every**
transition: retain-cash, tester entry, not-viable, mandatory-exit (un-vetoable), discretionary
protection, harvest-keeping-core, scale-on-confirmation, reload-on-pullback, reload-blocked-by-
deterioration, replace/rotation, quiet-bar hold, and a full end-to-end campaign driving the
authoritative ledger + lifecycle state machine (TESTER→SCALING→PROFIT_HARVESTING→CLOSED).

## Genuine-data behavior (SPY/QQQ/AAPL/MSFT/NVDA, 780 daily sessions 2022–24, native-gated, fractional)

| account | decisions | campaigns closed | applied stages | mean capital deployed | ending equity |
|---------|-----------|------------------|----------------|-----------------------|---------------|
| $821    | 3,900 | 0 | tester ×5 | 10.2% | $903.69 |
| $10k    | 3,900 | 28 | tester ×33, harvest ×12, protect ×28 | 4.8% | $10,214.46 |

A real $10k NVDA campaign sequence (fractional units, exact theoretical-average / exposure /
realized tracked throughout): `tester → protect → tester → protect → … → tester → harvest →
protect`. Fractional execution confirmed (e.g. 0.4477-share tester entries).

### Honest findings (no manipulation, §12)

- **Scale and reload do not fire naturally** on daily bars with the baseline price-only signals:
  the PF4 scaling gate needs momentum persistence + posterior improvement + a CTE net edge, and the
  baseline daily-momentum heuristic rarely clears all three. The machinery is proven by the
  deterministic fixtures; natural occurrence is **signal-dependent**. This is the strongest argument
  for §7 multi-timeframe intelligence and PF8.1-admitted calibrated forecasts — not for weakening
  the gates (which would manufacture activity).
- The $10k account cycles rapidly tester→protect on daily bars because the baseline ATR-trailing +
  tail-fraction protection triggers quickly at daily resolution. This is a signal/timeframe tuning
  matter (→ §8 minute-level kernel), not an accounting defect — realized P&L accumulates exactly.
- No performance claim. These are uncertified integration runs on an explicitly baseline signal
  provider. PF12 / the §10 B0–B9 controlled experiments do the cost-realistic, out-of-sample
  comparison.

## §3 — why scale/reload do not fire (genuine data, 3,626 holding bars)

Availability taxonomy recorded every holding bar (`ActionAvailability`), classified from the
existing policies' own gating + CTE feasibility — no gate weakened:

| scale availability | bars | reload availability | bars |
|--------------------|------|---------------------|------|
| statistically_unsupported | 2,263 (62%) | no_opportunity_detected | 2,745 (76%) |
| rejected_by_cte           | 1,363 (38%) | rejected_by_cte          |   881 (24%) |
| available | 0 | available | 0 |
| rejected_by_peao / native / execution | 0 | (same) | 0 |

**Conclusion:** scale never clears because the baseline daily momentum/confirmation evidence fails
the PF4 gate 62% of the time, and in the other 38% the CTE finds no expected net edge over HOLD
after costs. Reload never clears because 76% of holding bars show no reload-ready retracement and
the rest lack CTE edge. **Zero** rejections come from PEAO, native risk or execution. The gates are
functioning correctly; the limiting factor is signal quality — the precise, evidence-based argument
for §4 (validated multi-timeframe / PF8.1 forecasts), not for weakening the gates.

## Explicit remaining limitations / next work

- **§5 PEAO conditioning** of `LifecyclePolicyConfig` on portfolio equity is not yet wired (the
  config is the seam; defaults are equity-agnostic).
- **§6 native fractional-quantity contract audit**: the gate currently uses the notional-equivalent
  1-share representation (sound for buying-power/exposure/collar/staleness at equal notional, and
  documented as a simulation device); a true fixed-point fractional native intent is not yet added.
- **§7** better/validated signals; **§8** full minute-level kernel (partial fills, latency,
  settlement, pending-order reservations, dependent replacement orders).
- **§10** B0–B9 controlled comparative experiments; **§11** individual campaign candlestick tear
  sheets with tester/scale/harvest/reload/liquidation markers + brokerage/theoretical/break-even
  overlays, and dollar/date-axis tear-sheet upgrades + ReportLab PDF.
- **§13** PositionLedger production shadow seam completion + operating-mode parity harness.

Artifacts (`results/backtests/lifecycle_*`) are gitignored and regenerable (deterministic). The
immutable gated whole-share baselines (`gated_E02_821`, `gated_E06_10k`) are preserved unchanged.
