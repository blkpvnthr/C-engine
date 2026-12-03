"""Tests for the crypto streaming client deterministic core (M10.2)."""

from __future__ import annotations

import json

import pytest

from market_data.crypto_orderbook import ParsedOrderBookMessage
from market_data.crypto_stream import (
    CRYPTO_PRICE_SCALE,
    CRYPTO_SIZE_SCALE,
    CryptoBarEvent,
    CryptoConnectionLimitError,
    CryptoControlMessage,
    CryptoMarketDataStream,
    CryptoQuoteEvent,
    CryptoStreamRouter,
    CryptoTradeEvent,
    build_crypto_subscribe,
    crypto_ws_url,
    parse_crypto_message,
)

TS = "2026-12-01T00:00:00Z"


# --- subscribe builder -------------------------------------------------------

def test_build_subscribe_all_channels_uppercased():
    msg = build_crypto_subscribe(["btc/usd", "eth/usd"])
    assert msg["action"] == "subscribe"
    assert msg["trades"] == ["BTC/USD", "ETH/USD"]
    assert set(msg) == {"action", "trades", "quotes", "bars", "orderbooks"}


def test_build_subscribe_rejects_empty():
    with pytest.raises(ValueError):
        build_crypto_subscribe([])
    with pytest.raises(ValueError):
        build_crypto_subscribe(["BTC/USD"], trades=False, quotes=False,
                               bars=False, orderbooks=False)


def test_crypto_ws_url():
    assert crypto_ws_url("us").endswith("/v1beta3/crypto/us")
    assert "sandbox" in crypto_ws_url("us", sandbox=True)


# --- message parsing ---------------------------------------------------------

def test_parse_trade():
    ev = parse_crypto_message({"T": "t", "S": "BTC/USD", "t": TS, "i": 7,
                               "p": 95000.5, "s": 0.25, "tks": "B"})
    assert isinstance(ev, CryptoTradeEvent)
    assert ev.price_ticks == int(95000.5 * CRYPTO_PRICE_SCALE)
    assert ev.size_lots == int(0.25 * CRYPTO_SIZE_SCALE)
    assert ev.price == pytest.approx(95000.5)
    assert ev.size == pytest.approx(0.25)
    assert ev.taker_side == "B"


def test_parse_quote():
    ev = parse_crypto_message({"T": "q", "S": "BTC/USD", "t": TS,
                               "bp": 95000, "bs": 1.5, "ap": 95001, "as": 0.5})
    assert isinstance(ev, CryptoQuoteEvent)
    assert ev.bid_price_ticks == 95000 * CRYPTO_PRICE_SCALE
    assert ev.ask_size_lots == int(0.5 * CRYPTO_SIZE_SCALE)


@pytest.mark.parametrize("t,expected", [("b", "minute"), ("d", "daily"), ("u", "updated")])
def test_parse_bar_types(t, expected):
    ev = parse_crypto_message({"T": t, "S": "BTC/USD", "t": TS,
                               "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 10, "n": 5, "vw": 1.2})
    assert isinstance(ev, CryptoBarEvent)
    assert ev.bar_type == expected
    assert ev.close_ticks == int(1.5 * CRYPTO_PRICE_SCALE)
    assert ev.vwap_ticks == int(1.2 * CRYPTO_PRICE_SCALE)


def test_parse_orderbook_returns_parsed_message():
    ev = parse_crypto_message({"T": "o", "S": "BTC/USD", "t": TS,
                               "b": [{"p": 100, "s": 1}], "a": [{"p": 101, "s": 1}], "r": True})
    assert isinstance(ev, ParsedOrderBookMessage)
    assert ev.is_reset is True


def test_parse_control_and_unknown():
    err = parse_crypto_message({"T": "error", "code": 406, "msg": "connection limit exceeded"})
    assert isinstance(err, CryptoControlMessage) and err.code == 406 and err.kind == "error"
    unk = parse_crypto_message({"T": "zzz"})
    assert isinstance(unk, CryptoControlMessage) and unk.kind == "unknown"


# --- router ------------------------------------------------------------------

async def test_router_routes_and_counts():
    seen: dict = {"t": [], "q": [], "b": [], "o": []}
    r = CryptoStreamRouter(
        on_trade=lambda e: seen["t"].append(e),
        on_quote=lambda e: seen["q"].append(e),
        on_bar=lambda e: seen["b"].append(e),
        on_orderbook=lambda book, msg: seen["o"].append(book),
    )
    await r.dispatch({"T": "t", "S": "BTC/USD", "t": TS, "p": 1, "s": 1})
    await r.dispatch({"T": "q", "S": "BTC/USD", "t": TS, "bp": 1, "bs": 1, "ap": 2, "as": 1})
    await r.dispatch({"T": "b", "S": "BTC/USD", "t": TS, "o": 1, "h": 1,
                      "l": 1, "c": 1, "v": 1, "n": 1})
    await r.dispatch({"T": "o", "S": "BTC/USD", "t": TS,
                      "b": [{"p": 100, "s": 2}], "a": [{"p": 101, "s": 1}], "r": True})
    assert r.trades == 1 and r.quotes == 1 and r.bars == 1 and r.orderbook_updates == 1
    assert len(seen["t"]) == 1 and len(seen["o"]) == 1
    # order book was reconstructed inside the router
    assert r.books.book("BTC/USD").best_bid() == 100


async def test_router_406_raises_connection_limit():
    r = CryptoStreamRouter()
    with pytest.raises(CryptoConnectionLimitError):
        await r.dispatch({"T": "error", "code": 406, "msg": "connection limit exceeded"})
    assert r.errors == 1


async def test_router_handler_exception_is_swallowed():
    def boom(_e):
        raise RuntimeError("bad consumer")
    r = CryptoStreamRouter(on_trade=boom)
    # must not raise — a bad consumer cannot break the feed
    await r.dispatch({"T": "t", "S": "BTC/USD", "t": TS, "p": 1, "s": 1})
    assert r.trades == 1


async def test_router_feed_json_batch():
    r = CryptoStreamRouter()
    text = json.dumps([
        {"T": "t", "S": "BTC/USD", "t": TS, "p": 1, "s": 1},
        {"T": "q", "S": "BTC/USD", "t": TS, "bp": 1, "bs": 1, "ap": 2, "as": 1},
    ])
    n = await r.feed_json(text)
    assert n == 2 and r.trades == 1 and r.quotes == 1


# --- async client (no socket) ------------------------------------------------

def test_stream_subscribe_message_and_url():
    s = CryptoMarketDataStream(["BTC/USD", "ETH/USD"], router=CryptoStreamRouter())
    assert s.url.endswith("/v1beta3/crypto/us")
    msg = s.subscribe_message()
    assert msg["orderbooks"] == ["BTC/USD", "ETH/USD"]


async def test_stream_handle_text_feeds_router():
    r = CryptoStreamRouter()
    s = CryptoMarketDataStream(["BTC/USD"], router=r)
    await s._handle_text(json.dumps([{"T": "t", "S": "BTC/USD", "t": TS, "p": 1, "s": 1}]))
    assert r.trades == 1
