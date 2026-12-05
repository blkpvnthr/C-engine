"""Tests for multi-asset market-state primitives (M10.3)."""

from __future__ import annotations

import pytest

from market_data.multi_asset import (
    CRYPTO_PRICE_SCALE,
    EQUITY_PRICE_SCALE,
    AssetClass,
    InstrumentId,
    normalize_crypto_pair,
)


def test_asset_class_numeric_semantics():
    assert AssetClass.US_EQUITY.price_scale == EQUITY_PRICE_SCALE
    assert AssetClass.CRYPTO.price_scale == CRYPTO_PRICE_SCALE
    assert AssetClass.CRYPTO.sizes_are_fractional is True
    assert AssetClass.US_EQUITY.sizes_are_fractional is False
    assert AssetClass.CRYPTO.is_24_7 is True
    assert AssetClass.US_EQUITY.is_24_7 is False


def test_equity_instrument():
    eq = InstrumentId.equity("aapl")
    assert eq.symbol == "AAPL"
    assert eq.is_equity and not eq.is_crypto
    assert eq.canonical == "us_equity:AAPL"
    assert str(eq) == "AAPL"          # backward-compatible bare symbol_id
    assert eq.base is None and eq.quote is None


def test_crypto_instrument():
    c = InstrumentId.crypto("btc/usd")
    assert c.symbol == "BTC/USD"
    assert c.is_crypto
    assert c.canonical == "crypto:BTC/USD"
    assert str(c) == "BTC/USD"
    assert c.base == "BTC" and c.quote == "USD"


def test_parse_bare_symbol_infers_asset_class():
    assert InstrumentId.parse("AAPL").is_equity
    assert InstrumentId.parse("BTC/USD").is_crypto


def test_parse_namespaced():
    assert InstrumentId.parse("crypto:ETH/USD").canonical == "crypto:ETH/USD"
    assert InstrumentId.parse("us_equity:MSFT").canonical == "us_equity:MSFT"


def test_normalize_concatenated_crypto_pair():
    assert normalize_crypto_pair("BTCUSD") == "BTC/USD"
    assert normalize_crypto_pair("ETHUSDT") == "ETH/USDT"
    assert normalize_crypto_pair("sol/usdc") == "SOL/USDC"


def test_crypto_rejects_unsupported_quote():
    with pytest.raises(ValueError):
        InstrumentId.crypto("BTC/EUR")


def test_equity_rejects_slash_and_bad_chars():
    with pytest.raises(ValueError):
        InstrumentId.equity("BTC/USD")
    with pytest.raises(ValueError):
        InstrumentId.equity("A@PL")


def test_instrument_id_hashable_and_distinguishes_asset_class():
    s = {InstrumentId.equity("BTC"), InstrumentId.crypto("BTC/USD")}
    assert len(s) == 2   # equity 'BTC' and crypto 'BTC/USD' are distinct instruments
