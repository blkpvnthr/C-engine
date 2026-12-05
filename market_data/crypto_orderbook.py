"""crypto_orderbook.py

Genuine cryptocurrency Level-2 order-book reconstruction (Milestone M10.4).

Alpaca's v1beta3 crypto market-data feed is the ONLY Alpaca source that provides
a real depth-of-book: the ``orderbooks`` WebSocket channel (message ``"T":"o"``)
delivers a **snapshot + incremental** stream, and the REST
``/v1beta3/crypto/{loc}/latest/orderbooks`` endpoint delivers a point-in-time
snapshot. There is **no** historical/time-ranged order-book endpoint, so a genuine
book can only be obtained by maintaining it live from the stream and persisting the
normalized events ourselves. This module implements that reconstruction.

Wire contract (verified against Alpaca docs, 2026-12-01; see
``reports/m10/preliminary/provider_capabilities.json``):

    {"T":"o","S":"BTC/USD","t":"2026-12-01T19:00:00.123456789Z",
     "b":[{"p":95000.1,"s":1.5}, ...],      # bids: price / size
     "a":[{"p":95010.2,"s":0.8}, ...],      # asks
     "r":true}                               # reset flag (optional)

Maintenance rules (DOCUMENTED):
  * ``r == true``  -> the message carries the WHOLE book; reset local state first.
  * per price level: ``s == 0`` removes the level; ``s != 0`` sets the level's
    ABSOLUTE size (add-or-replace, NOT an additive delta).
  * a reset may arrive mid-stream (server resync) and must always be honored.

Design notes:
  * This module is MARKET DATA ONLY. It has no order-entry authority. Crypto is a
    market-INTELLIGENCE input for M10 (no crypto execution).
  * Prices/sizes are parsed with ``Decimal(str(x))`` so JSON float artifacts never
    corrupt the book. Internally the book is keyed by exact ``Decimal`` prices.
  * ``*_ticks`` / ``*_lots`` integer projections (via :data:`CRYPTO_PRICE_SCALE` /
    :data:`CRYPTO_SIZE_SCALE`) are provided for persistence parity with the
    engine's integer-tick convention and for the imbalance kernels; the Decimal
    book remains the source of truth.
  * Imbalance/micro-price features computed here are the CPU REFERENCE used to
    validate GPU (``imbalance.metal``) parity on genuine observed book states.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Iterable, Mapping, Optional, Sequence

# 8-decimal precision handles both high-priced (BTC ~1e5) and micro-priced tokens,
# and fractional crypto sizes down to 1e-8 (satoshi-scale).
CRYPTO_PRICE_SCALE = 100_000_000  # 1e8
CRYPTO_SIZE_SCALE = 100_000_000   # 1e8

ORDERBOOK_SCHEMA_VERSION = "crypto-orderbook-1.0.0"


class OrderBookError(ValueError):
    """Raised when an order-book message is malformed and cannot be normalized."""


def to_decimal(value: object) -> Decimal:
    """Parse a price/size into an exact Decimal, tolerant of float/str/int.

    ``Decimal(str(x))`` avoids binary-float artifacts (e.g. 0.1 -> 0.1 exactly as
    the provider sent it), which matters because book levels are keyed by price.
    """
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError) as exc:  # pragma: no cover - defensive
        raise OrderBookError(f"invalid numeric value {value!r}") from exc


def rfc3339_to_ns(ts: object) -> int:
    """Convert an Alpaca RFC-3339 timestamp (nanosecond precision) to int ns.

    Accepts an int (already ns), or a string like ``2026-12-01T19:00:00.123456789Z``.
    Python's ``datetime`` only keeps microseconds, so nanoseconds are preserved by
    parsing the fractional-second digits directly.
    """
    if isinstance(ts, int):
        return ts
    if not isinstance(ts, str) or not ts:
        raise OrderBookError(f"invalid timestamp {ts!r}")
    s = ts.strip()
    # Split off timezone.
    if s.endswith("Z"):
        s_core, tz_offset_ns = s[:-1], 0
    else:
        # handle +HH:MM / -HH:MM offsets
        sign_pos = max(s.rfind("+"), s.rfind("-", 10))  # skip date hyphens
        if sign_pos > 0:
            off = s[sign_pos:]
            s_core = s[:sign_pos]
            hh, mm = off[1:].split(":") if ":" in off else (off[1:3], off[3:5])
            total_s = int(hh) * 3600 + int(mm) * 60
            tz_offset_ns = (1 if off[0] == "+" else -1) * total_s * 1_000_000_000
        else:
            s_core, tz_offset_ns = s, 0
    if "." in s_core:
        whole, frac = s_core.split(".", 1)
        frac_digits = (frac + "000000000")[:9]
        frac_ns = int(frac_digits)
    else:
        whole, frac_ns = s_core, 0
    dt = datetime.strptime(whole, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    base_ns = int(dt.timestamp()) * 1_000_000_000
    return base_ns + frac_ns - tz_offset_ns


@dataclass(frozen=True, slots=True)
class BookLevel:
    """One price level: exact Decimal price and absolute size."""

    price: Decimal
    size: Decimal

    def price_ticks(self, scale: int = CRYPTO_PRICE_SCALE) -> int:
        return int((self.price * scale).to_integral_value())

    def size_lots(self, scale: int = CRYPTO_SIZE_SCALE) -> int:
        return int((self.size * scale).to_integral_value())


@dataclass(frozen=True, slots=True)
class ParsedOrderBookMessage:
    """A normalized Alpaca ``T:"o"`` order-book message (or REST snapshot)."""

    symbol: str
    timestamp_ns: int
    is_reset: bool
    bids: tuple[BookLevel, ...]
    asks: tuple[BookLevel, ...]
    received_ns: int
    sequence: int = 0


@dataclass(frozen=True, slots=True)
class OrderBookImbalance:
    """CPU-reference depth features over the top-N levels of a reconstructed book.

    These are the canonical definitions the GPU ``imbalance.metal`` kernels must
    match bit-for-tolerance on genuine observed book states.
    """

    symbol: str
    timestamp_ns: int
    levels: int                      # N levels aggregated per side
    best_bid: Optional[float]
    best_ask: Optional[float]
    mid: Optional[float]
    microprice: Optional[float]      # size-weighted top-of-book fair price
    spread: Optional[float]
    spread_bps: Optional[float]
    bid_depth: float                 # sum of top-N bid sizes
    ask_depth: float                 # sum of top-N ask sizes
    depth_imbalance: Optional[float]  # (bid_depth - ask_depth)/(bid_depth + ask_depth)
    bid_levels: int
    ask_levels: int
    crossed: bool                    # best_bid >= best_ask (anomalous)

    def to_row(self) -> dict:
        return {
            "schema_version": ORDERBOOK_SCHEMA_VERSION,
            "symbol": self.symbol,
            "timestamp_ns": self.timestamp_ns,
            "levels": self.levels,
            "best_bid": self.best_bid,
            "best_ask": self.best_ask,
            "mid": self.mid,
            "microprice": self.microprice,
            "spread": self.spread,
            "spread_bps": self.spread_bps,
            "bid_depth": self.bid_depth,
            "ask_depth": self.ask_depth,
            "depth_imbalance": self.depth_imbalance,
            "bid_levels": self.bid_levels,
            "ask_levels": self.ask_levels,
            "crossed": self.crossed,
        }


def parse_orderbook_message(
    raw: Mapping[str, object], *, received_ns: Optional[int] = None
) -> ParsedOrderBookMessage:
    """Normalize one Alpaca crypto order-book message into a typed record.

    Raises :class:`OrderBookError` on a malformed message. Does not mutate state.
    """
    if not isinstance(raw, Mapping):
        raise OrderBookError("order-book message must be a mapping")
    mtype = raw.get("T")
    if mtype not in (None, "o"):
        raise OrderBookError(f"not an order-book message (T={mtype!r})")
    symbol = raw.get("S")
    if not symbol or not isinstance(symbol, str):
        raise OrderBookError("order-book message missing symbol 'S'")
    ts_ns = rfc3339_to_ns(raw.get("t"))
    recv = int(received_ns) if received_ns is not None else ts_ns

    def _levels(key: str) -> tuple[BookLevel, ...]:
        entries = raw.get(key) or []
        out: list[BookLevel] = []
        for e in entries:
            if not isinstance(e, Mapping) or "p" not in e or "s" not in e:
                raise OrderBookError(f"malformed level in {key!r}: {e!r}")
            price = to_decimal(e["p"])
            size = to_decimal(e["s"])
            if price < 0 or size < 0:
                raise OrderBookError(f"negative price/size in {key!r}: {e!r}")
            out.append(BookLevel(price=price, size=size))
        return tuple(out)

    return ParsedOrderBookMessage(
        symbol=symbol,
        timestamp_ns=ts_ns,
        is_reset=bool(raw.get("r", False)),
        bids=_levels("b"),
        asks=_levels("a"),
        received_ns=recv,
        sequence=int(raw.get("x", 0) or 0),
    )


def parse_rest_snapshot(
    symbol: str, entry: Mapping[str, object], *, received_ns: Optional[int] = None
) -> ParsedOrderBookMessage:
    """Normalize a REST ``/latest/orderbooks`` entry into a RESET message.

    The REST snapshot carries the whole book for a symbol (``{"t":..,"b":..,"a":..}``)
    with no ``T``/``r`` fields, so it is treated as a reset. Used to validate live
    WS reconstruction against an independent point-in-time snapshot.
    """
    raw = {"T": "o", "S": symbol, "t": entry.get("t"),
           "b": entry.get("b") or [], "a": entry.get("a") or [], "r": True}
    return parse_orderbook_message(raw, received_ns=received_ns)


class CryptoOrderBook:
    """A single-symbol L2 book maintained from snapshot + incremental messages.

    The book is NOT considered :attr:`ready` until a reset (snapshot) has been
    applied — deltas received before the first snapshot are applied but the book is
    flagged provisional, because Alpaca's contract is that the first message is a
    reset carrying the whole book.
    """

    __slots__ = ("symbol", "price_scale", "size_scale", "_bids", "_asks",
                 "ready", "last_timestamp_ns", "last_received_ns", "resets",
                 "updates")

    def __init__(self, symbol: str, *, price_scale: int = CRYPTO_PRICE_SCALE,
                 size_scale: int = CRYPTO_SIZE_SCALE) -> None:
        self.symbol = symbol
        self.price_scale = price_scale
        self.size_scale = size_scale
        self._bids: dict[Decimal, Decimal] = {}
        self._asks: dict[Decimal, Decimal] = {}
        self.ready = False
        self.last_timestamp_ns = 0
        self.last_received_ns = 0
        self.resets = 0
        self.updates = 0

    def apply(self, msg: ParsedOrderBookMessage) -> "CryptoOrderBook":
        """Apply a parsed message to the book (reset or incremental). Returns self."""
        if msg.symbol != self.symbol:
            raise OrderBookError(
                f"message symbol {msg.symbol!r} != book symbol {self.symbol!r}")
        # Monotonic timestamp guard (allow equal; reject strictly older).
        if msg.timestamp_ns and self.last_timestamp_ns and \
                msg.timestamp_ns < self.last_timestamp_ns:
            raise OrderBookError(
                f"out-of-order book message for {self.symbol}: "
                f"{msg.timestamp_ns} < {self.last_timestamp_ns}")
        if msg.is_reset:
            self._bids.clear()
            self._asks.clear()
            self.ready = True
            self.resets += 1
        self._apply_side(self._bids, msg.bids)
        self._apply_side(self._asks, msg.asks)
        self.last_timestamp_ns = msg.timestamp_ns or self.last_timestamp_ns
        self.last_received_ns = msg.received_ns or self.last_received_ns
        self.updates += 1
        return self

    @staticmethod
    def _apply_side(side: dict[Decimal, Decimal], levels: Sequence[BookLevel]) -> None:
        for lvl in levels:
            if lvl.size == 0:
                side.pop(lvl.price, None)       # s==0 removes the level
            else:
                side[lvl.price] = lvl.size      # s!=0 sets ABSOLUTE size

    # -- read accessors -------------------------------------------------------
    def best_bid(self) -> Optional[Decimal]:
        return max(self._bids) if self._bids else None

    def best_ask(self) -> Optional[Decimal]:
        return min(self._asks) if self._asks else None

    def mid(self) -> Optional[Decimal]:
        bb, ba = self.best_bid(), self.best_ask()
        if bb is None or ba is None:
            return None
        return (bb + ba) / 2

    def spread(self) -> Optional[Decimal]:
        bb, ba = self.best_bid(), self.best_ask()
        if bb is None or ba is None:
            return None
        return ba - bb

    def is_crossed(self) -> bool:
        bb, ba = self.best_bid(), self.best_ask()
        return bb is not None and ba is not None and bb >= ba

    def top_n(self, n: int) -> tuple[tuple[BookLevel, ...], tuple[BookLevel, ...]]:
        """Return (bids desc by price, asks asc by price), up to n levels each."""
        bids = sorted(self._bids.items(), key=lambda kv: kv[0], reverse=True)[:n]
        asks = sorted(self._asks.items(), key=lambda kv: kv[0])[:n]
        return (tuple(BookLevel(p, s) for p, s in bids),
                tuple(BookLevel(p, s) for p, s in asks))

    @property
    def bid_level_count(self) -> int:
        return len(self._bids)

    @property
    def ask_level_count(self) -> int:
        return len(self._asks)

    def imbalance(self, levels: int = 10) -> OrderBookImbalance:
        """Compute the CPU-reference depth features over the top ``levels``."""
        bids, asks = self.top_n(levels)
        bb = float(bids[0].price) if bids else None
        ba = float(asks[0].price) if asks else None
        bb_sz = float(bids[0].size) if bids else 0.0
        ba_sz = float(asks[0].size) if asks else 0.0
        bid_depth = float(sum(lvl.size for lvl in bids))
        ask_depth = float(sum(lvl.size for lvl in asks))

        mid = (bb + ba) / 2 if bb is not None and ba is not None else None
        spread = (ba - bb) if bb is not None and ba is not None else None
        spread_bps = (spread / mid * 10_000) if (spread is not None and mid) else None
        denom_top = bb_sz + ba_sz
        microprice = ((bb * ba_sz + ba * bb_sz) / denom_top
                      if bb is not None and ba is not None and denom_top > 0 else None)
        denom_depth = bid_depth + ask_depth
        depth_imb = ((bid_depth - ask_depth) / denom_depth) if denom_depth > 0 else None
        return OrderBookImbalance(
            symbol=self.symbol,
            timestamp_ns=self.last_timestamp_ns,
            levels=levels,
            best_bid=bb, best_ask=ba, mid=mid, microprice=microprice,
            spread=spread, spread_bps=spread_bps,
            bid_depth=bid_depth, ask_depth=ask_depth, depth_imbalance=depth_imb,
            bid_levels=len(bids), ask_levels=len(asks),
            crossed=self.is_crossed(),
        )

    def snapshot_rows(self) -> list[dict]:
        """Flat, integer-projected rows for Parquet/bronze persistence.

        One row per live level; prices/sizes projected to the engine's integer-tick
        convention so the persisted book can be replayed deterministically.
        """
        rows: list[dict] = []
        for side, levels in (("bid", self._bids), ("ask", self._asks)):
            for price, size in levels.items():
                rows.append({
                    "schema_version": ORDERBOOK_SCHEMA_VERSION,
                    "symbol": self.symbol,
                    "timestamp_ns": self.last_timestamp_ns,
                    "side": side,
                    "price_ticks": int((price * self.price_scale).to_integral_value()),
                    "size_lots": int((size * self.size_scale).to_integral_value()),
                    "price_scale": self.price_scale,
                    "size_scale": self.size_scale,
                })
        return rows


class CryptoOrderBookReconstructor:
    """Maintains one :class:`CryptoOrderBook` per symbol from a message stream.

    Pure/deterministic: feed it parsed or raw messages; it owns no network. The
    streaming client (M10.1/M10.2) feeds genuine WS frames here; tests feed recorded
    or synthetic sequences. Use :meth:`apply_raw` for raw Alpaca dicts.
    """

    def __init__(self, *, price_scale: int = CRYPTO_PRICE_SCALE,
                 size_scale: int = CRYPTO_SIZE_SCALE) -> None:
        self.price_scale = price_scale
        self.size_scale = size_scale
        self.books: dict[str, CryptoOrderBook] = {}
        self.malformed = 0

    def _book(self, symbol: str) -> CryptoOrderBook:
        book = self.books.get(symbol)
        if book is None:
            book = CryptoOrderBook(symbol, price_scale=self.price_scale,
                                   size_scale=self.size_scale)
            self.books[symbol] = book
        return book

    def apply(self, msg: ParsedOrderBookMessage) -> CryptoOrderBook:
        return self._book(msg.symbol).apply(msg)

    def apply_raw(self, raw: Mapping[str, object], *,
                  received_ns: Optional[int] = None) -> Optional[CryptoOrderBook]:
        """Parse+apply a raw Alpaca message. Returns the book, or None if malformed.

        Malformed messages are counted and skipped (never raise into the feed loop),
        mirroring the engine's nonblocking market-data discipline.
        """
        try:
            parsed = parse_orderbook_message(raw, received_ns=received_ns)
        except OrderBookError:
            self.malformed += 1
            return None
        return self.apply(parsed)

    def apply_many(self, raws: Iterable[Mapping[str, object]]) -> int:
        """Apply a batch of raw messages; returns the count successfully applied."""
        applied = 0
        for raw in raws:
            if self.apply_raw(raw) is not None:
                applied += 1
        return applied

    def book(self, symbol: str) -> Optional[CryptoOrderBook]:
        return self.books.get(symbol)
