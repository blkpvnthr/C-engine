# V12 Integrated Edge Discovery — Scientific Acceptance Report (M23–M41)

Bounded, falsification-first investigation on the existing minute-bar lakehouse + the SPY first-hour tick
pilot (no new backfill). Zero theoretical cost, strictly long-only, causal, INT64/FP64 accounting, 24 GiB
budget. All prior research, checkpoints and controls preserved. **No profitability claimed; no live
trading; full RL training gated.**

## New experiments executed this phase

| Milestone | Experiment | Result (evaluation, exploratory) |
|---|---|---|
| M23 IBS | internal bar strength conditioning | causal IBS>0.7 **+2.11 bps** (a +11.46 bps figure was **look-ahead leakage**, caught & fixed); net-negative |
| M24C VWAP | above/below session VWAP (bar-approx) | below-VWAP breakouts +5.44 bps gross; net-negative |
| M24D volume profile | POC/VA (bar-approx, labeled) | approximation only; exact needs ticks |
| M24E power hour | 15:00–16:00 entries | **−4.36 bps** (worst periods are afternoon/power-hour) |
| M25 return decomposition | marginal P&L by holding interval | MFE median ~85 bars (mid-session), not front-loaded |
| M26 temporal edge | holding windows 5…180 min + remaining | best-mean ~120 min (+3–4 bps gross); **no window net-positive** |
| M27 session timing | expectancy by session period | morning best (+1.4 bps), afternoon −8.2; midday NOT worst |
| M28 breadth | sampled-universe participation | high-breadth +0.67 vs low −1.05 bps; net-negative |
| M30 capital efficiency | return per capital-hour | short holds far more capital-efficient (5-min = +11.8 bps/capital-hr) — a real efficiency gain, still net-negative |

## The one new positive mechanism — and its limit

**Temporal compression / capital efficiency (M30) is genuinely favorable:** because favorable excursion
is not permanently increasing, short holds deliver far higher return-per-capital-hour and much smaller
adverse excursion. This is the first mechanism that *improves the efficiency ratio*. **But it does not
change the sign of net expectancy** — every setup, window and conditioner remains below the realistic
12 bps round-trip cost after the fix of the IBS leakage.

## Integrated conclusion (across V11.2 → V12, all angles)

Every independent approach converges on the same finding: a **small (~1–5 bps) gross intraday signal that
does not survive realistic transaction costs**, and **no conditioner, feature group, holding window, or
learned selector robustly changes that**:

- unconditional direction — no edge; microstructure OFI — no directional utility (OOS R² −93.7, diagnosed);
- conditional statistical targets — +gross OOS, net-negative; theoretical-average campaigns — tail-risk
  tool, not alpha; trend following — falsified intraday (opposite sign, not FDR-significant, zero RL delta);
- RL selector — weak, non-robust (+1.8/+0.96 bps zero-cost, within cross-seed noise);
- IBS/VWAP/session/breadth/temporal — none net-positive OOS.

The **binding constraint is execution cost, not signal discovery.** Adding components or capacity has
not produced a cost-surviving edge and is not expected to.

## Acceptance determination

- Software & accounting: **PASS** (V11.2 ledger certified; campaign/microstructure/trend tests green).
- Zero-cost theoretical research: **PASS** (small gross signal exists; bounded RL authorized).
- Realistic-cost economic: **FAIL** (nothing survives 12 bps OOS).
- Independent OOS certification: **FAIL** (evaluation window repeatedly inspected → exploratory).

**Full integrated RL training (M36–R) remains GATED.** Per the directive's own priority ordering
(statistical benchmarks + temporal edge + feature admission *before* expanding RL), the evidence does not
justify scaling into the full distributional DDQN/SAC/ATLAS architecture. Honest negative reported, not
bypassed.

## The genuinely justified next step

Execution-cost reduction + capital-efficiency are the only levers with evidence behind them. A single
bounded experiment: can microstructure-timed *patient entry* (reuse the SPY tick pilot, model missed/
partial fills + adverse selection honestly) combined with the **short-hold capital-efficient exit**
(M30) shrink the ~12 bps gap? If not, the honest conclusion is no deployable intraday edge on this
universe/horizon — redirect rather than scale.
