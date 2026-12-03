"""Tests for the sentiment Parquet lakehouse (M9 §10): spec tree, feed
partitioning, provenance stamping, gold writes and quarantine resilience.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from cengine.sentiment.lakehouse import SentimentLakehouse

EV = 1_764_000_000_000_000_000


@pytest.fixture()
def lake():
    return SentimentLakehouse(root=tempfile.mkdtemp())


def test_market_snapshot_feed_partitioning(lake):
    sip_row = {"symbol": "SPY", "price": 600, "event_timestamp_ns": EV}
    iex_row = {"symbol": "QQQ", "price": 500, "event_timestamp_ns": EV}
    assert lake.ingest_market_snapshot([sip_row], feed="sip") == 1
    assert lake.ingest_market_snapshot([iex_row], feed="iex") == 1
    s = lake.stats()
    assert s["sip_snapshot_records"] == 1
    assert s["iex_snapshot_records"] == 1


def test_spec_tree_layout(lake):
    news = {"source": "cnbc", "title": "x", "text": "y", "content_hash": "h1",
            "event_timestamp_ns": EV}
    lake.ingest_news([news])
    comp = {"composite_sentiment": 10.0, "event_timestamp_ns": EV}
    lake.write_composite_sentiment(comp, feed="sip")
    root = Path(lake.config.root)
    assert root.name == "sentiment"
    assert list((root / "bronze" / "news").rglob("*.parquet"))
    assert list((root / "gold" / "composite_sentiment").rglob("*.parquet"))


def test_provenance_fields_stamped(lake):
    import duckdb

    lake.ingest_market_snapshot([{"symbol": "SPY", "price": 600, "event_timestamp_ns": EV}],
                                feed="sip")
    glob = str(Path(lake.config.root) / "bronze" / "market_snapshots" / "**" / "*.parquet")
    con = duckdb.connect()
    df = con.execute(f"SELECT * FROM read_parquet('{glob}', union_by_name=true) LIMIT 1").df()
    con.close()
    cols = df.columns.tolist()
    for field in ("event_timestamp_ns", "available_at_ns", "ingested_at_ns", "source_feed"):
        assert field in cols, field


def test_gold_regime_and_transition_writes(lake):
    regime_row = {"regime": "strong_risk_on", "event_timestamp_ns": EV}
    trans_row = {"from_regime": "uncertain", "to_regime": "strong_risk_on",
                 "event_timestamp_ns": EV}
    assert lake.write_market_regime(regime_row, feed="sip") == 1
    assert lake.write_regime_transition(trans_row, feed="sip") == 1
    assert lake.count("gold", "market_regimes") == 1
    assert lake.count("gold", "regime_transitions") == 1


def test_feed_transition_record(lake):
    row = {"from_feed": "sip", "to_feed": "iex", "reason": "stale", "event_timestamp_ns": EV}
    assert lake.record_feed_transition(row) == 1
    assert lake.count("bronze", "feed_transitions") == 1


def test_stats_total_and_datasets(lake):
    news = {"source": "x", "title": "t", "text": "b", "content_hash": "c",
            "event_timestamp_ns": EV}
    lake.ingest_news([news])
    s = lake.stats()
    assert s["total_records"] >= 1
    assert "bronze/news" in s["datasets"]


def test_malformed_rows_do_not_raise(lake):
    # Heterogeneous/unserialisable rows must be quarantined, never raised.
    weird = [{"a": 1, "event_timestamp_ns": EV}, {"a": object(), "event_timestamp_ns": EV}]
    lake.write_model_predictions(weird)  # should not raise


def test_count_empty_dataset_zero(lake):
    assert lake.count("gold", "model_evaluations") == 0
