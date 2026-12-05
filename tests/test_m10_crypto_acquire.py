"""Tests for genuine crypto historical acquisition (M10.6/10.7/10.9).

No network: the HTTP fetcher is injected. Validates URL building, payload parsing,
pagination, provenance tagging, and parquet round-trip.
"""

from __future__ import annotations

import pyarrow.parquet as pq

from cengine.decision_events import EvidenceProvenance
from cengine.m10.crypto_acquire import (
    build_bars_url,
    fetch_bars,
    parse_bars,
    write_bars_parquet,
)
from market_data.crypto_orderbook import CRYPTO_PRICE_SCALE

_BAR = {"t": "2024-01-01T00:00:00Z", "o": 42274.0, "h": 44217.0, "l": 42183.0,
        "c": 44198.0, "v": 0.95, "n": 164, "vw": 43195.14}


def test_build_bars_url():
    url = build_bars_url("BTC/USD", "1Day", start="2024-01-01", limit=5)
    assert "symbols=BTC%2FUSD" in url
    assert "timeframe=1Day" in url and "start=2024-01-01" in url and "limit=5" in url
    assert "page_token" not in url
    assert "page_token=TOK" in build_bars_url("BTC/USD", "1Day", start="2024-01-01",
                                              page_token="TOK")


def test_parse_bars_ticks_and_provenance():
    rows = parse_bars("BTC/USD", "1Day", {"bars": {"BTC/USD": [_BAR]}})
    assert len(rows) == 1
    r = rows[0]
    assert r.close_ticks == int(44198.0 * CRYPTO_PRICE_SCALE)
    assert r.vwap_ticks == int(43195.14 * CRYPTO_PRICE_SCALE)
    assert r.trade_count == 164
    assert r.provenance == EvidenceProvenance.HISTORICAL_CRYPTO_REPLAY.value
    assert r.event_timestamp_ns == 1704067200 * 1_000_000_000


def test_parse_bars_empty():
    assert parse_bars("BTC/USD", "1Day", {}) == []
    assert parse_bars("BTC/USD", "1Day", {"bars": {}}) == []


def test_fetch_bars_follows_pagination():
    calls: list[str] = []

    def fake(url: str) -> dict:
        calls.append(url)
        if "page_token=TOK" in url:
            return {"bars": {"BTC/USD": [dict(_BAR, t="2024-01-03T00:00:00Z")]},
                    "next_page_token": None}
        return {"bars": {"BTC/USD": [_BAR, dict(_BAR, t="2024-01-02T00:00:00Z")]},
                "next_page_token": "TOK"}

    rows = fetch_bars("BTC/USD", "1Day", start="2024-01-01", fetcher=fake)
    assert len(rows) == 3
    assert len(calls) == 2
    assert "page_token=TOK" in calls[1]  # second call followed the token


def test_fetch_bars_single_page():
    def fake(_url: str) -> dict:
        return {"bars": {"BTC/USD": [_BAR]}, "next_page_token": None}

    rows = fetch_bars("BTC/USD", "1Day", start="2024-01-01", fetcher=fake)
    assert len(rows) == 1


def test_write_bars_parquet_round_trip(tmp_path):
    rows = parse_bars("BTC/USD", "1Day", {"bars": {"BTC/USD": [_BAR]}})
    path = write_bars_parquet(rows, str(tmp_path), "BTC/USD", "1Day")
    assert path is not None
    table = pq.read_table(path)
    assert table.num_rows == 1
    assert table.column("provenance")[0].as_py() == \
        EvidenceProvenance.HISTORICAL_CRYPTO_REPLAY.value


def test_write_bars_parquet_empty_returns_none(tmp_path):
    assert write_bars_parquet([], str(tmp_path), "BTC/USD", "1Day") is None
