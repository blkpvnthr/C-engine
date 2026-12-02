"""Stage 6e — account-neutral market-data provenance contract (§6e / §I)."""

from __future__ import annotations

import pytest

from cengine.market_provenance import (
    AggregationStatus,
    DataQuality,
    EventOrigin,
    MarketDataProvenance,
    assert_account_neutral,
)


def _prov(**kw):
    base = dict(
        symbol="QQQ", provider="alpaca", feed="boats", session="overnight",
        exchange_timestamp_ns=100, ingestion_timestamp_ns=200,
        origin=EventOrigin.STREAMING, data_quality=DataQuality.REALTIME_EXECUTABLE,
    )
    base.update(kw)
    return MarketDataProvenance(**base)


def test_provenance_preserves_required_fields():
    p = _prov(
        aggregation_status=AggregationStatus.LOCALLY_AGGREGATED,
        connection_generation=3, event_id="t-42", trade_conditions=("@", "T"),
    )
    r = p.as_record()
    for f in ("symbol", "provider", "feed", "session", "exchange_timestamp_ns",
              "ingestion_timestamp_ns", "origin", "data_quality", "aggregation_status",
              "connection_generation", "event_id", "trade_conditions"):
        assert f in r
    assert r["connection_generation"] == 3
    assert r["aggregation_status"] == "locally_aggregated"


def test_execution_grade_only_for_realtime_streaming():
    assert _prov().is_execution_grade() is True
    assert _prov(origin=EventOrigin.HISTORICAL,
                 data_quality=DataQuality.HISTORICAL).is_execution_grade() is False
    assert _prov(data_quality=DataQuality.DELAYED).is_execution_grade() is False
    assert _prov(data_quality=DataQuality.DERIVED).is_execution_grade() is False
    assert _prov(origin=EventOrigin.REPLAY).is_execution_grade() is False


def test_provenance_is_account_neutral():
    r = _prov().as_record()
    for forbidden in ("account_key", "account_id", "account_number", "api_key",
                      "secret_key", "owner"):
        assert forbidden not in r
    assert_account_neutral(r)  # must not raise


def test_assert_account_neutral_rejects_leaked_account_identity():
    bad = _prov().as_record()
    bad["account_key"] = "acct_aaa"
    with pytest.raises(ValueError):
        assert_account_neutral(bad)


def test_international_fields_present_but_optional():
    # US M10 leaves them None; the contract supports MIC/currency/exact-decimal (§I).
    assert _prov().mic is None and _prov().currency is None
    intl = _prov(mic="XLON", currency="GBP", price_scale=10000)
    r = intl.as_record()
    assert r["mic"] == "XLON" and r["currency"] == "GBP" and r["price_scale"] == 10000


def test_provenance_is_immutable():
    import dataclasses

    p = _prov()
    with pytest.raises((dataclasses.FrozenInstanceError, AttributeError)):
        p.feed = "sip"  # type: ignore[misc]
