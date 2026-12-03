"""Alpaca 24/5 addendum §A — canonical feed registry metadata + distinctions."""

from __future__ import annotations

from cengine.feed_registry import (
    REGISTRY,
    LatencyClass,
    QuoteQuality,
    channel_supported,
    get_feed_spec,
    historical_feed_param,
    is_execution_grade,
    requires_entitlement,
)

_EXACT_URLS = {
    "sip": "wss://stream.data.alpaca.markets/v2/sip",
    "iex": "wss://stream.data.alpaca.markets/v2/iex",
    "delayed_sip": "wss://stream.data.alpaca.markets/v2/delayed_sip",
    "boats": "wss://stream.data.alpaca.markets/v1beta1/boats",
    "overnight": "wss://stream.data.alpaca.markets/v1beta1/overnight",
}


def test_registry_urls_match_official_endpoints():
    for name, url in _EXACT_URLS.items():
        assert get_feed_spec(name).url == url


def test_boats_and_overnight_are_distinct_identities():
    boats = get_feed_spec("boats")
    overnight = get_feed_spec("overnight")
    assert boats.name != overnight.name
    assert boats.api_version == overnight.api_version == "v1beta1"
    # BOATS is real-time executable; OVERNIGHT is derived, not equivalent to BOATS.
    assert boats.execution_grade is True
    assert overnight.execution_grade is False
    assert overnight.quote_quality == QuoteQuality.DERIVED


def test_execution_grade_flags():
    assert is_execution_grade("sip") is True
    assert is_execution_grade("iex") is True
    assert is_execution_grade("boats") is True
    assert is_execution_grade("delayed_sip") is False  # 15m delayed
    assert is_execution_grade("overnight") is False     # derived


def test_historical_feed_param_rules():
    # Historical BOATS uses feed=boats (delayed on free plan); NEVER feed=overnight (§C).
    assert historical_feed_param("boats") == "boats"
    assert historical_feed_param("overnight") is None
    assert historical_feed_param("sip") == "sip"


def test_delayed_sip_latency_class():
    assert get_feed_spec("delayed_sip").latency_class == LatencyClass.DELAYED_15M


def test_entitlement_requirements():
    assert requires_entitlement("iex") is False
    assert requires_entitlement("sip") is True
    assert requires_entitlement("boats") is True


def test_boats_channels_not_assumed_from_generic_docs():
    # trades/quotes documented; higher-level channels recorded as UNVERIFIED (§G).
    assert channel_supported("boats", "trades") is True
    assert channel_supported("boats", "quotes") is True
    assert channel_supported("boats", "bars") is False
    assert "bars" in get_feed_spec("boats").unverified_channels
    # SIP/IEX expose the full documented channel set
    assert channel_supported("sip", "bars") is True


def test_consolidation_matches_feed_module():
    assert get_feed_spec("sip").consolidated is True
    assert get_feed_spec("delayed_sip").consolidated is True
    assert get_feed_spec("iex").consolidated is False
    assert get_feed_spec("boats").consolidated is False
    assert get_feed_spec("overnight").consolidated is False


def test_registry_covers_the_five_policy_feeds():
    assert set(REGISTRY) == {"sip", "iex", "delayed_sip", "boats", "overnight"}
