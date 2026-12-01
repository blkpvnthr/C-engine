"""M9.2 — lakehouse -> bars loader (directive §7/§9).

Reads the genuine bronze market_bars corpus into the canonical ``bars`` dict (float prices from
ticks/price_scale, ascending de-duplicated event timestamps). Skips gracefully when the corpus is
absent so the suite stays runnable without the full local lakehouse.
"""
from __future__ import annotations

import glob as _glob

import numpy as np
import pytest

from cengine.lakehouse.temporal_datasets import available_symbols, load_bars

_HAS_DATA = bool(_glob.glob("data/lakehouse/bronze/market_bars/**/*.parquet", recursive=True))
pytestmark = pytest.mark.skipif(not _HAS_DATA, reason="local market_bars corpus not present")


def test_load_aapl_window_shapes_and_ordering():
    b = load_bars("AAPL", "1Min", start="2020-01-02", end="2020-01-04")
    assert len(b["c"]) > 0
    # all arrays equal length
    n = len(b["c"])
    for k in ("o", "h", "l", "c", "v", "ts", "avail_ts"):
        assert len(b[k]) == n, k
    # strictly increasing timestamps (deduped)
    assert np.all(np.diff(b["ts"]) > 0)
    # availability never before event time (point-in-time)
    assert np.all(b["avail_ts"] >= b["ts"])


def test_prices_are_scaled_floats_and_valid_ohlc():
    b = load_bars("AAPL", "1Min", start="2020-01-02", end="2020-01-03")
    assert b["c"].dtype == np.float64
    assert np.all(b["o"] > 0) and np.all(b["c"] > 0)
    # AAPL early-2020 split-adjusted-raw price is in a sane range
    assert 10.0 < float(np.median(b["c"])) < 2000.0
    # OHLC ordering holds
    assert np.all(b["h"] >= b["l"])
    assert np.all(b["h"] >= np.maximum(b["o"], b["c"]) - 1e-9)
    assert np.all(b["l"] <= np.minimum(b["o"], b["c"]) + 1e-9)


def test_tick_scaling_matches_raw():
    import duckdb
    con = duckdb.connect()
    rd = ("read_parquet('data/lakehouse/bronze/market_bars/**/*.parquet', "
          "hive_partitioning=true, union_by_name=true)")
    raw = con.execute(
        f"SELECT bar_close_ticks, price_scale, event_timestamp_ns FROM {rd} "
        f"WHERE timeframe='1Min' AND symbol_id='AAPL' ORDER BY event_timestamp_ns LIMIT 1"
    ).fetchone()
    b = load_bars("AAPL", "1Min")
    assert b["ts"][0] == raw[2]
    assert abs(b["c"][0] - raw[0] / raw[1]) < 1e-9


def test_missing_symbol_returns_empty():
    b = load_bars("ZZZZ_NOT_A_SYMBOL", "1Min")
    assert len(b["c"]) == 0
    assert len(b["ts"]) == 0


def test_available_symbols_lists_tickers():
    syms = available_symbols("1Min")
    assert "AAPL" in syms
    assert all(isinstance(s, str) for s in syms)
