# Kernel Comparison Audit (§2) — the initial table is NOT evidence of strategy quality

**Verdict:** the first kernel comparison is dominated by **exposure / capital-deployment differences
and unclosed positions**, not position-management skill. No strategy-quality conclusion may be drawn
from it. This is the falsification the directive demanded before interpreting results.

## Evidence (genuine daily, SPY/QQQ/AAPL/MSFT/NVDA, $10k, native-gated)

| strategy | final $ | realized | unreal | open pos | closed | buys | sells | mean deployed |
|----------|--------:|---------:|-------:|---------:|-------:|-----:|------:|--------------:|
| B0–B3 | 10,979 | 0 | 979 | 5 | 0 | 5 | 0 | 10.0% |
| B4 | 10,653 | 0 | 653 | 5 | 0 | 5 | 0 | 6.7% |
| B5–B7 | 10,231 | 7.6 | 223 | 5 | 0 | 5 | 3 | 4.8% |
| STV-003 | 10,524 | 6.6 | 517 | 5 | 0 | 5 | 4 | 7.7% |
| PBM-004 | 10,474 | 31.6 | 443 | 5 | 0 | 5 | 5 | 6.9% |
| PBM-stop | 13,561 | 0 | **3,561** | **1** | 0 | 1 | 0 | **91.9%** |
| SPY buy&hold | 12,287 | — | — | — | — | — | — | ~100% |

## Findings (each suspicious result explained)

1. **PBM-stop's "advantage" is an exposure artifact, not skill.** 1 buy, **0 sells, 0 closed
   campaigns, $0 realized**, the entire $3,561 gain is **unrealized** on a **single open position**
   at **91.9% mean capital deployed**. Risk-based sizing with a tight 0.5·ATR stop produces a huge
   position that consumes nearly all buying power; the native gate then blocks further entries, so
   it rides one near-fully-invested position. Its ending equity includes a large unclosed position —
   not a completed round trip. Not comparable to the ~5–10%-deployed strategies.
2. **B0–B3 identical** because their distinguishing exits never triggered: B2's fixed stop/TP and
   B3's ATR stop never fired in the rising market, so all four behaved as buy-and-hold (5 buys, 0
   sells, 5 open). The distinguishing behaviors were **not exercised** by this data.
3. **B5–B7 identical** because harvest/reload/protect produced the same 5 buys / 3 sells here.
4. **Profit-funded (B5–B7, PBM-004) "underperforms" B0–B3 only because it deploys less capital.**
   It harvests (3–5 sells, 4.8–6.9% mean deployed vs 10%), trimming exposure in an uptrend → less
   upside captured. This is an **exposure difference, not a management deficiency** — exactly the
   directive's "do not equate identical market data with identical risk exposure."
5. **Few executions / low deployment:** SuperTrend flips and Pin-Bar-Magic setups are sparse; once
   one position per symbol is open the flat-only entry gate stops adding; baseline tester sizing is
   small. Mean deployment 5–10%.
6. **Everything beats nothing and loses to SPY for the same reason:** SPY buy&hold is ~100% invested
   and ended +22.9%; the low-deployment strategies simply held less market exposure. Comparing
   ending equity across strategies with different open exposure and 0 closed campaigns is
   apples-to-oranges.

## Consequences for the research program

- **Exposure-matched, round-trip-complete evaluation is mandatory** before any management comparison.
  Matched-entry experiments (§15/§24) must equalize starting exposure; autonomous-portfolio
  experiments must report deployment so differences are attributable.
- **Daily bars are the wrong resolution** for the Pin-Bar-Magic setup — which drives the separate M5
  primary-timeframe amendment (genuine 5-minute signals + intrabar execution). This audit motivates
  it directly.
- The comparison harness now reports realized vs unrealized, open vs closed, and capital deployed,
  so future tables cannot be misread as skill when they reflect exposure.

No economic claim is made or retracted — the point is that the initial table never supported one.
