# Bounded Patient-Entry Experiment — Design (V12)

## Question
The ~12 bps round-trip cost assumes **crossing the spread** (marketable orders). The only setups with
positive gross OOS (~2–5 bps) die under that cost. **Patient (passive) limit entry** can flip the entry
leg from *paying* ~half the spread to *capturing* it — a swing of ≈ 2×half_spread (~4 bps at 2 bps
half-spread) — but introduces **missed fills** (price runs away) and **adverse selection** (fills cluster
right before adverse moves). Does passive entry's spread capture, combined with the capital-efficient
short hold (M30), outweigh misses + adverse selection enough to close the gap? This is an empirical L1
question; it is NOT assumed.

## Hypotheses (falsifiable)
- H1: a resting limit buy at the bid fills on a meaningful fraction of breakout signals within a bounded
  window.
- H2: filled passive entries suffer adverse selection (forward return after fill < forward return of all
  signals), partially offsetting the spread capture.
- H3 (the gate): net expectancy of (passive entry + short hold) > net expectancy of (market entry + short
  hold), and ideally > 0, on a chronological OOS sample. **If H3 fails, there is no deployable intraday
  edge on this universe/horizon — redirect, do not scale.**

## Honest L1 fill model (queue-agnostic, no depth inference)
A limit BUY resting at price `L`, submitted at decision time `t`, valid for `expiry` (default 60 s):
- **Fills only on trade-through evidence**: a trade prints at price `≤ L` within `(t, t+expiry]`
  (a seller crossed to our level — our order executes regardless of queue position). Fill price = `L`.
- A mere quote/ask *touch* does **not** fill (we are on the bid; we need a seller). This is conservative.
- **Miss**: no trade-through within `expiry` (or the signal invalidates) → no entry → that signal
  contributes a **0 return** (cash), capturing the opportunity cost of missing the move.
- **No queue priority, no partial-fill credit beyond trade-through, no depth inference** (per M33).
- **Adverse selection** is measured, not assumed: forward return from the fill timestamp for filled
  orders vs forward return for the full signal set.

Comparison arms (matched signals, same exit):
- **Market**: enter at the prevailing **ask** (as-of quote at `t`) — pays the spread.
- **Patient**: enter at the prevailing **bid** via the trade-through model — captures the spread if filled.
- Exit: capital-efficient short hold (M30) — mid price at `t+hold` (default 30 min) or target.

## Metrics
fill rate; mean entry cost vs mid (bps) per arm; adverse-selection (filled-forward − all-forward, bps);
net expectancy per signal per arm (misses = 0 for patient); break-even; paired market-vs-patient delta;
session-block bootstrap CI; BH-FDR across symbols/windows.

## Data plan — bounded, surgical (NO full backfill)
- **Mechanism validation (runnable now):** the existing SPY first-hour tick pilot (3 sessions) supports
  only the **OR-breakout** signal (09:35–10:30) — ~3 signals. This validates the fill model end-to-end
  and produces first real fill-rate / spread-capture / adverse-selection numbers, but is **not** a test
  (n≈3).
- **Decisive version (next authorized step):** **surgical ±1-minute tick windows around each breakout
  decision** for a bounded chronological sample — e.g. SPY, QQQ, IWM over ~40–60 sessions, OR- and
  IB-breakouts. Each window is ~1–2 min of quotes+trades (~tens of k events), downloaded in seconds; the
  whole pull is minutes, not the ~1.5 TB / weeks of a full backfill. This yields ~hundreds of signals for
  a statistically meaningful H1–H3 test while respecting "bounded event-specific SIP retrieval."

## Acceptance / gates
Reuses the four independent gates. Patient entry affects only the **realistic-cost economic gate** (G3)
and only matters if it makes a setup net-positive OOS. Even a positive result requires an independent
**forward untouched holdout** (G4) before any deployment claim. Zero theoretical cost still applies to
the *training* environment; patient-entry economics live in the realistic-cost evaluation.

## Mechanism-probe findings (SPY first-hour pilot, n=2 OR-breakouts) + the key reframing

`PATIENT_ENTRY_RESULTS.json`. The fill model runs end-to-end: both passive limit orders filled
(trade-through within 60 s), capturing the spread with small adverse selection (−0.21 bps). The decisive
measurement is the **real SPY round-trip spread ≈ 0.36 bps**, versus the **12 bps config assumption
(~33× smaller)**. The 12 bps was a blanket, instrument- and size-blind figure dominated by
slippage/impact that are negligible for a liquid ETF at small size.

Re-netting the existing setups' **gross OOS** at the measured spread:

| setup | gross eval | net @0.36 bps | net @1 bps | net @2 bps | net @12 bps |
|---|---|---|---|---|---|
| IB_breakout_1x | +1.93 | **+1.57** | +0.93 | −0.07 | −10.07 |
| prior_high_breakout | +1.12 | **+0.76** | +0.12 | −0.88 | −10.88 |
| IB_breakout_0.5x | +0.32 | −0.04 | −0.68 | −1.68 | −11.68 |
| OR_breakout_* | ≤+0.23 | <0 | <0 | <0 | <0 |

**So the earlier "nothing survives cost" conclusion was partly an artifact of the 12 bps assumption. At
realistic liquid-instrument spreads, the best conditional setups (IB / prior-high breakout) are
marginally net-positive OOS.** This REOPENS the economic question — the first such signal in the program.

**Strict caveats (do not over-read):** spread measured on SPY only (SPY tightness is robust, but other
instruments are wider); **slippage and market impact at realistic execution SIZE are NOT yet measured**
(the 12 bps impact term is a size/liquidity effect — this best-case assumes small size in liquid names);
the net margin (+1.6 bps) is thin; the setups pool 50 instruments with heterogeneous spreads; and the
evaluation window is **exploratory, not a clean holdout**. This is promising, **not** a certification.

## Decisive next step (bounded, authorized shape)
Surgical ±1-min tick retrieval around each OR/IB/prior-high breakout for a bounded chronological sample
of the liquid core (SPY, QQQ, IWM, sector ETFs) → measure **per-instrument** real spread AND
slippage-at-realistic-size, re-net each setup per instrument, apply BH-FDR, and — before any deployment
claim — validate on a genuine **forward untouched holdout**. If the net-positive survives real
per-instrument costs and the forward holdout, theoretical→economic gates (G3) would advance.

## DECISIVE EXPERIMENT RESULTS (`surgical_spread.py` → `SURGICAL_SPREAD_RESULTS.json`)

Surgical ±60 s tick retrieval around each IB_breakout_1x decision, liquid core SPY/QQQ/IWM/SOXX, 30
sampled sessions across validation+evaluation, 63 events, 126 API calls (bounded — no backfill). Raw
SIP quotes are unadjusted vs split-adjusted bars → 13 scale-mismatch events handled with spread-only cost
(slippage term excluded there; slippage-at-realistic-SIZE still unmeasured).

**Measured real round-trip spreads:** SPY **0.27**, QQQ **0.36**, IWM **0.47**, SOXX **2.19** bps — the
12 bps config assumption is firmly refuted for the liquid core. Passive fill rate ~98%.

**Net at measured cost (per instrument, market / patient):** SPY +0.68/+1.29, QQQ +4.19/+4.36,
IWM +5.75/+6.76, SOXX −2.63/+0.66 bps. **Pooled: gross +3.16, market-net +2.23 (p=0.78), patient-net
+3.41 (p=0.67).**

**Chronological holdout (last third of sampled sessions, n=18): gross −33.6, market-net −34.8,
patient-net −33.0 bps.**

### Conclusion — the reframing was right; the edge still is not real
1. The cost reframing is **confirmed**: liquid-core spreads are ~0.3–0.5 bps, not 12 bps; patient entry
   captures the spread with ~98% fill. The earlier "nothing survives cost" verdict was partly a
   12 bps-assumption artifact.
2. **But even at the correct tiny costs there is no deployable edge:** the pooled net is **not
   statistically significant** (p=0.78), and the gross edge is **not time-stable** — it reverses to
   ≈ −34 bps in the chronological holdout. The binding limitation is a **weak, non-stationary signal**,
   not merely cost.
3. **Recommendation:** do not train or scale on this setup/universe/horizon. The honest next direction is
   a different horizon, universe, or objective — and any future claim still requires a genuine untouched
   forward holdout (the last-third split here is within-sample historical, n=18, noisy).

## Caveats
Level 1 cannot establish queue position or hidden/iceberg liquidity; the trade-through rule is a
conservative lower bound on fills (it may understate fills that would occur at-touch with good queue
position, and cannot model being front-run). Results are a feasibility probe, not certification. No live
trading; no order submission; credentials never logged.
