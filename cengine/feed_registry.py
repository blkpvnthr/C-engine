"""Canonical market-data feed registry (Alpaca 24/5 addendum §A).

One authoritative catalogue of the equity feeds with explicit, per-feed metadata:
endpoint + API version, entitlement requirement, latency class, quote quality,
EXECUTION-GRADE flag, historical availability + the REST ``feed=`` value for history,
consolidation, and documented vs. unverified streaming channels.

Grounded in the installed ``alpaca-py`` 0.45.0 SDK (``DataFeed`` enum: iex/sip/
delayed_sip/boats/overnight distinct; BOATS/OVERNIGHT => api v1beta1; delayed_sip = SIP
+15m) and the official docs (retrieved 2026-12-02):
  - https://docs.alpaca.markets/us/docs/245-trading-for-trading-api
  - https://docs.alpaca.markets/us/docs/real-time-stock-pricing-data
  - https://docs.alpaca.markets/us/docs/streaming-market-data

Distinctions enforced (addendum §A/§B):
  * BOATS (real-time executable overnight) is NOT the same as OVERNIGHT (derived).
  * delayed/indicative/derived feeds are NOT execution-grade.
  * BOATS streaming channels are NOT assumed to match the generic US-equities channel
    docs — unverified channels are recorded explicitly (§G), not presumed supported.
URLs are derived from the single feed resolver (``market_data.feed.build_url``) so the
registry can never drift from the endpoint the stream actually opens.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from market_data.feed import build_url


class QuoteQuality(str, Enum):
    REALTIME_EXECUTABLE = "realtime_executable"  # real-time, execution-grade
    INDICATIVE = "indicative"                    # non-firm quotations
    DELAYED = "delayed"                          # time-delayed (e.g. +15m)
    DERIVED = "derived"                          # derived/synthesized product


class LatencyClass(str, Enum):
    REALTIME = "realtime"
    DELAYED_15M = "delayed_15m"
    DERIVED = "derived"


@dataclass(frozen=True, slots=True)
class FeedSpec:
    name: str
    url: str
    api_version: str
    entitlement_required: bool
    latency_class: LatencyClass
    quote_quality: QuoteQuality
    # True only when the feed can satisfy EXECUTION-GRADE freshness (real-time,
    # executable). Delayed/indicative/derived feeds are False and must never, on their
    # own, satisfy execution freshness/liquidity gates (addendum §B).
    execution_grade: bool
    historical_available: bool
    # REST `feed=` value for historical requests, or None if historical is not offered
    # via this feed name (e.g. OVERNIGHT: historical BOATS must use feed=boats, §C).
    historical_feed_param: Optional[str]
    consolidated: bool
    supported_channels: tuple[str, ...]
    unverified_channels: tuple[str, ...] = field(default_factory=tuple)
    notes: str = ""


_FULL_EQUITY_CHANNELS = ("trades", "quotes", "bars", "updatedBars", "dailyBars", "statuses")


def _spec(name: str, **kw) -> FeedSpec:
    return FeedSpec(name=name, url=build_url(name, sandbox=False), **kw)


# Canonical registry. OTC/test intentionally omitted (not part of the 24/5 equity policy).
REGISTRY: dict[str, FeedSpec] = {
    "sip": _spec(
        "sip", api_version="v2", entitlement_required=True,
        latency_class=LatencyClass.REALTIME, quote_quality=QuoteQuality.REALTIME_EXECUTABLE,
        execution_grade=True, historical_available=True, historical_feed_param="sip",
        consolidated=True, supported_channels=_FULL_EQUITY_CHANNELS,
        notes="Consolidated real-time (NBBO). Primary daytime feed. Premium entitlement.",
    ),
    "iex": _spec(
        "iex", api_version="v2", entitlement_required=False,
        latency_class=LatencyClass.REALTIME, quote_quality=QuoteQuality.REALTIME_EXECUTABLE,
        execution_grade=True, historical_available=True, historical_feed_param="iex",
        consolidated=False, supported_channels=_FULL_EQUITY_CHANNELS,
        notes="Single-exchange real-time (not NBBO). Daytime fallback only; never an "
              "overnight substitute (addendum §B).",
    ),
    "delayed_sip": _spec(
        "delayed_sip", api_version="v2", entitlement_required=False,
        latency_class=LatencyClass.DELAYED_15M, quote_quality=QuoteQuality.DELAYED,
        execution_grade=False, historical_available=True, historical_feed_param="delayed_sip",
        consolidated=True, supported_channels=_FULL_EQUITY_CHANNELS,
        notes="SIP with a 15-minute delay. NOT execution-grade (delayed).",
    ),
    "boats": _spec(
        "boats", api_version="v1beta1", entitlement_required=True,
        latency_class=LatencyClass.REALTIME, quote_quality=QuoteQuality.REALTIME_EXECUTABLE,
        execution_grade=True, historical_available=True, historical_feed_param="boats",
        consolidated=False,
        # Only trades+quotes are treated as documented for BOATS; higher-level bar/status
        # channels are NOT assumed from the generic US-equities channel docs (addendum §G)
        # and are recorded as unverified pending real-time entitlement validation.
        supported_channels=("trades", "quotes"),
        unverified_channels=("bars", "updatedBars", "dailyBars", "statuses"),
        notes="Blue Ocean ATS real-time overnight (execution-grade WHEN entitled). "
              "Real-time entitlement + exact channel set are provider-gated (G12). "
              "Historical via feed=boats is DELAYED on the free plan (addendum §C).",
    ),
    "overnight": _spec(
        "overnight", api_version="v1beta1", entitlement_required=True,
        latency_class=LatencyClass.DERIVED, quote_quality=QuoteQuality.DERIVED,
        execution_grade=False, historical_available=False, historical_feed_param=None,
        consolidated=False,
        supported_channels=("trades", "quotes"),
        unverified_channels=("bars", "updatedBars", "dailyBars", "statuses"),
        notes="DERIVED overnight product — NOT equivalent to real-time BOATS and NOT "
              "execution-grade (addendum §B). Do NOT use feed=overnight for historical "
              "BOATS requests (§C).",
    ),
}


def get_feed_spec(name: str) -> FeedSpec:
    """Return the FeedSpec for ``name`` (raises KeyError on an unknown feed)."""
    return REGISTRY[name]


def is_execution_grade(name: str) -> bool:
    """True iff the feed can satisfy execution-grade freshness (addendum §B)."""
    spec = REGISTRY.get(name)
    return bool(spec and spec.execution_grade)


def historical_feed_param(name: str) -> Optional[str]:
    """The REST ``feed=`` value to use for historical requests on this feed, or None."""
    spec = REGISTRY.get(name)
    return spec.historical_feed_param if spec else None


def requires_entitlement(name: str) -> bool:
    spec = REGISTRY.get(name)
    return bool(spec and spec.entitlement_required)


def channel_supported(name: str, channel: str) -> bool:
    """True iff ``channel`` is DOCUMENTED-supported for the feed (unverified -> False)."""
    spec = REGISTRY.get(name)
    return bool(spec and channel in spec.supported_channels)
