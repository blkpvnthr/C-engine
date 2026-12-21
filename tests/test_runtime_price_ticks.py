"""RuntimeState.price_ticks must never return a corrupted mark from a degenerate quote.

Live incident (account02): a one-sided quote (bid=0) made ``bid + (ask-bid)//2`` collapse to
``ask/2`` — a ~half-price mark. A freshly-filled position therefore looked 15-29% underwater, and
the protective-exit force-liquidated it: buy -> fake loss -> sell churn on real money. The mark must
come from a two-sided, non-crossed quote; otherwise fall back to the last trade price; and only raise
(so every consumer skips / uses cost basis) when no sane price exists.
"""
from __future__ import annotations

import pytest

from market_data.alpaca_stream import QuoteEvent, TradeEvent
from native_adapters import RuntimeState


def _quote(sym, bid, ask, ns=10):
    return QuoteEvent(symbol=sym, timestamp_ns=ns, bid_price_ticks=bid, bid_size=100,
                      bid_exchange="V", ask_price_ticks=ask, ask_size=100, ask_exchange="V",
                      conditions=(), tape="C", sequence=1, received_ns=ns)


def _trade(sym, px, ns=10):
    return TradeEvent(symbol=sym, timestamp_ns=ns, trade_id=1, exchange="V", price_ticks=px,
                      size=10, conditions=(), tape="C", sequence=1, received_ns=ns)


def test_two_sided_quote_returns_mid():
    st = RuntimeState()
    st.on_market_event(_quote("XLU", 819_900, 820_100))   # $81.99 / $82.01
    assert st.price_ticks("XLU") == 820_000                # unchanged: the mid


def test_one_sided_zero_bid_falls_back_to_trade_not_half_price():
    # bid=0 would make the old mid = ask//2 = 410050 (~half). With a last trade present we must use
    # the real trade price, never the half-price mark that caused the churn.
    st = RuntimeState()
    st.on_market_event(_quote("XLU", 0, 820_100))
    st.on_market_event(_trade("XLU", 820_000))
    assert st.price_ticks("XLU") == 820_000


def test_one_sided_zero_bid_without_trade_raises():
    st = RuntimeState()
    st.on_market_event(_quote("XLU", 0, 820_100))
    with pytest.raises(RuntimeError, match="authoritative quote unavailable"):
        st.price_ticks("XLU")


def test_zero_ask_falls_back_to_trade():
    st = RuntimeState()
    st.on_market_event(_quote("XLP", 874_000, 0))
    st.on_market_event(_trade("XLP", 874_000))
    assert st.price_ticks("XLP") == 874_000


def test_crossed_quote_falls_back_to_trade():
    # ask < bid (crossed/locked anomaly) is not a usable price -> use the trade.
    st = RuntimeState()
    st.on_market_event(_quote("SOXX", 250_000, 240_000))
    st.on_market_event(_trade("SOXX", 249_000))
    assert st.price_ticks("SOXX") == 249_000


def test_no_quote_uses_trade():
    st = RuntimeState()
    st.on_market_event(_trade("QQQ", 5_000_000))
    assert st.price_ticks("QQQ") == 5_000_000


def test_no_quote_no_trade_raises():
    st = RuntimeState()
    with pytest.raises(RuntimeError, match="authoritative quote unavailable"):
        st.price_ticks("NONE")


def test_degenerate_quote_and_nonpositive_trade_raises():
    # A one-sided quote AND a non-positive trade price leave no sane mark -> raise (consumers skip).
    st = RuntimeState()
    st.on_market_event(_quote("XLU", 0, 820_100))
    st.on_market_event(_trade("XLU", 0))
    with pytest.raises(RuntimeError, match="authoritative quote unavailable"):
        st.price_ticks("XLU")
