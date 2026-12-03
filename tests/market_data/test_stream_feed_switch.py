"""M10 Stage 6b — AlpacaMarketDataStream feed-swap + connection generation (offline)."""

from __future__ import annotations

import asyncio

from market_data.alpaca_stream import AlpacaMarketDataStream
from market_data.feed import build_url, feed_from_url


def _stream(url):
    return AlpacaMarketDataStream(["QQQ"], api_key="K", api_secret="S", url=url)


def test_connection_generation_starts_at_zero():
    s = _stream(build_url("iex", sandbox=False))
    assert s.connection_generation == 0


def test_switch_feed_retargets_endpoint_and_feed():
    s = _stream(build_url("sip", sandbox=False))
    assert feed_from_url(s._url) == "sip"
    new_feed = asyncio.run(s.switch_feed(build_url("boats", sandbox=False)))
    assert new_feed == "boats"
    assert s._feed == "boats"
    assert feed_from_url(s._url) == "boats"


def test_switch_feed_to_overnight_endpoint():
    s = _stream(build_url("boats", sandbox=False))
    new_feed = asyncio.run(s.switch_feed(build_url("overnight", sandbox=False)))
    assert new_feed == "overnight"
    assert s._url.endswith("/v1beta1/overnight")


def test_switch_feed_without_socket_is_safe():
    s = _stream(build_url("iex", sandbox=False))
    assert s._socket is None
    asyncio.run(s.switch_feed(build_url("sip", sandbox=False)))  # must not raise
    assert s._feed == "sip"
