# Fundamental-Screen Universe Rotator — Design

**Goal:** Replace the static sector-ETF `universe.txt` with a rotating universe = **5 leveraged-ETF anchors + top-25 fundamentally-qualified stocks**, re-ranked every 5 minutes by intraday PnL% + volume, driven entirely from inside `trade.py`/`trade2.py`.

## Decisions (approved)
- **Anchors (always kept):** `SOXS, SQQQ, SOXX, SOXL, TQQQ`. The 8 sector SPDRs are dropped.
- **Fundamentals source:** `yfinance` (free; added as a dependency). 52W-high + intraday from yfinance too.
- **Feeds both accounts** (live included). Leveraged ETFs stay watch-only via the existing exposure gate.
- **Single-writer:** only the designated account (default `account01`) runs the rotation and writes `universe.txt`; the other account reads it via the existing `universe_sync`.
- **Cadence:** rotation loop every **5 minutes**, in-engine (asyncio periodic task like `ProtectiveExitCoordinator`). yfinance runs in a thread executor; failures are isolated (keep last good universe).

## The screen (the four filters)
Fundamental (slow, cached): `market_cap ≥ $750M`, `0 < trailing P/E ≤ 20`, `EPS growth TTM YoY ≥ 25%`.
Intraday (every cycle): price within `0–10%` of 52W high, i.e. `0 ≤ (high52w − price)/price ≤ 0.10`.

## Two tiers (why)
Fundamentals move quarterly and polling the full S&P∪NASDAQ pool via yfinance every 5 min would be rate-limited. So:
1. **Qualification (cached, TTL ~6h, + on start):** screen the candidate pool → `qualified_pool` (tens–low-hundreds).
2. **Rotation (every 5 min):** fetch fresh intraday (price, % change, volume, 52W-high) for the *qualified pool only* (small → fast), apply the 52W-high filter, rank survivors by the PnL%+volume composite, take top 25, write `universe.txt = anchors + top-25` (atomic).

## Ranking
Composite across the surviving pool: min-max normalize intraday `pct_change` and `volume` to [0,1], `score = w_pnl·norm(pct_change) + w_vol·norm(volume)` (default weights 0.5/0.5), descending; take top N. Deterministic tiebreak by symbol.

## Modules (`cengine/universe_rotation/`)
- `screener.py` — dataclasses (`ScreenCriteria`, `RankWeights`, `Fundamentals`, `Intraday`), `FundamentalsProvider` Protocol, and the **pure** functions:
  - `qualify(fundamentals, criteria) -> list[str]` — missing/None fields fail closed (excluded).
  - `rank_and_select(qualified, intraday, criteria, weights, n) -> list[str]` — 52W filter + composite rank + top-N.
  - `build_universe(anchors, selected, max_total=30) -> list[str]` — anchors first, deduped, capped.
- `yfinance_provider.py` — `YFinanceProvider` implementing the protocol (thin, isolated; bulk where possible).
- `coordinator.py` — `UniverseRotationCoordinator` (TTL-cached qualification, `rotate_once()`, periodic `run(stop)`; single-writer gate; writes only on change via the existing `universe.write_canonical_universe`).

## Engine wiring
Composition root in `trade.py` builds the coordinator when `CENGINE_UNIVERSE_ROTATION=1` **and** the account is the writer (`CENGINE_UNIVERSE_ROTATION_WRITER`, default `account01`); starts its loop as an engine task. Default-off → byte-identical behavior when disabled. Both `trade.py` (account01) and `trade2.py` (→ `trade.main`) get it; only the writer rotates.

## Testing
Pure logic (qualify / rank_and_select / build_universe) TDD'd with a deterministic stub provider: missing-data fail-closed, fewer-than-N, 52W boundary (exactly 0% and exactly 10%), ranking order + tiebreak, anchors always present + deduped + capped, empty pool. Coordinator tested with a stub provider + fake clock + in-memory write_fn: TTL re-qualification, single-writer gate (non-writer never writes), write-only-on-change, failure isolation (provider raises → keeps last universe, no crash). yfinance adapter: light/integration only (not in the unit suite).

## Caveats (recorded)
- yfinance EPS-growth is a proxy for TradingView's "EPS diluted growth TTM YoY"; data occasionally patchy/rate-limited. Price/52W-high filter is exact.
- Live single-name risk under unproven strategies; existing risk controls (long-only, sizing, exposure limits) still apply.
