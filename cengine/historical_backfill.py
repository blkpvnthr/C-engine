"""Delayed-historical BOATS backfill + warm-up (Stage 6d; addendum §C / convergence §5).

Overnight RESEARCH/warm-up using documented DELAYED historical interfaces works WITHOUT a
real-time BOATS entitlement (addendum §C): historical BOATS uses ``feed=boats`` (never
``feed=overnight``, §C). This module is the deterministic core — session-aware window
pagination, duplicate suppression, gap detection, historical/live reconciliation, and
per-account warm-up readiness — over an INJECTED fetch function, so it is fully testable
without a network. The injected fetcher performs the actual REST call (e.g. alpaca-py
``StockBarsRequest(feed=DataFeed.BOATS)``) and honors the provider's documented delay.

Hard rules: never substitute daytime IEX bars for missing overnight BOATS history; an
interval with no observation stays a GAP (no fabrication); a symbol stays warm-up
INCOMPLETE (execution-ineligible) until it has enough valid observations.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Optional

from cengine.feed_registry import historical_feed_param


class BackfillFeedError(ValueError):
    """Raised when a feed offers no historical interface (e.g. the derived overnight feed)."""


@dataclass(frozen=True, slots=True)
class HistBar:
    symbol: str
    interval_start_ns: int
    open_ticks: int
    high_ticks: int
    low_ticks: int
    close_ticks: int
    volume: int


@dataclass(frozen=True, slots=True)
class BackfillWindow:
    start_ns: int
    end_ns: int  # exclusive


@dataclass(frozen=True, slots=True)
class BackfillResult:
    symbol: str
    feed_param: str
    bars: tuple[HistBar, ...]        # deduped, ascending by interval_start_ns
    gaps: tuple[tuple[int, int], ...]  # (start_ns, end_ns) intervals with no observation
    windows_fetched: int
    coverage_ratio: float           # observed intervals / expected intervals in [start, end)


def resolve_historical_feed(feed: str) -> str:
    """Return the REST ``feed=`` value for historical requests on ``feed`` (fail-closed).

    BOATS history uses ``feed=boats`` (delayed on the free plan); the DERIVED overnight
    feed has NO historical interface (addendum §C) and raises here rather than silently
    falling back.
    """
    param = historical_feed_param(feed)
    if not param:
        raise BackfillFeedError(
            f"feed {feed!r} offers no historical interface (do not use it for BOATS "
            f"history; use feed=boats, addendum §C)"
        )
    return param


def plan_windows(start_ns: int, end_ns: int, window_ns: int) -> list[BackfillWindow]:
    """Paginate [start_ns, end_ns) into ascending windows of at most ``window_ns``."""
    if window_ns <= 0:
        raise ValueError("window_ns must be positive")
    if end_ns <= start_ns:
        return []
    out = []
    cursor = start_ns
    while cursor < end_ns:
        nxt = min(cursor + window_ns, end_ns)
        out.append(BackfillWindow(cursor, nxt))
        cursor = nxt
    return out


def dedup_bars(bars: Iterable[HistBar]) -> list[HistBar]:
    """Deterministic de-duplication by interval_start_ns (last write wins), ascending."""
    by_interval: dict[int, HistBar] = {}
    for bar in bars:
        by_interval[bar.interval_start_ns] = bar
    return [by_interval[k] for k in sorted(by_interval)]


def detect_gaps(
    bars: Iterable[HistBar], *, start_ns: int, end_ns: int, interval_ns: int
) -> list[tuple[int, int]]:
    """Return contiguous (start, end) ranges of expected intervals with no bar."""
    if interval_ns <= 0:
        raise ValueError("interval_ns must be positive")
    present = {b.interval_start_ns for b in bars}
    gaps: list[tuple[int, int]] = []
    run_start: Optional[int] = None
    i = (start_ns // interval_ns) * interval_ns
    while i < end_ns:
        if i in present:
            if run_start is not None:
                gaps.append((run_start, i))
                run_start = None
        else:
            if run_start is None:
                run_start = i
        i += interval_ns
    if run_start is not None:
        gaps.append((run_start, i))
    return gaps


class HistoricalBackfill:
    """Paginated, deterministic historical ingestion over an injected fetcher."""

    def __init__(self, *, feed: str, interval_ns: int, window_ns: int) -> None:
        self._feed_param = resolve_historical_feed(feed)  # fail-closed on overnight
        self._interval_ns = interval_ns
        self._window_ns = window_ns

    @property
    def feed_param(self) -> str:
        return self._feed_param

    def ingest(
        self,
        symbol: str,
        start_ns: int,
        end_ns: int,
        fetch_fn: Callable[[str, str, BackfillWindow], Iterable[HistBar]],
        *,
        on_rate_limit: Callable[[int], None] = lambda window_index: None,
    ) -> BackfillResult:
        """Fetch [start_ns, end_ns) window-by-window, dedup, and detect gaps.

        ``fetch_fn(symbol, feed_param, window)`` returns the bars for one window (the real
        REST call); ``on_rate_limit`` is invoked per window so a caller can pace requests.
        Deterministic: identical fetched bars yield an identical result.
        """
        windows = plan_windows(start_ns, end_ns, self._window_ns)
        collected: list[HistBar] = []
        for index, window in enumerate(windows):
            on_rate_limit(index)
            for bar in fetch_fn(symbol, self._feed_param, window):
                if bar.symbol != symbol:
                    continue
                if window.start_ns <= bar.interval_start_ns < window.end_ns:
                    collected.append(bar)
        bars = tuple(dedup_bars(collected))
        gaps = tuple(
            detect_gaps(bars, start_ns=start_ns, end_ns=end_ns, interval_ns=self._interval_ns)
        )
        expected = max(1, (end_ns - start_ns) // self._interval_ns)
        coverage = len(bars) / expected
        return BackfillResult(
            symbol=symbol, feed_param=self._feed_param, bars=bars, gaps=gaps,
            windows_fetched=len(windows), coverage_ratio=min(1.0, coverage),
        )


def reconcile_historical_live(
    historical: Iterable[HistBar], live: Iterable[HistBar]
) -> tuple[list[HistBar], list[int]]:
    """Merge historical + live bars; LIVE wins on overlapping intervals.

    Returns (merged ascending, conflict_interval_starts) where a conflict is an interval
    present in both with differing OHLCV (live value is kept). Never substitutes one feed's
    bars for another's missing intervals — only overlapping intervals are reconciled.
    """
    hist = {b.interval_start_ns: b for b in historical}
    conflicts: list[int] = []
    merged = dict(hist)
    for bar in live:
        key = bar.interval_start_ns
        if key in hist and hist[key] != bar:
            conflicts.append(key)
        merged[key] = bar  # live wins
    return [merged[k] for k in sorted(merged)], sorted(conflicts)


class WarmupTracker:
    """Per-(account, symbol) observation counter + execution-readiness gate."""

    def __init__(self, *, min_observations: int) -> None:
        if min_observations <= 0:
            raise ValueError("min_observations must be positive")
        self._min = min_observations
        self._counts: dict[tuple[str, str], int] = {}

    def observe(self, account: str, symbol: str, count: int = 1) -> None:
        self._counts[(account, symbol)] = self._counts.get((account, symbol), 0) + count

    def count(self, account: str, symbol: str) -> int:
        return self._counts.get((account, symbol), 0)

    def is_ready(self, account: str, symbol: str) -> bool:
        """True iff this account's symbol has enough valid observations to be eligible."""
        return self.count(account, symbol) >= self._min
