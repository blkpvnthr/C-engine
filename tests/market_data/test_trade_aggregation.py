"""Stage 6c — deterministic trade->bar aggregation (§G / convergence §4)."""

from __future__ import annotations

import pytest

from cengine.trade_aggregation import (
    BarStatus,
    Trade,
    TradeBarAggregator,
    derive_timeframe,
)

MIN = 60_000_000_000


def _t(tid, minute, sec, price, size, **kw):
    ts = minute * MIN + sec * 1_000_000_000
    return Trade(symbol="QQQ", trade_id=tid, timestamp_ns=ts, price_ticks=price, size=size, **kw)


def _agg():
    return TradeBarAggregator(symbol="QQQ", feed="boats", interval_ns=MIN)


def test_basic_ohlcv():
    a = _agg()
    for t in [_t("1", 0, 1, 100, 10), _t("2", 0, 2, 105, 5), _t("3", 0, 3, 95, 20),
              _t("4", 0, 4, 102, 1)]:
        a.add_trade(t)
    a.finalize_through(1 * MIN)
    bars = a.bars()
    assert len(bars) == 1
    b = bars[0]
    assert (b.open_ticks, b.high_ticks, b.low_ticks, b.close_ticks) == (100, 105, 95, 102)
    assert b.volume == 36 and b.trade_count == 4
    assert b.status == BarStatus.FINALIZED


def test_out_of_order_is_deterministic():
    order1 = [_t("1", 0, 1, 100, 1), _t("2", 0, 2, 110, 1), _t("3", 0, 3, 90, 1)]
    order2 = [order1[2], order1[0], order1[1]]
    a1, a2 = _agg(), _agg()
    for t in order1:
        a1.add_trade(t)
    for t in order2:
        a2.add_trade(t)
    assert a1.bars() == a2.bars()
    assert a1.bars()[0].open_ticks == 100 and a1.bars()[0].close_ticks == 90


def test_duplicate_trade_id_is_idempotent():
    a = _agg()
    a.add_trade(_t("1", 0, 1, 100, 10))
    a.add_trade(_t("1", 0, 1, 100, 10))  # exact duplicate
    assert a.bars()[0].volume == 10 and a.bars()[0].trade_count == 1


def test_late_trade_into_open_interval():
    a = _agg()
    a.add_trade(_t("2", 0, 5, 105, 1))
    a.add_trade(_t("1", 0, 1, 100, 1))  # arrives late but earlier timestamp
    b = a.bars()[0]
    assert b.open_ticks == 100 and b.close_ticks == 105  # ordered by time, not arrival


def test_correction_higher_seq_wins_and_marks_corrected():
    a = _agg()
    a.add_trade(_t("1", 0, 1, 100, 10))
    a.finalize_through(1 * MIN)
    assert a.bars()[0].status == BarStatus.FINALIZED
    # a correction to the same trade id (higher seq) changes the finalized bar
    a.add_trade(_t("1", 0, 1, 100, 25, correction_seq=1))
    b = a.bars()[0]
    assert b.volume == 25
    assert b.status == BarStatus.CORRECTED


def test_stale_correction_is_ignored():
    a = _agg()
    a.add_trade(_t("1", 0, 1, 100, 25, correction_seq=2))
    a.add_trade(_t("1", 0, 1, 100, 10, correction_seq=1))  # older seq -> ignored
    assert a.bars()[0].volume == 25


def test_cancellation_removes_trade():
    a = _agg()
    a.add_trade(_t("1", 0, 1, 100, 10))
    a.add_trade(_t("2", 0, 2, 105, 5))
    a.add_trade(_t("1", 0, 1, 100, 10, canceled=True, correction_seq=1))
    b = a.bars()[0]
    assert b.volume == 5 and b.trade_count == 1 and b.open_ticks == 105


def test_missing_intervals_are_not_fabricated():
    a = _agg()
    a.add_trade(_t("1", 0, 1, 100, 1))   # minute 0
    a.add_trade(_t("2", 2, 1, 110, 1))   # minute 2 (minute 1 has no trades)
    a.finalize_through(3 * MIN)
    starts = [b.interval_start_ns for b in a.bars()]
    assert starts == [0, 2 * MIN]  # no fabricated minute-1 bar


def test_incomplete_before_finalize():
    a = _agg()
    a.add_trade(_t("1", 0, 1, 100, 1))
    assert a.bars()[0].status == BarStatus.INCOMPLETE
    a.finalize_through(1 * MIN)
    assert a.bars()[0].status == BarStatus.FINALIZED


def test_symbol_mismatch_rejected():
    a = _agg()
    with pytest.raises(ValueError):
        a.add_trade(Trade(symbol="SPY", trade_id="x", timestamp_ns=0, price_ticks=1, size=1))


def test_derive_1m_to_5m():
    a = _agg()
    for m in range(5):
        a.add_trade(_t(f"{m}", m, 1, 100 + m, 2))
    a.finalize_through(5 * MIN)
    five = derive_timeframe(a.bars(), source_interval_ns=MIN, target_interval_ns=5 * MIN)
    assert len(five) == 1
    b = five[0]
    assert b.interval_ns == 5 * MIN
    assert b.open_ticks == 100 and b.close_ticks == 104
    assert b.high_ticks == 104 and b.low_ticks == 100
    assert b.volume == 10 and b.trade_count == 5
    assert b.status == BarStatus.FINALIZED


def test_derive_rejects_non_multiple():
    with pytest.raises(ValueError):
        derive_timeframe([], source_interval_ns=MIN, target_interval_ns=MIN + 1)


def test_derive_incomplete_propagates():
    a = _agg()
    a.add_trade(_t("1", 0, 1, 100, 1))  # minute 0, not finalized -> incomplete
    five = derive_timeframe(a.bars(), source_interval_ns=MIN, target_interval_ns=5 * MIN)
    assert five[0].status == BarStatus.INCOMPLETE
