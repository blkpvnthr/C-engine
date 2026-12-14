"""PF10 — conservative fill model (OHLC ambiguity handling).

An OHLC bar is not evidence of a known intrabar price sequence, so fills never assume a favorable
intrabar path: a market buy pays up from the close by the half-spread (bounded by the bar high); a
market sell receives down from the close by the half-spread (bounded by the bar low). A protective
sell stop gaps through at the worse of the stop and the bar open. Higher-fidelity quote/trade fills
are the Tier-3 contract (future work).
"""
from __future__ import annotations

from .contracts import BarEvent


class ConservativeFillModel:
    """Tier-2 conservative fills. Reference oracle for any native FillEngine."""

    def market_fill(self, side: str, bar: BarEvent, spread_ticks: int) -> int:
        half = spread_ticks // 2
        if side == "buy":
            return min(bar.high_ticks, bar.close_ticks + half)
        if side == "sell":
            return max(bar.low_ticks, bar.close_ticks - half)
        raise ValueError(f"side must be 'buy' or 'sell', got {side!r}")

    def stop_fill(self, side: str, bar: BarEvent, stop_ticks: int) -> int | None:
        """Fill price if a protective stop triggers within the bar, else None. A sell stop gaps
        through at the worse of the stop and the open (never assumes the stop held intrabar)."""
        if side == "sell":
            if bar.low_ticks <= stop_ticks:
                return min(stop_ticks, bar.open_ticks)
            return None
        raise ValueError("only protective sell stops are modeled in the Tier-2 reference")
