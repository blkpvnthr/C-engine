# V12 Level 1 Microstructure — Acceptance Report

**Scope:** `research_v12/microstructure/` + `results_v12/` L1 deliverables (strictly additive).
**Controls preserved:** V10/V11.1, the V11.1 checkpoint, V11.2 execution core, and the V12 statistical/
campaign engines are untouched. No brokerage/live trading; no fabricated data; no Level 2 claims.

## Headline — the mandated L1-M0 gate exposes a hard data blocker

The extension's own first step requires verifying SIP entitlement and existing quote/trade coverage
before any backfill, and instructs: *"If historical SIP quote and trade coverage is insufficient, report
the exact blocker … rather than fabricating observations."*

**Blocker (L1-M0):** there is **no Level 1 tick data** available —
- `market_data/quotes/` and `market_data/trades/` are empty; the only local SIP data is **minute bars**.
- **No Alpaca credentials** are present (`APCA_*` / `ALPACA_*` absent), so SIP entitlement cannot be
  verified and no backfill can run. (Disk is ample: 2.8 TB free.)

Per the spec I do **not** fabricate ticks, do **not** purchase a subscription, and do **not** enable live
trading. Tick-data-dependent milestones (L1-M4 predictive utility, L1-M5 feature optimization on real
data, L1-M8/M9 training/ablation) are **BLOCKED** and reported; a clearly-labelled **bar-only control**
remains the operative evaluation.

## What was built and verified (no real ticks required)

| L1 milestone | Status | Evidence |
|---|---|---|
| L1-M0 infra/entitlement audit | ✅ | `QUOTE_TRADE_COVERAGE.json` (BLOCKED), `INGESTION_REGISTRY.json` |
| L1-M1 historical ingestion client | ✅ built, ⛔ not-run | `ingestion.py` — resumable/paginated/backoff/checkpoint/dedup/checksum; runs when creds provided; never logs creds |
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
