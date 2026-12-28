from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest

from cengine.engine_state import EngineState, EngineStateMachine
from cengine.journal import AuditJournal
from cengine.reservations import RiskReservation, RiskReservationBook
from cengine.safety import (
    MarketGateConfig,
    MarketSafetyGate,
    MarketSessionGate,
    MissingBarGap,
    SessionConfig,
)
from order_manager import Side


def test_journal_reopens_without_sequence_reset(tmp_path):
    path = tmp_path / "audit.jsonl"
    first = AuditJournal(path)
    assert first.append("start", 1, {"state": "ready"}) == 1
    restarted = AuditJournal(path)
    assert restarted.append("restart", 2, {"state": "reconciling"}) == 2
    assert [record["sequence"] for record in restarted.records()] == [1, 2]


def test_journal_detects_dropped_or_modified_record(tmp_path):
    path = tmp_path / "audit.jsonl"
    journal = AuditJournal(path)
    journal.append("one", 1, {})
    journal.append("two", 2, {})
    lines = path.read_text().splitlines()
    path.write_text(lines[1] + "\n")
    with pytest.raises(ValueError, match="sequence gap"):
        AuditJournal(path)


def test_engine_kill_switch_blocks_ordering():
    state = EngineStateMachine()
    state.transition(EngineState.RECONCILING)
    state.transition(EngineState.READY)
    state.transition(EngineState.RUNNING)
    state.kill("broker divergence")
    with pytest.raises(RuntimeError, match="killed"):
        state.require_ordering_enabled()


def test_reordered_and_missing_bars_trip_gates():
    gate = MarketSafetyGate(MarketGateConfig(max_feed_age_ns=10, max_bar_gap_ns=5))
    gate.observe("AAPL", 10, channel="bar")
    with pytest.raises(RuntimeError, match="out-of-order"):
        gate.observe("AAPL", 9, channel="bar")
    with pytest.raises(RuntimeError, match="missing-bar"):
        gate.observe("AAPL", 20, channel="bar")


def test_missing_bar_gap_is_typed_and_carries_symbol():
    # The gap raises the typed MissingBarGap (a RuntimeError subclass, so fail-closed callers
    # still catch it) carrying the offending symbol, so ingestion can quarantine JUST that symbol
    # instead of tearing down the whole feed.
    gate = MarketSafetyGate(MarketGateConfig(max_feed_age_ns=10, max_bar_gap_ns=5))
    gate.observe("XLI", 10, channel="bar")
    with pytest.raises(MissingBarGap) as ei:
        gate.observe("XLI", 20, channel="bar")  # gap 10 > 5
    assert ei.value.symbol == "XLI"
    assert isinstance(ei.value, RuntimeError)  # backward-compatible fail-closed


def test_missing_bar_gap_trips_once_not_every_subsequent_bar():
    # After a gap trips, the last-bar mark advances to the gapped bar, so a NEXT bar at normal
    # spacing does NOT re-trip — the symbol is quarantined once, not on every bar.
    gate = MarketSafetyGate(MarketGateConfig(max_feed_age_ns=1_000, max_bar_gap_ns=5))
    gate.observe("XLI", 10, channel="bar")
    with pytest.raises(MissingBarGap):
        gate.observe("XLI", 20, channel="bar")  # gap 10 > 5 → trips
    gate.observe("XLI", 23, channel="bar")       # gap 3 <= 5 from 20 → must NOT raise
    gate.observe("XLI", 25, channel="bar")       # gap 2 <= 5 → must NOT raise


def test_missing_bar_gate_is_session_aware():
    # ROOT-CAUSE fix: an overnight/weekend/holiday gap is a SESSION BOUNDARY, not a missing bar,
    # so it must NOT trip; a genuine over-threshold gap INSIDE one open session still trips.
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI
    session = MarketSessionGate(SessionConfig("America/New_York", 9 * 60 + 30, 16 * 60, (0, 1, 2, 3, 4)))
    gate = MarketSafetyGate(
        MarketGateConfig(max_feed_age_ns=10_000_000_000_000, max_bar_gap_ns=900_000_000_000),  # 900s
        session_gate=session,
    )

    def ns(y, m, d, hh, mm):
        return int(_dt.datetime(y, m, d, hh, mm, tzinfo=_ZI("America/New_York")).timestamp() * 1_000_000_000)

    gate.observe("XLI", ns(2026, 12, 11, 15, 59), channel="bar")  # Friday close-ish
    gate.observe("XLI", ns(2026, 12, 14, 9, 30), channel="bar")   # Monday open — boundary, NO raise
    with pytest.raises(MissingBarGap):
        gate.observe("XLI", ns(2026, 12, 14, 9, 50), channel="bar")  # 20min same-session gap > 900s


def test_missing_bar_gate_without_session_still_trips_on_any_gap():
    # Backward-compat: no session calendar → any over-threshold gap trips (pure continuity).
    gate = MarketSafetyGate(MarketGateConfig(max_feed_age_ns=1_000, max_bar_gap_ns=5))
    gate.observe("AAPL", 10, channel="bar")
    with pytest.raises(MissingBarGap):
        gate.observe("AAPL", 100, channel="bar")


def test_interleaved_channels_do_not_trip_ordering_gate():
    # A real market-data feed multiplexes quotes and trades whose cross-channel
    # timestamps are not mutually monotonic. Ordering is enforced per channel,
    # so this interleaving must be accepted, while freshness reflects the
    # newest observation across all channels for the symbol.
    gate = MarketSafetyGate(MarketGateConfig(max_feed_age_ns=1_000, max_bar_gap_ns=1_000))
    gate.observe("QQQ", 100, channel="quote")
    gate.observe("QQQ", 99, channel="trade")  # earlier trade, different channel: OK
    gate.observe("QQQ", 101, channel="quote")
    gate.observe("QQQ", 100, channel="trade")
    gate.require_fresh("QQQ", 101)  # freshest across channels
    with pytest.raises(RuntimeError, match="out-of-order"):
        gate.observe("QQQ", 100, channel="quote")  # backwards within the quote channel


def test_reservations_are_atomic_under_concurrency():
    book = RiskReservationBook()

    def reserve(index: int) -> None:
        book.reserve(RiskReservation(str(index), "AAPL", Side.BUY, 1, 100))

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(reserve, range(100)))
    assert book.projected_position("AAPL", 5) == 105
    assert book.gross_notional_ticks() == 10_000


def test_explicit_market_session_gate():
    gate = MarketSessionGate(SessionConfig("America/New_York", 570, 960, (0, 1, 2, 3, 4)))
    open_time = datetime(2026, 9, 21, 14, 0, tzinfo=timezone.utc)
    gate.require_open(int(open_time.timestamp() * 1_000_000_000))
    closed_time = datetime(2026, 9, 20, 14, 0, tzinfo=timezone.utc)
    with pytest.raises(RuntimeError, match="weekday"):
        gate.require_open(int(closed_time.timestamp() * 1_000_000_000))
