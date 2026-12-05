"""crypto_stream.py

Continuous 24/7 cryptocurrency market-data client (Milestone M10.2).

Connects to Alpaca's v1beta3 crypto WebSocket
(``wss://stream.data.alpaca.markets/v1beta3/crypto/{loc}``) and normalizes the
``trades`` / ``quotes`` / ``bars`` / ``dailyBars`` / ``updatedBars`` / ``orderbooks``
channels into typed events, feeding the genuine L2 book reconstructor
(:mod:`market_data.crypto_orderbook`).

Design:
  * MARKET DATA ONLY. Crypto is an INTELLIGENCE input for M10 (no crypto execution).
  * A single connection carries ALL crypto symbols (Alpaca limits connections to 1
    per endpoint; the crypto endpoint is distinct from the equity SIP/IEX endpoint,
    so an equity stream and this crypto stream can coexist — to be confirmed in the
    coordinated live-connectivity window; see provider_capabilities.json).
  * The deterministic core — :func:`parse_crypto_message`, :func:`build_crypto_subscribe`,
    and :class:`CryptoStreamRouter` — is fully unit-testable without a socket. The
    async :class:`CryptoMarketDataStream` reuses the equity stream's resilient
    connect/auth/subscribe/backoff discipline; its LIVE connectivity is verified only
    in an explicitly-coordinated window (a competing connection must never disrupt the
    running engine).
  * Prices/sizes are projected to the engine's integer convention via the crypto
    scales (:data:`CRYPTO_PRICE_SCALE` / :data:`CRYPTO_SIZE_SCALE`); crypto sizes are
    fractional, so size is carried as integer *lots* at 1e8 precision.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional, Sequence

from .crypto_orderbook import (
    CRYPTO_PRICE_SCALE,
    CRYPTO_SIZE_SCALE,
    CryptoOrderBook,
    CryptoOrderBookReconstructor,
    ParsedOrderBookMessage,
    parse_orderbook_message,
    rfc3339_to_ns,
    to_decimal,
)

LOGGER = logging.getLogger("crypto_market_data_stream")

CRYPTO_WS_BASE = "wss://stream.data.alpaca.markets/v1beta3/crypto"
CRYPTO_WS_SANDBOX_BASE = "wss://stream.data.sandbox.alpaca.markets/v1beta3/crypto"
DEFAULT_LOC = "us"

DEFAULT_BACKOFF_INITIAL = 0.5
DEFAULT_BACKOFF_MAX = 30.0


def crypto_ws_url(loc: str = DEFAULT_LOC, *, sandbox: bool = False) -> str:
    base = CRYPTO_WS_SANDBOX_BASE if sandbox else CRYPTO_WS_BASE
    return f"{base}/{loc}"


def _to_ticks(value: object, scale: int) -> int:
    return int((to_decimal(value) * scale).to_integral_value())


class CryptoStreamError(RuntimeError):
    pass


class CryptoConnectionLimitError(CryptoStreamError):
    """Raised on Alpaca error code 406 ('connection limit exceeded')."""


# =============================================================================
# NORMALIZED CRYPTO EVENTS
# =============================================================================


@dataclass(frozen=True, slots=True)
class CryptoTradeEvent:
    symbol: str
    timestamp_ns: int
    trade_id: int
    price_ticks: int
    size_lots: int
    taker_side: str              # "B" (buy) / "S" (sell) / "" (unknown)
    received_ns: int

    @property
    def price(self) -> float:
        return self.price_ticks / CRYPTO_PRICE_SCALE

    @property
    def size(self) -> float:
        return self.size_lots / CRYPTO_SIZE_SCALE


@dataclass(frozen=True, slots=True)
class CryptoQuoteEvent:
    symbol: str
    timestamp_ns: int
    bid_price_ticks: int
    bid_size_lots: int
    ask_price_ticks: int
    ask_size_lots: int
    received_ns: int


@dataclass(frozen=True, slots=True)
class CryptoBarEvent:
    symbol: str
    timestamp_ns: int
    open_ticks: int
    high_ticks: int
    low_ticks: int
    close_ticks: int
    volume_lots: int
    trade_count: int
    vwap_ticks: Optional[int]
    bar_type: str                # "minute" / "daily" / "updated"
    received_ns: int


@dataclass(frozen=True, slots=True)
class CryptoControlMessage:
    kind: str                    # "success" / "subscription" / "error"
    code: Optional[int]
    message: str
    payload: dict


CryptoTradeHandler = Callable[[CryptoTradeEvent], Optional[Awaitable[None]]]
CryptoQuoteHandler = Callable[[CryptoQuoteEvent], Optional[Awaitable[None]]]
CryptoBarHandler = Callable[[CryptoBarEvent], Optional[Awaitable[None]]]
CryptoBookHandler = Callable[[CryptoOrderBook, ParsedOrderBookMessage],
                             Optional[Awaitable[None]]]
CryptoControlHandler = Callable[[CryptoControlMessage], Optional[Awaitable[None]]]


_BAR_TYPE = {"b": "minute", "d": "daily", "u": "updated"}


# =============================================================================
# DETERMINISTIC PARSE / SUBSCRIBE
# =============================================================================


def build_crypto_subscribe(
    symbols: Sequence[str],
    *,
    trades: bool = True,
    quotes: bool = True,
    bars: bool = True,
    orderbooks: bool = True,
    action: str = "subscribe",
) -> dict:
    """Build an Alpaca crypto subscribe/unsubscribe message for all symbols."""
    syms = [s.strip().upper() for s in symbols if s and s.strip()]
    if not syms:
        raise ValueError("at least one crypto symbol is required")
    if not (trades or quotes or bars or orderbooks):
        raise ValueError("at least one channel must be enabled")
    msg: dict = {"action": action}
    if trades:
        msg["trades"] = list(syms)
    if quotes:
        msg["quotes"] = list(syms)
    if bars:
        msg["bars"] = list(syms)
    if orderbooks:
        msg["orderbooks"] = list(syms)
    return msg


def parse_crypto_message(raw: dict, *, received_ns: Optional[int] = None) -> object:
    """Normalize ONE Alpaca crypto message object into a typed record.

    Returns a CryptoTradeEvent / CryptoQuoteEvent / CryptoBarEvent /
    ParsedOrderBookMessage / CryptoControlMessage. Raises nothing for unknown types
    (returns a CryptoControlMessage of kind 'unknown') so the feed loop never breaks.
    """
    mtype = raw.get("T")
    if mtype == "t":
        return CryptoTradeEvent(
            symbol=raw["S"],
            timestamp_ns=rfc3339_to_ns(raw["t"]),
            trade_id=int(raw.get("i", 0) or 0),
            price_ticks=_to_ticks(raw["p"], CRYPTO_PRICE_SCALE),
            size_lots=_to_ticks(raw["s"], CRYPTO_SIZE_SCALE),
            taker_side=str(raw.get("tks", "") or ""),
            received_ns=int(received_ns) if received_ns is not None else rfc3339_to_ns(raw["t"]),
        )
    if mtype == "q":
        ts = rfc3339_to_ns(raw["t"])
        return CryptoQuoteEvent(
            symbol=raw["S"],
            timestamp_ns=ts,
            bid_price_ticks=_to_ticks(raw["bp"], CRYPTO_PRICE_SCALE),
            bid_size_lots=_to_ticks(raw["bs"], CRYPTO_SIZE_SCALE),
            ask_price_ticks=_to_ticks(raw["ap"], CRYPTO_PRICE_SCALE),
            ask_size_lots=_to_ticks(raw["as"], CRYPTO_SIZE_SCALE),
            received_ns=int(received_ns) if received_ns is not None else ts,
        )
    if mtype in _BAR_TYPE:
        ts = rfc3339_to_ns(raw["t"])
        vwap = raw.get("vw")
        return CryptoBarEvent(
            symbol=raw["S"],
            timestamp_ns=ts,
            open_ticks=_to_ticks(raw["o"], CRYPTO_PRICE_SCALE),
            high_ticks=_to_ticks(raw["h"], CRYPTO_PRICE_SCALE),
            low_ticks=_to_ticks(raw["l"], CRYPTO_PRICE_SCALE),
            close_ticks=_to_ticks(raw["c"], CRYPTO_PRICE_SCALE),
            volume_lots=_to_ticks(raw.get("v", 0), CRYPTO_SIZE_SCALE),
            trade_count=int(raw.get("n", 0) or 0),
            vwap_ticks=_to_ticks(vwap, CRYPTO_PRICE_SCALE) if vwap is not None else None,
            bar_type=_BAR_TYPE[mtype],
            received_ns=int(received_ns) if received_ns is not None else ts,
        )
    if mtype == "o":
        return parse_orderbook_message(raw, received_ns=received_ns)
    if mtype in ("success", "subscription", "error"):
        return CryptoControlMessage(
            kind=mtype,
            code=int(raw["code"]) if "code" in raw else None,
            message=str(raw.get("msg", "")),
            payload=dict(raw),
        )
    return CryptoControlMessage(kind="unknown", code=None, message=str(mtype), payload=dict(raw))


# =============================================================================
# ROUTER (deterministic, feeds the reconstructor)
# =============================================================================


class CryptoStreamRouter:
    """Routes parsed crypto messages to typed handlers and maintains the L2 books.

    Pure/deterministic and nonblocking by policy (a handler exception is swallowed so
    one bad consumer cannot break the feed). Order-book messages are applied to an
    owned :class:`CryptoOrderBookReconstructor` before the book handler fires.
    """

    def __init__(
        self,
        *,
        on_trade: Optional[CryptoTradeHandler] = None,
        on_quote: Optional[CryptoQuoteHandler] = None,
        on_bar: Optional[CryptoBarHandler] = None,
        on_orderbook: Optional[CryptoBookHandler] = None,
        on_control: Optional[CryptoControlHandler] = None,
        reconstructor: Optional[CryptoOrderBookReconstructor] = None,
    ) -> None:
        self._on_trade = on_trade
        self._on_quote = on_quote
        self._on_bar = on_bar
        self._on_orderbook = on_orderbook
        self._on_control = on_control
        self.books = reconstructor or CryptoOrderBookReconstructor()
        self.trades = 0
        self.quotes = 0
        self.bars = 0
        self.orderbook_updates = 0
        self.controls = 0
        self.errors = 0

    async def dispatch(self, raw: dict, *, received_ns: Optional[int] = None) -> object:
        parsed = parse_crypto_message(raw, received_ns=received_ns)
        if isinstance(parsed, CryptoTradeEvent):
            self.trades += 1
            await self._fire(self._on_trade, parsed)
        elif isinstance(parsed, CryptoQuoteEvent):
            self.quotes += 1
            await self._fire(self._on_quote, parsed)
        elif isinstance(parsed, CryptoBarEvent):
            self.bars += 1
            await self._fire(self._on_bar, parsed)
        elif isinstance(parsed, ParsedOrderBookMessage):
            self.orderbook_updates += 1
            book = self.books.apply(parsed)
            if self._on_orderbook is not None:
                await self._fire_book(book, parsed)
        elif isinstance(parsed, CryptoControlMessage):
            self.controls += 1
            if parsed.kind == "error":
                self.errors += 1
                if parsed.code == 406:
                    raise CryptoConnectionLimitError(parsed.message or "connection limit exceeded")
            await self._fire(self._on_control, parsed)
        return parsed

    async def dispatch_batch(self, raws: list, *, received_ns: Optional[int] = None) -> int:
        n = 0
        for raw in raws:
            if isinstance(raw, dict):
                await self.dispatch(raw, received_ns=received_ns)
                n += 1
        return n

    async def feed_json(self, text: str, *, received_ns: Optional[int] = None) -> int:
        """Parse a raw WS text frame (a JSON array of messages) and dispatch each."""
        data = json.loads(text)
        if isinstance(data, dict):
            data = [data]
        return await self.dispatch_batch(data, received_ns=received_ns)

    async def _fire(self, handler, event) -> None:
        if handler is None:
            return
        try:
            res = handler(event)
            if res is not None and hasattr(res, "__await__"):
                await res
        except Exception:  # noqa: BLE001 - a consumer must never break the feed
            LOGGER.exception("crypto handler error")

    async def _fire_book(self, book: CryptoOrderBook, msg: ParsedOrderBookMessage) -> None:
        try:
            res = self._on_orderbook(book, msg)
            if res is not None and hasattr(res, "__await__"):
                await res
        except Exception:  # noqa: BLE001
            LOGGER.exception("crypto orderbook handler error")


# =============================================================================
# ASYNC CLIENT (connect/auth/subscribe/backoff) — live-verified only in a
# coordinated window; the deterministic core above is exercised by unit tests.
# =============================================================================


class CryptoMarketDataStream:
    """Resilient single-connection Alpaca crypto consumer feeding a router.

    Credentials come from ``APCA_API_KEY_ID`` / ``APCA_API_SECRET_KEY`` and are never
    logged. No broker/order surface. This class owns the network lifecycle; all
    message normalization is delegated to :class:`CryptoStreamRouter`.
    """

    def __init__(
        self,
        symbols: Sequence[str],
        *,
        router: CryptoStreamRouter,
        loc: str = DEFAULT_LOC,
        sandbox: bool = False,
        url: Optional[str] = None,
        trades: bool = True,
        quotes: bool = True,
        bars: bool = True,
        orderbooks: bool = True,
        backoff_initial: float = DEFAULT_BACKOFF_INITIAL,
        backoff_max: float = DEFAULT_BACKOFF_MAX,
    ) -> None:
        if not symbols:
            raise ValueError("at least one crypto symbol is required")
        self._symbols = tuple(s.strip().upper() for s in symbols)
        self._router = router
        self._url = url or crypto_ws_url(loc, sandbox=sandbox)
        self._channels = {"trades": trades, "quotes": quotes,
                          "bars": bars, "orderbooks": orderbooks}
        self._backoff_initial = backoff_initial
        self._backoff_max = backoff_max
        self.connected = False
        self.authenticated = False
        self.subscribed = False
        self.reconnects = 0

    @property
    def url(self) -> str:
        return self._url

    def subscribe_message(self) -> dict:
        return build_crypto_subscribe(self._symbols, **self._channels)

    async def _handle_text(self, text: str) -> None:
        """Dispatch one raw WS text frame through the router (the tested seam)."""
        await self._router.feed_json(text)

    async def run_forever(self, stop: asyncio.Event) -> None:  # pragma: no cover - network
        """Connect, authenticate, subscribe, and consume until ``stop`` is set.

        Live network path. Reuses the equity stream's backoff discipline. Not exercised
        by unit tests (no live socket); verified only in a coordinated connectivity
        window so it never competes with the running engine's connection.
        """
        import websockets  # local import keeps the module importable without a socket

        key = os.environ.get("APCA_API_KEY_ID", "")
        secret = os.environ.get("APCA_API_SECRET_KEY", "")
        if not key or not secret:
            raise CryptoStreamError("missing APCA_API_KEY_ID / APCA_API_SECRET_KEY")
        backoff = self._backoff_initial
        while not stop.is_set():
            try:
                async with websockets.connect(self._url, ping_interval=20) as ws:
                    self.connected = True
                    await ws.send(json.dumps({"action": "auth", "key": key, "secret": secret}))
                    await ws.send(json.dumps(self.subscribe_message()))
                    self.authenticated = True
                    self.subscribed = True
                    backoff = self._backoff_initial
                    async for message in ws:
                        if stop.is_set():
                            break
                        await self._handle_text(message)
            except CryptoConnectionLimitError:
                raise  # a 406 is not retryable blind — surface it (engine owns the slot)
            except Exception:  # noqa: BLE001 - resilient reconnect
                self.connected = self.authenticated = self.subscribed = False
                self.reconnects += 1
                LOGGER.warning("crypto stream reconnecting (attempt %d)", self.reconnects)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(self._backoff_max, backoff * 2)
