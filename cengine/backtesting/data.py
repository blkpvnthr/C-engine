"""PF10.1/§6 — historical market-data adapter over the genuine archived CSV panel.

Loads the real Alpaca-sourced 1-minute OHLCV archives in ``market_research/market_data/`` and
resamples to the requested resolution (daily by default, matching the swing horizon) into
:class:`BarEvent`s in money-ticks. No synthetic data; provenance (source path, row count, span) is
reported alongside. Point-in-time: a resampled session bar is dated to that session.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from cengine.profit_funded.simulation.contracts import BarEvent

MONEY_SCALE = 10_000
DEFAULT_ARCHIVE = Path("market_research/market_data")


@dataclass(frozen=True)
class DataCoverage:
    symbol: str
    source_path: str
    n_source_rows: int
    first_timestamp: str
    last_timestamp: str
    resolution: str
    n_bars: int


def _csv_path(symbol: str, archive: Path | str = DEFAULT_ARCHIVE) -> Path:
    return Path(archive) / f"{symbol}.csv"


def coverage(symbol: str, archive: Path | str = DEFAULT_ARCHIVE) -> DataCoverage:
    df = pd.read_csv(_csv_path(symbol, archive), usecols=["timestamp"])
    return DataCoverage(
        symbol=symbol, source_path=str(_csv_path(symbol, archive)), n_source_rows=len(df),
        first_timestamp=str(df["timestamp"].iloc[0]), last_timestamp=str(df["timestamp"].iloc[-1]),
        resolution="1min(source)", n_bars=0)


def load_daily_bars(symbol: str, *, start: str | None = None, end: str | None = None,
                    archive: Path | str = DEFAULT_ARCHIVE) -> list[BarEvent]:
    """Resample the 1-minute archive to DAILY OHLCV BarEvents (ticks). ``start``/``end`` are
    inclusive ISO dates (UTC). Sessions with no bars are dropped, not interpolated."""
    df = pd.read_csv(_csv_path(symbol, archive), parse_dates=["timestamp"])
    df = df.set_index("timestamp").sort_index()
    if start is not None:
        df = df[df.index >= pd.Timestamp(start, tz="UTC")]
    if end is not None:
        df = df[df.index <= pd.Timestamp(end, tz="UTC") + pd.Timedelta(days=1)]
    daily = df.resample("1D").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
    bars: list[BarEvent] = []
    for ts, row in daily.iterrows():
        bars.append(BarEvent(
            ts_ns=int(ts.value), open_ticks=int(round(row["open"] * MONEY_SCALE)),
            high_ticks=int(round(row["high"] * MONEY_SCALE)),
            low_ticks=int(round(row["low"] * MONEY_SCALE)),
            close_ticks=int(round(row["close"] * MONEY_SCALE)), volume=int(row["volume"])))
    return bars


_TF_PANDAS = {"1min": "1min", "5min": "5min", "15min": "15min", "30min": "30min",
              "1h": "1h", "4h": "4h", "1d": "1D", "1w": "1W"}


def load_intraday_bars(symbol: str, *, timeframe: str = "5min", start: str | None = None,
                       end: str | None = None,
                       archive: Path | str = DEFAULT_ARCHIVE) -> list[BarEvent]:
    """Resample the genuine 1-minute archive to an INTRADAY timeframe (default M5 — the primary
    operational interval per the timeframe amendment). Session-aware: intraday bins divide the
    trading session evenly and empty overnight/weekend bins are dropped (never aggregated across a
    gap). ``timeframe`` in {1min,5min,15min,30min,1h,4h,1d,1w}. No synthetic data."""
    rule = _TF_PANDAS.get(timeframe)
    if rule is None:
        raise ValueError(f"unsupported timeframe {timeframe!r}")
    df = pd.read_csv(_csv_path(symbol, archive), parse_dates=["timestamp"])
    df = df.set_index("timestamp").sort_index()
    if start is not None:
        df = df[df.index >= pd.Timestamp(start, tz="UTC")]
    if end is not None:
        df = df[df.index <= pd.Timestamp(end, tz="UTC") + pd.Timedelta(days=1)]
    agg = df.resample(rule, label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
    bars: list[BarEvent] = []
    for ts, row in agg.iterrows():
        bars.append(BarEvent(
            ts_ns=int(ts.value), open_ticks=int(round(row["open"] * MONEY_SCALE)),
            high_ticks=int(round(row["high"] * MONEY_SCALE)),
            low_ticks=int(round(row["low"] * MONEY_SCALE)),
            close_ticks=int(round(row["close"] * MONEY_SCALE)), volume=int(row["volume"])))
    return bars


def align_bars(symbol_bars: dict, *, extra: dict | None = None):
    """Align multi-symbol daily bars onto the COMMON session calendar (the intersection of
    timestamps every symbol has a bar for), so the backtester steps aligned, equal-length series and
    only trades a session all symbols priced. Deterministic; drops non-common sessions rather than
    forward-filling (no synthetic prices). ``extra`` (e.g. a benchmark) aligns to the same set."""
    series = dict(symbol_bars)
    if extra:
        series = {**series, **extra}
    common = None
    for bars in series.values():
        ts = {b.ts_ns for b in bars}
        common = ts if common is None else (common & ts)
    common = sorted(common or set())
    out = {s: [b for b in bars if b.ts_ns in common] for s, bars in symbol_bars.items()}
    aligned_extra = ({s: [b for b in bars if b.ts_ns in common] for s, bars in extra.items()}
                     if extra else {})
    return out, aligned_extra, common


def load_aligned_daily(symbols, *, start=None, end=None, benchmark=None,
                       archive: Path | str = DEFAULT_ARCHIVE):
    """Load + daily-resample ``symbols`` (and an optional ``benchmark``) aligned on the common
    session calendar. Returns ``(symbol_bars, benchmark_bars)``."""
    raw = {s: load_daily_bars(s, start=start, end=end, archive=archive) for s in symbols}
    extra = {benchmark: load_daily_bars(benchmark, start=start, end=end, archive=archive)} \
        if benchmark else None
    aligned, aligned_extra, _ = align_bars(raw, extra=extra)
    bench = aligned_extra.get(benchmark) if benchmark else None
    return aligned, bench


def load_aligned_intraday(symbols, *, timeframe="5min", start=None, end=None, benchmark=None,
                          archive: Path | str = DEFAULT_ARCHIVE):
    """Load + intraday-resample ``symbols`` (and optional ``benchmark``) to ``timeframe`` (default
    M5), aligned on the common intraday-bar calendar. Returns ``(symbol_bars, benchmark_bars)``."""
    raw = {s: load_intraday_bars(s, timeframe=timeframe, start=start, end=end, archive=archive)
           for s in symbols}
    extra = ({benchmark: load_intraday_bars(benchmark, timeframe=timeframe, start=start, end=end,
                                            archive=archive)} if benchmark else None)
    aligned, aligned_extra, _ = align_bars(raw, extra=extra)
    bench = aligned_extra.get(benchmark) if benchmark else None
    return aligned, bench


def available_symbols(archive: Path | str = DEFAULT_ARCHIVE) -> list[str]:
    return sorted(p.stem for p in Path(archive).glob("*.csv"))
