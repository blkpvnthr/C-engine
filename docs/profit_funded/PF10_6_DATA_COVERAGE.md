# §6 — Historical Data Coverage & Provenance

Audit of genuine historical market data available for PF10/PF12 evaluation, and the first genuine
(non-synthetic) integration backtest run on it.

## Discovered archive

`market_research/market_data/*.csv` — **54 symbols** of genuine OHLCV bars (Alpaca-sourced; the V13
research panel). Example provenance (`SPY.csv`): **1,052,229 one-minute rows**, span
**2021-12-13T09:00:00Z → 2026-12-11** (~5 years), columns `timestamp,open,high,low,close,volume`.

Universe includes large-caps (AAPL MSFT NVDA AMZN GOOGL META AVGO TSLA JPM GS LLY UNH CAT CVX XOM GE),
broad/benchmark ETFs (SPY QQQ IWM DIA VTI RSP), sector ETFs (XLB XLC XLE XLF XLI XLK XLP XLRE XLU XLV
XLY SOXX), leveraged/inverse (TQQQ SQQQ UPRO SPXU SOXL SOXS TECL TECS TNA TZA RWM), and
bond/commodity/currency (TLT IEF LQD HYG GLD SLV USO UUP).

Adapter: `cengine/backtesting/data.py` — `load_daily_bars` resamples the 1-minute archive to **daily**
OHLCV `BarEvent`s in money-ticks (open=first, high=max, low=min, close=last, volume=sum; empty sessions
dropped, never interpolated). `load_aligned_daily` aligns a multi-symbol set + benchmark onto the
**common session calendar** (intersection) so the backtester steps aligned, equal-length series and
only trades sessions all symbols priced — no synthetic fills, no look-ahead.

## Other stores (for later higher-fidelity tiers)

- `state/market_data/2026/11/*.h5` (HDF5, ~485 MB/day) — intraday quote/trade capture (Tier-3 fidelity).
- `data/lakehouse/bronze/market_quotes/feed=sip/trade_date=*/...parquet` — SIP quote bronze (2 recent days).
- `data/lakehouse/gold/atpi_temporal/...parquet` — engineered 5-min temporal datasets (ML features).

## Provenance caveats (honest)

- The CSV panel's corporate-action adjustment status is per the V13 acquisition (SIP, adjustment=all
  2016+), but is **not independently re-verified in these files**; a split/dividend-adjustment audit is
  required before any economic certification (PF12). Daily resampling of already-adjusted bars is
  internally consistent for integration testing.
- Timestamps are UTC; daily sessions are UTC-calendar days (not exchange-session-boundary precise). PF12
  should use exchange-calendar session boundaries.

## First genuine integration backtest (NOT certification)

`cengine/backtesting/demo.run_integration_demo` on **genuine** aligned daily bars, universe
{SPY, QQQ, AAPL, MSFT, NVDA}, benchmark SPY, window **2022-01-01 → 2024-12-31** (780 aligned sessions):

| Account | Start | Total return | CAGR | Max drawdown | Sharpe | Sortino | Obs |
|---|---:|---:|---:|---:|---:|---:|---:|
| E02 | $821 | 2.17% | 0.69% | 6.54% | 0.25 | 0.34 | 779 |
| E06 | $10,000 | 1.43% | 0.46% | 4.28% | 0.25 | 0.34 | 779 |

Artifacts (gitignored, regenerable): `results/backtests/genuine_E02_821/` and `.../genuine_E06_10k/` —
each a full 9-artifact dir (manifest/configuration/metrics JSON, equity/returns/benchmark parquet, two
SVG charts, a 44 KB self-contained HTML tear sheet; `data`=`genuine:alpaca-1min->daily`).

**These are engineering-integration results on real data, NOT an economic/performance claim.** The
modest Sharpe (~0.25) reflects the deliberately simple demo policy (tester-entry on up-days + CTE-gated
protective liquidation), not a tuned or validated strategy. The equity-aware sizing produces the
expected $821-vs-$10k divergence (the equity-ladder sensitivity PF10.8/PF12 will study). No alpha is
claimed; PF12 performs the controlled, cost-realistic, walk-forward, multiple-testing-corrected verdict.
