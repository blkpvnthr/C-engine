"""M3: a live SIP bar gap feed-quarantines one symbol AND schedules a bounded,
off-hot-path REST backfill of the hole by invalidating that symbol in the already-
running continuous warm-up scheduler. These exercise the engine-side wiring on a
partially-constructed MarketEngine (no network, no live orders, no full startup)."""

from __future__ import annotations

import asyncio

from cengine.safety import MissingBarGap
from market_data.alpaca_stream import BarEvent
from trade import MarketEngine


def _bar(symbol: str, ts_ns: int) -> BarEvent:
    return BarEvent(
        symbol=symbol, timestamp_ns=ts_ns,
        open_ticks=4_000_000, high_ticks=4_010_000, low_ticks=3_990_000,
        close_ticks=4_005_000, volume=1000, trade_count=10,
        vwap_ticks=4_003_000, sequence=1, received_ns=ts_ns)


class _TrippingGate:
    """Market gate that always trips the missing-bar gap for the observed symbol."""

    def observe(self, symbol, timestamp_ns, *, channel):
        raise MissingBarGap(symbol)


class _RecordingScheduler:
    def __init__(self):
        self.invalidated: list[str] = []

    def invalidate(self, symbol: str) -> bool:
        self.invalidated.append(symbol)
        return True


def _engine_with(gate, scheduler):
    eng = MarketEngine.__new__(MarketEngine)
    eng.archive = None
    eng.market_gate = gate
    eng._feed_quarantined_symbols = set()
    eng._warmup_scheduler = scheduler
    return eng


def test_feed_quarantine_schedules_backfill_invalidate():
    sched = _RecordingScheduler()
    eng = _engine_with(_TrippingGate(), sched)

    asyncio.run(eng._publish_market_event(_bar("XLI", 1_000)))

    assert "XLI" in eng._feed_quarantined_symbols        # symbol quarantined (new entries blocked)
    assert sched.invalidated == ["XLI"]                  # gap backfill scheduled on the running scheduler


def test_backfill_invalidate_fires_once_per_quarantine_not_every_gap_bar():
    # The scheduler is invalidated once when the symbol ENTERS quarantine, not on every
    # subsequent gapped bar (which would re-queue redundant REST fetches).
    sched = _RecordingScheduler()
    eng = _engine_with(_TrippingGate(), sched)

    asyncio.run(eng._publish_market_event(_bar("XLI", 1_000)))
    asyncio.run(eng._publish_market_event(_bar("XLI", 2_000)))
    asyncio.run(eng._publish_market_event(_bar("XLI", 3_000)))

    assert eng._feed_quarantined_symbols == {"XLI"}
    assert sched.invalidated == ["XLI"]  # exactly once


def test_backfill_wiring_is_optional_no_scheduler_is_safe():
    eng = _engine_with(_TrippingGate(), None)  # warm-up scheduler disabled
    # Must not raise even though there is no scheduler to invalidate.
    asyncio.run(eng._publish_market_event(_bar("XLI", 1_000)))
    assert eng._feed_quarantined_symbols == {"XLI"}


def test_warmup_priority_inputs_puts_gapped_symbols_first():
    eng = MarketEngine.__new__(MarketEngine)
    eng.portfolio = None
    eng.order_manager = None
    eng._canonical_for_adaptive = None
    eng._bridge_client = None
    eng._feed_quarantined_symbols = {"XLI", "XLK"}

    groups = eng._warmup_priority_inputs()
    # Gapped symbols lead the highest-priority group so the next bounded warm-up batch
    # refills their hole before working through the master universe.
    assert groups["positions"][:2] == ["XLI", "XLK"]
    assert groups["references"] == ["SPY", "QQQ", "DIA", "IWM"]
