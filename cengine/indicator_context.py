"""Canonical indicator context + session-aware indicator keys (M10-F §3/§4/§5).

Account-NEUTRAL: an indicator context describes WHICH market data a computation is over
(instrument, feed, timeframe, trading session, trade date, connection generation, data
quality, config) — never which account consumes it. Account-specific strategy/portfolio/risk
state stays isolated elsewhere. These keys bound VWAP accumulation and recursive-indicator
(DMI/ADX/ATR) state so observations from incompatible feeds/sessions never blend into one
execution-grade indicator. Built on the authoritative exchange calendar (classify_feed_session
+ trade_date: DST / holidays / early closes / overnight trade-date rollover).
"""

from __future__ import annotations

from dataclasses import dataclass

from cengine.overnight import trade_date
from cengine.session_feed import classify_feed_session


@dataclass(frozen=True, slots=True)
class IndicatorContext:
    symbol: str
    feed: str
    timeframe_ns: int
    trading_session: str      # FeedSession value (regular/overnight/...)
    trade_date: str           # ISO date (24/5 trade-date attribution)
    connection_generation: int = 0
    data_quality: str = ""    # provenance DataQuality value
    config_key: str = ""      # indicator-config fingerprint

    @property
    def continuity_key(self) -> tuple:
        """Key identifying a continuous indicator-state epoch. Changing any component
        (feed, timeframe, session, trade date, config) requires a reseed/reconstruction."""
        return (
            self.symbol, self.feed, self.timeframe_ns,
            self.trading_session, self.trade_date, self.config_key,
        )


def build_indicator_context(
    *, symbol: str, feed: str, timeframe_ns: int, timestamp_ns: int,
    connection_generation: int = 0, data_quality: str = "", config_key: str = "",
) -> IndicatorContext:
    return IndicatorContext(
        symbol=symbol, feed=feed, timeframe_ns=timeframe_ns,
        trading_session=classify_feed_session(timestamp_ns).value,
        trade_date=trade_date(timestamp_ns).isoformat(),
        connection_generation=connection_generation,
        data_quality=data_quality, config_key=config_key,
    )


def session_aware_vwap_key(symbol: str, timestamp_ns: int, feed) -> tuple:
    """SessionVWAP session key that resets on (feed, trading-session, trade-date) — so SIP
    regular / BOATS overnight / IEX fallback / derived-overnight VWAPs stay distinct and a
    VWAP never spans a true session boundary or blends feeds (M10-F §4)."""
    session = classify_feed_session(timestamp_ns).value
    td = trade_date(timestamp_ns).isoformat()
    return (feed or "", session, td)


class ContinuityGuard:
    """Tracks the continuity epoch per symbol; flags when recursive state must reseed.

    A change in (feed, timeframe, trading-session, trade-date, config) breaks continuity —
    previous-feed/session recursive state (DMI/ADX/ATR smoothing) must not carry over (§5)."""

    def __init__(self) -> None:
        self._epoch: dict[str, tuple] = {}

    def observe(self, ctx: "IndicatorContext") -> bool:
        """Record ``ctx``; return True iff the continuity epoch CHANGED (reseed required)."""
        key = ctx.continuity_key
        prev = self._epoch.get(ctx.symbol)
        self._epoch[ctx.symbol] = key
        return prev is not None and prev != key

    def current(self, symbol: str):
        return self._epoch.get(symbol)


@dataclass(frozen=True, slots=True)
class ReadinessDecision:
    ready: bool
    reason: str = ""


class IndicatorReadiness:
    """Evidence-backed indicator readiness (M10-F §7).

    Readiness is NOT "the warm-up counter reached N" — it verifies the observations are
    compatible (correct feed + timeframe), sufficient in number, built on a valid recursive
    initialization and the current connection generation, and execution-grade. Delayed/
    historical data may RECONSTRUCT state but never establish execution-grade freshness.
    """

    def __init__(self, *, min_observations: int) -> None:
        if min_observations <= 0:
            raise ValueError("min_observations must be positive")
        self._min = min_observations

    def evaluate(
        self,
        *,
        ctx: "IndicatorContext",
        observations: int,
        recursive_initialized: bool,
        data_quality_execution_grade: bool,
        expected_feed: str | None = None,
        expected_timeframe_ns: int | None = None,
        expected_generation: int | None = None,
    ) -> ReadinessDecision:
        if expected_feed is not None and ctx.feed != expected_feed:
            return ReadinessDecision(False, "feed_mismatch")
        if expected_timeframe_ns is not None and ctx.timeframe_ns != expected_timeframe_ns:
            return ReadinessDecision(False, "timeframe_mismatch")
        if expected_generation is not None and ctx.connection_generation != expected_generation:
            return ReadinessDecision(False, "stale_connection_generation")
        if observations < self._min:
            return ReadinessDecision(False, "insufficient_compatible_observations")
        if not recursive_initialized:
            return ReadinessDecision(False, "recursive_state_uninitialized")
        if not data_quality_execution_grade:
            # Delayed/derived/historical data can reconstruct state but cannot make a
            # strategy execution-eligible (§7).
            return ReadinessDecision(False, "non_execution_grade_data")
        return ReadinessDecision(True, "")
