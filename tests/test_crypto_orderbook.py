"""Tests for genuine crypto L2 order-book reconstruction (M10.4)."""

from __future__ import annotations

import math

import pytest

from market_data.crypto_orderbook import (
    CRYPTO_PRICE_SCALE,
    CRYPTO_SIZE_SCALE,
    CryptoOrderBook,
    CryptoOrderBookReconstructor,
    OrderBookError,
    parse_orderbook_message,
    parse_rest_snapshot,
    rfc3339_to_ns,
)


def _msg(symbol, ts, bids, asks, reset=False):
    return {"T": "o", "S": symbol, "t": ts,
            "b": [{"p": p, "s": s} for p, s in bids],
            "a": [{"p": p, "s": s} for p, s in asks],
            "r": reset}


# --- timestamp parsing -------------------------------------------------------

def test_rfc3339_nanosecond_precision_preserved():
    ns = rfc3339_to_ns("2026-12-01T00:00:00.123456789Z")
    assert ns % 1_000_000_000 == 123456789


def test_rfc3339_zulu_equals_explicit_utc_offset():
    assert rfc3339_to_ns("2026-12-01T12:34:56Z") == rfc3339_to_ns("2026-12-01T12:34:56+00:00")


def test_rfc3339_passthrough_int():
    assert rfc3339_to_ns(42) == 42


def test_rfc3339_rejects_garbage():
    with pytest.raises(OrderBookError):
        rfc3339_to_ns(None)


# --- message parsing ---------------------------------------------------------

def test_parse_reset_message():
    m = parse_orderbook_message(_msg("BTC/USD", "2026-12-01T00:00:00Z",
                                      [(100, 2)], [(101, 1)], reset=True))
    assert m.symbol == "BTC/USD"
    assert m.is_reset is True
    assert m.bids[0].price == 100 and m.bids[0].size == 2
    assert m.asks[0].price == 101


def test_parse_rejects_missing_symbol():
    with pytest.raises(OrderBookError):
        parse_orderbook_message({"T": "o", "t": "2026-12-01T00:00:00Z", "b": [], "a": []})


def test_parse_rejects_malformed_level():
    with pytest.raises(OrderBookError):
        parse_orderbook_message({"T": "o", "S": "BTC/USD",
                                 "t": "2026-12-01T00:00:00Z", "b": [{"p": 1}], "a": []})


def test_parse_rejects_negative():
    with pytest.raises(OrderBookError):
        parse_orderbook_message(_msg("BTC/USD", "2026-12-01T00:00:00Z", [(-1, 2)], []))


def test_float_price_parsed_without_binary_artifact():
    m = parse_orderbook_message(_msg("ETH/USD", "2026-12-01T00:00:00Z", [(0.1, 0.3)], []))
    # Decimal(str(0.1)) == Decimal("0.1") exactly
    assert str(m.bids[0].price) == "0.1"
    assert str(m.bids[0].size) == "0.3"


# --- reconstruction core -----------------------------------------------------

def test_snapshot_then_incremental_add_replace_remove():
    book = CryptoOrderBook("BTC/USD")
    book.apply(parse_orderbook_message(_msg(
        "BTC/USD", "2026-12-01T00:00:00Z", [(100, 2), (99, 3)], [(101, 1), (102, 2)], reset=True)))
    assert book.ready is True
    assert book.best_bid() == 100 and book.best_ask() == 101

    # incremental: replace best-bid size, remove an ask, add a new ask level
    book.apply(parse_orderbook_message(
        _msg("BTC/USD", "2026-12-01T00:00:01Z", [(100, 5)], [(101, 0), (103, 4)])))
    assert float(book.best_bid()) == 100
    bids, asks = book.top_n(10)
    assert bids[0].size == 5           # replaced absolute size
    assert book.best_ask() == 102      # 101 removed
    assert any(lvl.price == 103 for lvl in asks)  # 103 added


def test_zero_size_removes_level():
    book = CryptoOrderBook("BTC/USD")
    book.apply(parse_orderbook_message(_msg("BTC/USD", "2026-12-01T00:00:00Z",
                                            [(100, 2)], [(101, 1)], reset=True)))
    book.apply(parse_orderbook_message(_msg("BTC/USD", "2026-12-01T00:00:01Z",
                                            [(100, 0)], [])))
    assert book.best_bid() is None
    assert book.bid_level_count == 0


def test_midstream_reset_clears_book():
    book = CryptoOrderBook("BTC/USD")
    book.apply(parse_orderbook_message(_msg("BTC/USD", "2026-12-01T00:00:00Z",
                                            [(100, 2), (99, 9)], [(101, 1)], reset=True)))
    book.apply(parse_orderbook_message(_msg("BTC/USD", "2026-12-01T00:00:02Z",
                                            [(50, 1)], [(51, 1)], reset=True)))
    assert book.best_bid() == 50 and book.best_ask() == 51
    assert book.bid_level_count == 1  # 99/100 cleared by the reset
    assert book.resets == 2


def test_out_of_order_message_rejected():
    book = CryptoOrderBook("BTC/USD")
    book.apply(parse_orderbook_message(_msg("BTC/USD", "2026-12-01T00:00:05Z",
                                            [(100, 2)], [(101, 1)], reset=True)))
    with pytest.raises(OrderBookError):
        book.apply(parse_orderbook_message(_msg("BTC/USD", "2026-12-01T00:00:01Z",
                                                [(100, 3)], [])))


def test_symbol_mismatch_rejected():
    book = CryptoOrderBook("BTC/USD")
    with pytest.raises(OrderBookError):
        book.apply(parse_orderbook_message(_msg("ETH/USD", "2026-12-01T00:00:00Z",
                                                [(1, 1)], [], reset=True)))


def test_crossed_book_detected():
    book = CryptoOrderBook("BTC/USD")
    book.apply(parse_orderbook_message(_msg("BTC/USD", "2026-12-01T00:00:00Z",
                                            [(101, 1)], [(100, 1)], reset=True)))
    assert book.is_crossed() is True


# --- imbalance / microprice reference features -------------------------------

def test_imbalance_reference_math():
    book = CryptoOrderBook("BTC/USD")
    book.apply(parse_orderbook_message(_msg(
        "BTC/USD", "2026-12-01T00:00:00Z", [(100, 2), (99, 3)], [(101, 1), (102, 2)], reset=True)))
    f = book.imbalance(levels=10)
    assert f.best_bid == 100.0 and f.best_ask == 101.0
    assert f.mid == 100.5
    assert f.spread == 1.0
    assert math.isclose(f.spread_bps, 1.0 / 100.5 * 10_000, rel_tol=1e-9)
    # microprice = (bb*ask_sz + ba*bid_sz)/(bid_sz+ask_sz) = (100*1 + 101*2)/3
    assert math.isclose(f.microprice, (100 * 1 + 101 * 2) / 3, rel_tol=1e-12)
    assert f.bid_depth == 5.0 and f.ask_depth == 3.0
    assert math.isclose(f.depth_imbalance, (5 - 3) / (5 + 3), rel_tol=1e-12)
    assert f.crossed is False


def test_imbalance_empty_book_is_safe():
    book = CryptoOrderBook("BTC/USD")
    f = book.imbalance()
    assert f.best_bid is None and f.mid is None and f.depth_imbalance is None
    assert f.bid_depth == 0.0


# --- persistence projection --------------------------------------------------

def test_snapshot_rows_integer_projection():
    book = CryptoOrderBook("BTC/USD")
    book.apply(parse_orderbook_message(_msg("BTC/USD", "2026-12-01T00:00:00Z",
                                            [(100, 2)], [(101, 1)], reset=True)))
    rows = book.snapshot_rows()
    bid_row = next(r for r in rows if r["side"] == "bid")
    assert bid_row["price_ticks"] == 100 * CRYPTO_PRICE_SCALE
    assert bid_row["size_lots"] == 2 * CRYPTO_SIZE_SCALE
    assert bid_row["symbol"] == "BTC/USD"


# --- REST snapshot validation path ------------------------------------------

def test_rest_snapshot_treated_as_reset():
    entry = {"t": "2026-12-01T00:00:00Z", "b": [{"p": 100, "s": 2}], "a": [{"p": 101, "s": 1}]}
    m = parse_rest_snapshot("BTC/USD", entry)
    assert m.is_reset is True
    book = CryptoOrderBook("BTC/USD").apply(m)
    assert book.ready and book.best_bid() == 100


# --- reconstructor (multi-symbol, nonblocking) -------------------------------

def test_reconstructor_isolates_symbols():
    r = CryptoOrderBookReconstructor()
    r.apply_raw(_msg("BTC/USD", "2026-12-01T00:00:00Z", [(100, 1)], [(101, 1)], reset=True))
    r.apply_raw(_msg("ETH/USD", "2026-12-01T00:00:00Z", [(3, 1)], [(4, 1)], reset=True))
    assert r.book("BTC/USD").best_bid() == 100
    assert r.book("ETH/USD").best_bid() == 3


def test_reconstructor_counts_malformed_without_raising():
    r = CryptoOrderBookReconstructor()
    assert r.apply_raw({"T": "o", "t": "x"}) is None   # missing symbol + bad ts
    assert r.malformed == 1


def test_reconstructor_apply_many():
    r = CryptoOrderBookReconstructor()
    n = r.apply_many([
        _msg("BTC/USD", "2026-12-01T00:00:00Z", [(100, 1)], [(101, 1)], reset=True),
        _msg("BTC/USD", "2026-12-01T00:00:01Z", [(100, 2)], []),
    ])
    assert n == 2
    assert r.book("BTC/USD").top_n(1)[0][0].size == 2
