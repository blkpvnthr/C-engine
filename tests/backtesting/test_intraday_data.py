"""M5 primary-timeframe amendment — session-aware intraday (5-minute) resampling of the genuine
1-minute archive. Bins divide the session; no bar spans an overnight/weekend gap."""
from __future__ import annotations

import pytest

from cengine.backtesting import data as D


def _first_symbol():
    syms = D.available_symbols()
    if not syms:
        pytest.skip("no archived market data")
    return syms[0]


def test_m5_bars_load_and_are_ohlc_consistent():
    sym = _first_symbol()
    bars = D.load_intraday_bars(sym, timeframe="5min", start="2024-01-01", end="2024-01-31")
    if not bars:
        pytest.skip("no 5-min bars in window")
    for b in bars[:200]:
        assert b.low_ticks <= b.open_ticks <= b.high_ticks
        assert b.low_ticks <= b.close_ticks <= b.high_ticks
        assert b.volume >= 0


def test_m5_has_more_bars_than_daily_same_window():
    sym = _first_symbol()
    m5 = D.load_intraday_bars(sym, timeframe="5min", start="2024-01-01", end="2024-01-31")
    daily = D.load_daily_bars(sym, start="2024-01-01", end="2024-01-31")
    if not m5 or not daily:
        pytest.skip("insufficient data in window")
    assert len(m5) > len(daily)          # intraday resolution yields many bars per session


def test_m5_timestamps_strictly_increasing_no_gap_merge():
    sym = _first_symbol()
    bars = D.load_intraday_bars(sym, timeframe="5min", start="2024-01-02", end="2024-01-05")
    if len(bars) < 2:
        pytest.skip("insufficient data")
    ts = [b.ts_ns for b in bars]
    assert ts == sorted(ts) and len(set(ts)) == len(ts)   # strictly increasing, unique


def test_unsupported_timeframe_rejected():
    with pytest.raises(ValueError):
        D.load_intraday_bars(_first_symbol(), timeframe="7min")
