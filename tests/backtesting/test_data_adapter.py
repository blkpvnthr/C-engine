"""PF10.1/§6 — historical data adapter: resampling correctness on a fixture + the real archive."""
from __future__ import annotations

from pathlib import Path

import pytest

from cengine.backtesting.data import (
    align_bars,
    available_symbols,
    coverage,
    load_daily_bars,
)
from cengine.profit_funded.simulation.contracts import BarEvent

MONEY_SCALE = 10_000


def test_daily_resample_is_correct(tmp_path):
    csv = tmp_path / "ZZZ.csv"
    csv.write_text(
        "timestamp,open,high,low,close,volume\n"
        "2022-01-03T09:00:00Z,10.0,11.0,9.5,10.5,100\n"
        "2022-01-03T10:00:00Z,10.5,12.0,10.0,11.8,200\n"   # day 1: O=10 H=12 L=9.5 C=11.8 V=300
        "2022-01-04T09:00:00Z,11.8,11.9,11.0,11.2,150\n")  # day 2: O=11.8 H=11.9 L=11 C=11.2 V=150
    bars = load_daily_bars("ZZZ", archive=tmp_path)
    assert len(bars) == 2
    assert (bars[0].open_ticks, bars[0].high_ticks, bars[0].low_ticks, bars[0].close_ticks,
            bars[0].volume) == (_t(10.0), _t(12.0), _t(9.5), _t(11.8), 300)
    assert bars[1].close_ticks == _t(11.2)
    assert bars[0].ts_ns < bars[1].ts_ns


def _t(d):
    return int(round(d * MONEY_SCALE))


def _bar(ts):
    return BarEvent(ts_ns=ts, open_ticks=_t(10), high_ticks=_t(11), low_ticks=_t(9),
                    close_ticks=_t(10), volume=1)


def test_align_bars_uses_common_session_calendar():
    # AAA has sessions {1,2,3}; BBB has {2,3,4}; common = {2,3}. No synthetic fill.
    symbol_bars = {"AAA": [_bar(1), _bar(2), _bar(3)], "BBB": [_bar(2), _bar(3), _bar(4)]}
    aligned, extra, common = align_bars(symbol_bars)
    assert common == [2, 3]
    assert [b.ts_ns for b in aligned["AAA"]] == [2, 3]
    assert [b.ts_ns for b in aligned["BBB"]] == [2, 3]
    assert len(aligned["AAA"]) == len(aligned["BBB"])   # equal-length, aligned


# The real archive is present in this repo; skip gracefully if a checkout lacks it.
_HAVE_ARCHIVE = Path("market_research/market_data/SPY.csv").exists()


@pytest.mark.skipif(not _HAVE_ARCHIVE, reason="historical archive not present")
def test_real_spy_archive_coverage_and_load():
    cov = coverage("SPY")
    assert cov.n_source_rows > 100_000          # ~1.05M one-minute bars
    assert cov.first_timestamp.startswith("2021")
    bars = load_daily_bars("SPY", start="2022-01-01", end="2022-06-30")
    assert 100 < len(bars) < 140                # ~124 trading days in H1 2022
    assert all(b.high_ticks >= b.low_ticks > 0 for b in bars)
    assert "SPY" in available_symbols() and "QQQ" in available_symbols()
