"""Deterministic trade-to-bar aggregation for sparse/overnight feeds (Stage 6c, §G).

Where a feed does not provide native bars (e.g. BOATS channel support is unverified,
feed_registry), bars are built locally from eligible trades with DETERMINISTIC output:
the same set of trades, in any arrival order, always yields identical bars. Handles
out-of-order arrival, duplicate trade ids, late trades, trade corrections and
cancellations, and missing intervals (NO fabrication — an interval with no eligible
trade produces no bar). Intervals are absolute-nanosecond windows, so daylight-saving
and overnight date rollover never distort them (those are labelling concerns applied at
the provenance layer). Bars are tagged INCOMPLETE / FINALIZED / CORRECTED so consumers
never mistake a forming or adjusted bar for a settled one.

Prices are integer ticks (engine-native); sizes are integer share counts.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable, Optional


class BarStatus(str, Enum):
    INCOMPLETE = "incomplete"  # interval not yet closed (still accepting trades)
    FINALIZED = "finalized"    # interval closed; no correction/cancel applied
    CORRECTED = "corrected"    # interval closed; a correction/cancel changed it


@dataclass(frozen=True, slots=True)
class Trade:
    """A normalized trade. ``canceled`` removes it; a later trade with the same
    ``trade_id`` and a higher ``correction_seq`` supersedes an earlier one."""

    symbol: str
    trade_id: str
    timestamp_ns: int
    price_ticks: int
    size: int
    conditions: tuple[str, ...] = ()
    canceled: bool = False
    correction_seq: int = 0  # higher wins for the same trade_id (corrections)


@dataclass(frozen=True, slots=True)
class AggregatedBar:
    symbol: str
    feed: str
    interval_start_ns: int
    interval_ns: int
    open_ticks: int
    high_ticks: int
    low_ticks: int
    close_ticks: int
    volume: int
    trade_count: int
    status: BarStatus


DEFAULT_INTERVAL_NS = 60_000_000_000  # 1 minute


class TradeBarAggregator:
    """Deterministic OHLCV aggregator keyed by interval; idempotent on trade_id."""

    def __init__(
        self, *, symbol: str, feed: str, interval_ns: int = DEFAULT_INTERVAL_NS
    ) -> None:
        if interval_ns <= 0:
            raise ValueError("interval_ns must be positive")
        self._symbol = symbol
        self._feed = feed
        self._interval_ns = interval_ns
        # trade_id -> winning Trade (highest correction_seq); canceled trades retained
        # as tombstones so a late duplicate cannot resurrect a cancellation.
        self._trades: dict[str, Trade] = {}
        self._finalized_through_ns: Optional[int] = None
        # intervals that were finalized and then changed by a late correction/cancel.
        self._corrected_intervals: set[int] = set()

    def _interval_start(self, ts_ns: int) -> int:
        return (ts_ns // self._interval_ns) * self._interval_ns

    def add_trade(self, trade: Trade) -> None:
        """Add/replace a trade. Idempotent on trade_id; higher correction_seq wins."""
        if trade.symbol != self._symbol:
            raise ValueError(f"trade symbol {trade.symbol!r} != aggregator {self._symbol!r}")
        existing = self._trades.get(trade.trade_id)
        if existing is not None and trade.correction_seq <= existing.correction_seq:
            return  # stale duplicate / older correction — ignore (idempotent)
        # If this changes an already-finalized interval, mark it corrected.
        affected = self._interval_start(trade.timestamp_ns)
        if existing is not None:
            prev_affected = self._interval_start(existing.timestamp_ns)
            if self._is_finalized(prev_affected):
                self._corrected_intervals.add(prev_affected)
        if self._is_finalized(affected):
            self._corrected_intervals.add(affected)
        self._trades[trade.trade_id] = trade

    def _is_finalized(self, interval_start_ns: int) -> bool:
        return (
            self._finalized_through_ns is not None
            and interval_start_ns + self._interval_ns <= self._finalized_through_ns
        )

    def finalize_through(self, now_ns: int) -> None:
        """Mark every interval ending at or before ``now_ns`` as closed."""
        if self._finalized_through_ns is None or now_ns > self._finalized_through_ns:
            self._finalized_through_ns = now_ns

    def _eligible(self) -> list[Trade]:
        return [t for t in self._trades.values() if not t.canceled]

    def bars(self) -> list[AggregatedBar]:
        """Return all non-empty bars, ascending by interval. Deterministic.

        An interval with no eligible (non-canceled) trade yields NO bar (missing
        intervals are never fabricated). OHLCV is computed from trades sorted by
        (timestamp_ns, trade_id) so order of arrival cannot change the result.
        """
        buckets: dict[int, list[Trade]] = {}
        for t in self._eligible():
            buckets.setdefault(self._interval_start(t.timestamp_ns), []).append(t)

        out: list[AggregatedBar] = []
        for start in sorted(buckets):
            trades = sorted(buckets[start], key=lambda t: (t.timestamp_ns, t.trade_id))
            prices = [t.price_ticks for t in trades]
            volume = sum(t.size for t in trades)
            if self._is_finalized(start):
                status = (
                    BarStatus.CORRECTED
                    if start in self._corrected_intervals
                    else BarStatus.FINALIZED
                )
            else:
                status = BarStatus.INCOMPLETE
            out.append(
                AggregatedBar(
                    symbol=self._symbol, feed=self._feed,
                    interval_start_ns=start, interval_ns=self._interval_ns,
                    open_ticks=prices[0], high_ticks=max(prices), low_ticks=min(prices),
                    close_ticks=prices[-1], volume=volume, trade_count=len(trades),
                    status=status,
                )
            )
        return out


def derive_timeframe(
    bars: Iterable[AggregatedBar], *, source_interval_ns: int, target_interval_ns: int
) -> list[AggregatedBar]:
    """Fold finer bars into a coarser timeframe (e.g. 1m -> 5m). Deterministic.

    ``target_interval_ns`` must be a positive multiple of ``source_interval_ns``. Only
    bars present contribute (missing finer intervals are not fabricated). A coarse bar is
    FINALIZED only if every contributing finer bar is finalized/corrected; CORRECTED if
    any contributor is corrected; otherwise INCOMPLETE.
    """
    if source_interval_ns <= 0 or target_interval_ns <= 0:
        raise ValueError("intervals must be positive")
    if target_interval_ns % source_interval_ns != 0:
        raise ValueError("target_interval_ns must be a multiple of source_interval_ns")

    buckets: dict[int, list[AggregatedBar]] = {}
    symbol = feed = None
    for bar in bars:
        symbol, feed = bar.symbol, bar.feed
        start = (bar.interval_start_ns // target_interval_ns) * target_interval_ns
        buckets.setdefault(start, []).append(bar)

    out: list[AggregatedBar] = []
    for start in sorted(buckets):
        group = sorted(buckets[start], key=lambda b: b.interval_start_ns)
        statuses = {b.status for b in group}
        if BarStatus.INCOMPLETE in statuses:
            status = BarStatus.INCOMPLETE
        elif BarStatus.CORRECTED in statuses:
            status = BarStatus.CORRECTED
        else:
            status = BarStatus.FINALIZED
        out.append(
            AggregatedBar(
                symbol=symbol or "", feed=feed or "",
                interval_start_ns=start, interval_ns=target_interval_ns,
                open_ticks=group[0].open_ticks,
                high_ticks=max(b.high_ticks for b in group),
                low_ticks=min(b.low_ticks for b in group),
                close_ticks=group[-1].close_ticks,
                volume=sum(b.volume for b in group),
                trade_count=sum(b.trade_count for b in group),
                status=status,
            )
        )
    return out
