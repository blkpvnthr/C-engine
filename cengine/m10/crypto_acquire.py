"""Genuine cryptocurrency historical acquisition via Alpaca REST (M10.6/10.7/10.9).

Alpaca's historical crypto endpoints are FREE and require no authentication, and REST
calls consume NO WebSocket connection slot — so acquisition here does not compete with
the live engine's market-data connection and needs no additional expenditure.

What is acquired: bars / trades / quotes (OHLCV + microstructure-adjacent). What is
NOT and MUST NOT be: historical L2 order-book depth — Alpaca exposes none, and depth
must never be fabricated from OHLCV/trades/top-of-book. Genuine L2 is collected
prospectively from the live stream (see market_data.crypto_orderbook).

Every row is tagged with provenance ``HISTORICAL_CRYPTO_REPLAY`` (never GENUINE_LIVE):
crypto is an intelligence-only input and can never back a profitability claim.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from typing import Callable, Iterable, Optional

from cengine.decision_events import EvidenceProvenance
from market_data.crypto_orderbook import (
    CRYPTO_PRICE_SCALE,
    CRYPTO_SIZE_SCALE,
    rfc3339_to_ns,
    to_decimal,
)

CRYPTO_REST_BASE = "https://data.alpaca.markets/v1beta3/crypto/us"
CRYPTO_BARS_SCHEMA_VERSION = "m10-crypto-bars-1.0.0"
MAX_LIMIT = 10_000

# Injectable HTTP fetcher: (url) -> parsed JSON dict. Overridden in tests (no network).
Fetcher = Callable[[str], dict]


def default_http_fetcher(url: str, *, timeout: float = 30.0, max_retries: int = 6,
                         backoff: float = 1.0) -> dict:
    """Stdlib GET returning parsed JSON, with 429/5xx backoff (honors Retry-After).

    No auth (crypto historical is free). Retries are bounded; a genuine persistent
    rate-limit surfaces after ``max_retries`` so it is never silently swallowed.
    """
    attempt = 0
    while True:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed host
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            retryable = exc.code in (429, 500, 502, 503, 504)
            if not retryable or attempt >= max_retries:
                raise
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            delay = (float(retry_after) if retry_after and retry_after.isdigit()
                     else backoff * (2 ** attempt))
            time.sleep(min(delay, 60.0))
            attempt += 1


def _price_ticks(value: object) -> int:
    return int((to_decimal(value) * CRYPTO_PRICE_SCALE).to_integral_value())


def _size_lots(value: object) -> int:
    return int((to_decimal(value) * CRYPTO_SIZE_SCALE).to_integral_value())


@dataclass(frozen=True, slots=True)
class CryptoBarRow:
    symbol: str
    timeframe: str
    event_timestamp_ns: int
    open_ticks: int
    high_ticks: int
    low_ticks: int
    close_ticks: int
    volume_lots: int
    trade_count: int
    vwap_ticks: Optional[int]
    price_scale: int
    size_scale: int
    provenance: str
    schema_version: str = CRYPTO_BARS_SCHEMA_VERSION

    def to_dict(self) -> dict:
        return asdict(self)


def build_bars_url(symbol: str, timeframe: str, *, start: str, end: Optional[str] = None,
                   limit: int = MAX_LIMIT, page_token: Optional[str] = None) -> str:
    params = {"symbols": symbol, "timeframe": timeframe, "start": start,
              "limit": min(int(limit), MAX_LIMIT)}
    if end:
        params["end"] = end
    if page_token:
        params["page_token"] = page_token
    return f"{CRYPTO_REST_BASE}/bars?{urllib.parse.urlencode(params)}"


def parse_bars(symbol: str, timeframe: str, payload: dict) -> list[CryptoBarRow]:
    """Normalize one Alpaca bars payload (``{"bars":{sym:[...]}}``) into typed rows."""
    out: list[CryptoBarRow] = []
    for bar in (payload.get("bars") or {}).get(symbol, []) or []:
        vw = bar.get("vw")
        out.append(CryptoBarRow(
            symbol=symbol,
            timeframe=timeframe,
            event_timestamp_ns=rfc3339_to_ns(bar["t"]),
            open_ticks=_price_ticks(bar["o"]),
            high_ticks=_price_ticks(bar["h"]),
            low_ticks=_price_ticks(bar["l"]),
            close_ticks=_price_ticks(bar["c"]),
            volume_lots=_size_lots(bar.get("v", 0)),
            trade_count=int(bar.get("n", 0) or 0),
            vwap_ticks=_price_ticks(vw) if vw is not None else None,
            price_scale=CRYPTO_PRICE_SCALE,
            size_scale=CRYPTO_SIZE_SCALE,
            provenance=EvidenceProvenance.HISTORICAL_CRYPTO_REPLAY.value,
        ))
    return out


def fetch_bars(symbol: str, timeframe: str, *, start: str, end: Optional[str] = None,
               fetcher: Fetcher = default_http_fetcher, limit: int = MAX_LIMIT,
               max_pages: int = 10_000, pause_s: float = 0.0) -> list[CryptoBarRow]:
    """Acquire ALL bars for a symbol/timeframe/range, following pagination.

    ``fetcher`` is injectable so pagination logic is unit-tested without any network.
    ``pause_s`` throttles inter-page requests to stay under the provider rate limit.
    """
    rows: list[CryptoBarRow] = []
    token: Optional[str] = None
    pages = 0
    while pages < max_pages:
        url = build_bars_url(symbol, timeframe, start=start, end=end,
                             limit=limit, page_token=token)
        payload = fetcher(url)
        rows.extend(parse_bars(symbol, timeframe, payload))
        token = payload.get("next_page_token")
        pages += 1
        if not token:
            break
        if pause_s:
            time.sleep(pause_s)
    return rows


def write_bars_parquet(rows: Iterable[CryptoBarRow], out_dir: str, symbol: str,
                       timeframe: str) -> Optional[str]:
    """Write bar rows to an M10-namespaced parquet (gitignored). Returns the path."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows = list(rows)
    if not rows:
        return None
    safe = symbol.replace("/", "-")
    dest = os.path.join(out_dir, f"symbol={safe}", f"timeframe={timeframe}")
    os.makedirs(dest, exist_ok=True)
    table = pa.Table.from_pylist([r.to_dict() for r in rows])
    path = os.path.join(dest, "part-0000.parquet")
    tmp = path + ".tmp"
    pq.write_table(table, tmp, compression="zstd")
    os.replace(tmp, path)
    return path
