"""Normalized market-data provenance contract (Stage 6e; addendum §I future-proofing).

A single account-NEUTRAL value object that travels with (or alongside) every normalized
market observation so provenance survives normalization, aggregation, persistence,
replay and strategy evaluation. It deliberately carries NO account identity: market data
is account-neutral; account-specific strategy/risk/order/execution records are stamped
with the verified CONSUMING account id separately (the DuckDB schema's ``account_key``),
and the two must never be conflated (directive §6e).

Additive and decoupled — it does not mutate the live event dataclasses in
``market_data.alpaca_stream`` (so account01's event path is unchanged); the market-data
runtime attaches it at ingest/aggregation and persistence/replay preserve it.

International future-proofing (addendum §I — US-only for M10 execution, but the contract
must not preclude future international equities): optional ``mic`` (ISO-10383 MIC),
``currency`` (ISO-4217), and exact integer ``price_ticks``/``price_scale`` so exact
decimal values are preserved rather than lossy floats.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class EventOrigin(str, Enum):
    STREAMING = "streaming"      # live websocket
    HISTORICAL = "historical"    # REST historical / backfill
    REPLAY = "replay"            # deterministic replay of an archive


class DataQuality(str, Enum):
    REALTIME_EXECUTABLE = "realtime_executable"
    DELAYED = "delayed"
    INDICATIVE = "indicative"
    DERIVED = "derived"
    HISTORICAL = "historical"


class AggregationStatus(str, Enum):
    NATIVE = "native"                       # provider-native bar/event
    LOCALLY_AGGREGATED = "locally_aggregated"  # built from trades (trade_aggregation)
    INCOMPLETE = "incomplete"
    FINALIZED = "finalized"
    CORRECTED = "corrected"
    NOT_APPLICABLE = "not_applicable"       # e.g. a raw trade/quote


@dataclass(frozen=True, slots=True)
class MarketDataProvenance:
    """Account-neutral provenance for one normalized market observation."""

    symbol: str
    provider: str                       # e.g. "alpaca"
    feed: str                           # e.g. "sip" | "boats" | "overnight" | "iex"
    session: str                        # feed session id (regular/overnight/...)
    exchange_timestamp_ns: int          # venue/exchange event time
    ingestion_timestamp_ns: int         # when THIS runtime received/derived it
    origin: EventOrigin
    data_quality: DataQuality
    aggregation_status: AggregationStatus = AggregationStatus.NOT_APPLICABLE
    connection_generation: int = 0      # increments per feed reconnect/transition
    event_id: Optional[str] = None      # venue trade/quote id where available
    trade_conditions: tuple[str, ...] = ()
    # International future-proofing (NOT used for US M10 execution):
    mic: Optional[str] = None           # ISO-10383 Market Identifier Code
    currency: Optional[str] = None      # ISO-4217
    price_scale: Optional[int] = None   # ticks-per-unit for exact-decimal reconstruction

    def is_execution_grade(self) -> bool:
        """Only real-time streaming observations are execution-grade (addendum §B)."""
        return (
            self.origin is EventOrigin.STREAMING
            and self.data_quality is DataQuality.REALTIME_EXECUTABLE
        )

    def as_record(self) -> dict:
        """Flat, serializable row for persistence/replay. Contains NO account identity."""
        return {
            "symbol": self.symbol,
            "provider": self.provider,
            "feed": self.feed,
            "session": self.session,
            "exchange_timestamp_ns": self.exchange_timestamp_ns,
            "ingestion_timestamp_ns": self.ingestion_timestamp_ns,
            "origin": self.origin.value,
            "data_quality": self.data_quality.value,
            "aggregation_status": self.aggregation_status.value,
            "connection_generation": self.connection_generation,
            "event_id": self.event_id,
            "trade_conditions": list(self.trade_conditions),
            "mic": self.mic,
            "currency": self.currency,
            "price_scale": self.price_scale,
        }


# The fields that MUST NEVER appear in market-data provenance (account-neutral contract).
_FORBIDDEN_ACCOUNT_FIELDS = frozenset(
    {"account_key", "account_id", "account_number", "api_key", "secret_key", "owner"}
)


def assert_account_neutral(record: dict) -> None:
    """Guard: a market-data provenance record must carry no consuming-account identity."""
    leaked = _FORBIDDEN_ACCOUNT_FIELDS.intersection(record)
    if leaked:
        raise ValueError(
            f"market-data provenance must be account-neutral; found account fields: "
            f"{sorted(leaked)}"
        )
