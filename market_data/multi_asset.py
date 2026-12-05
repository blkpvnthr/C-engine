"""multi_asset.py

Multi-asset market-state primitives (Milestone M10.3).

Extends the engine's market-data vocabulary from single-asset-class (US equity)
to also carry cryptocurrency observations, WITHOUT introducing a second event bus
or a parallel engine. This module provides the shared, asset-class-aware
identifiers and numeric semantics that the normalized event contracts and the
lakehouse rows build on:

  * :class:`AssetClass` — the taxonomy the normalized bus now carries.
  * :class:`InstrumentId` — a canonical, hashable identifier that disambiguates an
    equity ticker (``AAPL``) from a crypto pair (``BTC/USD``) while still printing
    as a plain string for backward-compatible ``symbol_id`` consumers.
  * Numeric semantics — equities use integer ``*_ticks`` at
    :data:`EQUITY_PRICE_SCALE`; crypto needs a wider price scale and FRACTIONAL
    sizes (re-exported from :mod:`market_data.crypto_orderbook`).

Crypto is a market-INTELLIGENCE input for M10 (no crypto execution).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

from .crypto_orderbook import CRYPTO_PRICE_SCALE, CRYPTO_SIZE_SCALE

# Equity integer-tick scale (matches alpaca_stream.DEFAULT_PRICE_SCALE).
EQUITY_PRICE_SCALE = 10_000

# Crypto quote currencies Alpaca supports (US). BASE/QUOTE notation.
CRYPTO_QUOTE_CURRENCIES = frozenset({"USD", "USDT", "USDC", "BTC"})


class AssetClass(str, Enum):
    """Asset classes the normalized market-data bus carries after M10."""

    US_EQUITY = "us_equity"
    CRYPTO = "crypto"

    @property
    def sizes_are_fractional(self) -> bool:
        """Crypto sizes are fractional (e.g. 0.0001 BTC); equity sizes are whole shares."""
        return self is AssetClass.CRYPTO

    @property
    def price_scale(self) -> int:
        return CRYPTO_PRICE_SCALE if self is AssetClass.CRYPTO else EQUITY_PRICE_SCALE

    @property
    def size_scale(self) -> int:
        return CRYPTO_SIZE_SCALE if self is AssetClass.CRYPTO else 1

    @property
    def is_24_7(self) -> bool:
        """Crypto trades/streams 24/7; equities follow the exchange calendar."""
        return self is AssetClass.CRYPTO


@dataclass(frozen=True, slots=True)
class InstrumentId:
    """Canonical, hashable instrument identifier.

    ``str(InstrumentId)`` returns the bare symbol so existing ``symbol_id``
    consumers keep working. ``.canonical`` is the namespaced form
    (``us_equity:AAPL`` / ``crypto:BTC/USD``) that is globally unambiguous across
    asset classes.
    """

    symbol: str
    asset_class: AssetClass

    def __post_init__(self) -> None:
        if not self.symbol:
            raise ValueError("instrument symbol is required")
        if self.asset_class is AssetClass.CRYPTO:
            _validate_crypto_pair(self.symbol)
        else:
            _validate_equity_symbol(self.symbol)

    @classmethod
    def equity(cls, symbol: str) -> "InstrumentId":
        return cls(symbol=symbol.strip().upper(), asset_class=AssetClass.US_EQUITY)

    @classmethod
    def crypto(cls, pair: str) -> "InstrumentId":
        return cls(symbol=normalize_crypto_pair(pair), asset_class=AssetClass.CRYPTO)

    @classmethod
    def parse(cls, canonical: str) -> "InstrumentId":
        """Parse a namespaced ``asset_class:symbol`` id, or infer from a bare symbol.

        A bare symbol containing ``/`` is treated as a crypto pair; otherwise as an
        equity ticker (backward compatible with legacy bare ``symbol_id`` strings).
        """
        text = canonical.strip()
        if ":" in text and not text.split(":", 1)[1].startswith("/"):
            prefix, sym = text.split(":", 1)
            ac = AssetClass(prefix)
            return cls.crypto(sym) if ac is AssetClass.CRYPTO else cls.equity(sym)
        if "/" in text:
            return cls.crypto(text)
        return cls.equity(text)

    @property
    def canonical(self) -> str:
        return f"{self.asset_class.value}:{self.symbol}"

    @property
    def is_crypto(self) -> bool:
        return self.asset_class is AssetClass.CRYPTO

    @property
    def is_equity(self) -> bool:
        return self.asset_class is AssetClass.US_EQUITY

    @property
    def base(self) -> Optional[str]:
        return self.symbol.split("/", 1)[0] if self.is_crypto else None

    @property
    def quote(self) -> Optional[str]:
        return self.symbol.split("/", 1)[1] if self.is_crypto else None

    def __str__(self) -> str:  # backward-compatible with bare symbol_id
        return self.symbol


def normalize_crypto_pair(pair: str) -> str:
    """Normalize a crypto pair to canonical ``BASE/QUOTE`` upper-case form.

    Accepts the slash form (``btc/usd``) or the legacy concatenated form
    (``BTCUSD``) when the quote currency is unambiguous.
    """
    p = pair.strip().upper()
    if "/" in p:
        _validate_crypto_pair(p)
        return p
    # legacy concatenated form: split on a known quote suffix (longest first)
    for q in sorted(CRYPTO_QUOTE_CURRENCIES, key=len, reverse=True):
        if p.endswith(q) and len(p) > len(q):
            candidate = f"{p[: -len(q)]}/{q}"
            _validate_crypto_pair(candidate)
            return candidate
    raise ValueError(f"cannot normalize crypto pair {pair!r}")


def _validate_crypto_pair(pair: str) -> None:
    if "/" not in pair:
        raise ValueError(f"crypto pair must be BASE/QUOTE: {pair!r}")
    base, quote = pair.split("/", 1)
    if not base or not base.isalnum():
        raise ValueError(f"invalid crypto base {base!r} in {pair!r}")
    if quote not in CRYPTO_QUOTE_CURRENCIES:
        raise ValueError(
            f"unsupported crypto quote {quote!r}; expected one of "
            f"{sorted(CRYPTO_QUOTE_CURRENCIES)}")


def _validate_equity_symbol(symbol: str) -> None:
    if "/" in symbol:
        raise ValueError(f"equity symbol must not contain '/': {symbol!r}")
    if not (1 <= len(symbol) <= 12):
        raise ValueError(f"equity symbol length out of range: {symbol!r}")
    for ch in symbol:
        if not (ch.isalnum() or ch in ".-"):
            raise ValueError(f"invalid character in equity symbol {symbol!r}")
