# V12 Level 1 Microstructure — Acceptance Report

**Scope:** `research_v12/microstructure/` + `results_v12/` L1 deliverables (strictly additive).
**Controls preserved:** V10/V11.1, the V11.1 checkpoint, V11.2 execution core, and the V12 statistical/
campaign engines are untouched. No brokerage/live trading; no fabricated data; no Level 2 claims.

## Headline — entitlement CONFIRMED, bounded real-tick pilot run, L1-M4 shows no edge

Credentials were provided in `.env` (`ALPACA_API_KEY`/`ALPACA_SECRET_KEY`). **SIP entitlement is
CONFIRMED** (real SPY quotes/trades returned). A **resource-bounded real-tick pilot** was ingested
(SPY first hour, 3 regime-spanning sessions: 2024-06-03 / 2024-12-09 / 2025-12-11 →
647k / 247k / 2.14M quotes + 123k / 81k / 286k trades), written to partitioned Parquet (gitignored;
never committed). The probe established throughput (~7k quotes/s) and storage (~45 B/event), from which
a **full universe×history backfill is ~1.5 TB / ~weeks — infeasible in-session**, so a staged plan is
used (`QUOTE_TRADE_COVERAGE.json`).

**L1-M4 predictive-utility test on the REAL ticks** (2,124 samples; 5s decisions, 30s trailing OFI, 30s
forward midpoint return): OFI→forward-return **in-sample R²=0.0004, OOS R²=−93.7** (does not generalize),
**sign-accuracy 47.6%** (worse than chance); microprice-deviation R²=0.003. **No stable short-horizon
directional edge** — consistent with the minute-bar directional-edge gate (≈51%) and the V11.2 no-edge
result. A single-symbol, first-hour, 3-session pilot is **not a certification**, but it is a genuine
real-data negative that does **not** justify the large backfill or full training. No ticks were
fabricated; no subscription purchased; no live trading; credentials never logged or committed.

## What was built and verified (no real ticks required)

| L1 milestone | Status | Evidence |
|---|---|---|
| L1-M0 infra/entitlement audit | ✅ | SIP entitlement CONFIRMED; `QUOTE_TRADE_COVERAGE.json` (probe + staged plan) |
| L1-M1 historical ingestion | ✅ built + bounded pilot run | `ingestion.py` + `l1_pilot.py` — real SPY first-hour × 3 sessions ingested to Parquet; resumable/backoff/dedup/checksum; never logs creds |
| L1-M4 predictive utility (REAL ticks) | ✅ run — **NO EDGE** | `l1_m4_utility.py` → `STATISTICAL_TARGET_CONDITIONING.json`: OFI OOS R²=−93.7, sign-acc 47.6% |
| L1-M2 event normalization + quote state | ✅ | `quote_state.py`, `EVENT_NORMALIZATION_SPEC.md`; validity/locked/crossed/stale + as-of joins |
| L1-M3 feature extraction | ✅ verified | QI, OFI (Cont–Kukanov–Stoikov), Lee–Ready classifier, microprice, liquidity, price-impact; **12 synthetic tests pass** (exact math + causality + no-future-leakage) |
| L1-M3 multiscale aggregation | ✅ | `aggregation.py` — {1s..5m} causal windows + validity masks; 144-feature registry |
| L1-M6 encoder | ✅ verified | `encoder.py` causal TCN + gated selection; causal-conv no-future-leakage test passes |
| L1-M4 target conditioning | ⛔ BLOCKED | needs real ticks (`STATISTICAL_TARGET_CONDITIONING.json`) |
| L1-M5 feature optimization (real) | ⛔ BLOCKED | needs real ticks (`MICROSTRUCTURE_FEATURE_IMPORTANCE/STABILITY.csv`) |
| L1-M7 campaign integration | ◻ schema | observation branch wired (`INTEGRATED_RL_OBSERVATION_SCHEMA.json`) |
| L1-M8/M9 training + ablation | ⛔ GATED | needs real ticks + the directional-edge gate (not met on bars) |

## Verified correctness (synthetic, `tests/test_microstructure.py`, 12/12)
Quote imbalance known value; crossed/locked/stale handling; microprice size-weighting; OFI exact
contributions; Lee–Ready confident/ambiguous/unclassified labels; no-future-quote → unclassified; as-of
join causal; aggregation causal + masked; price-impact regression recovers a planted OFI→future-return
signal and ≈0 on noise; causal conv proven leakage-free; encoder forward + gates; training-only
normalization. Everything is Level 1; no depth fabricated.

## Honest scientific position
Even if ticks were available, the V12 minute-bar directional-edge gate was **not met** (opening-range
breakout continuation ≈ 51%, gross intraday expectancy ≈ 0). Microstructure *might* add sub-minute edge,
but that hypothesis **cannot be tested without real SIP quote/trade data**. Therefore no economic or
profitability claim is made, and full training stays gated on: (1) provisioning Alpaca SIP credentials +
backfill, then (2) demonstrating incremental predictive/economic utility on a **future untouched holdout**.

## To unblock (exact commands)
```bash
export APCA_API_KEY_ID=...   APCA_API_SECRET_KEY=...        # SIP-entitled creds (not provided here)
python market_research/research_v12/microstructure/ingestion.py   # verifies entitlement + writes coverage
python - <<'PY'   # then backfill the representative universe (resumable)
import datetime as dt, sys; sys.path.insert(0,"market_research/research_v12")
from microstructure.ingestion import backfill, REP
for s in REP:
    backfill(s, dt.datetime(2024,1,2), dt.datetime(2024,2,1), kind="quotes")
    backfill(s, dt.datetime(2024,1,2), dt.datetime(2024,2,1), kind="trades")
PY
# regression tests (no ticks needed):
python -m unittest market_research.research_v12.tests.test_microstructure -v
```
