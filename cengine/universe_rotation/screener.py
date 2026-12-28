"""Pure screen + rank logic for the universe rotator (no I/O, fully deterministic).

Two tiers:
  * ``qualify`` applies the slow-moving FUNDAMENTAL screen (market cap, P/E, EPS growth). Missing
    data fails closed — a symbol without a usable value for every filter is excluded, never guessed.
  * ``rank_and_select`` applies the INTRADAY 52-week-high proximity filter and ranks the survivors
    by a PnL%+volume composite, returning the top N.
  * ``build_universe`` assembles the final list: fixed anchors first, then the ranked selection,
    de-duplicated and capped.

The functions take plain dataclasses so the engine-side coordinator can feed them live data and the
tests can feed deterministic stubs.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol, Sequence


@dataclass(frozen=True, slots=True)
class Fundamentals:
    """Slow-moving fundamental facts for one symbol (None = unavailable)."""

    symbol: str
    market_cap: Optional[float] = None
    pe: Optional[float] = None          # trailing P/E
    eps_growth: Optional[float] = None  # diluted EPS growth TTM YoY, as a fraction (0.25 == 25%)


@dataclass(frozen=True, slots=True)
class Intraday:
    """Intraday facts for one symbol (None = unavailable)."""

    symbol: str
    price: Optional[float] = None
    pct_change: Optional[float] = None  # today's return as a fraction (0.03 == +3%)
    volume: Optional[float] = None      # today's traded volume (shares)
    high_52w: Optional[float] = None


@dataclass(frozen=True, slots=True)
class ScreenCriteria:
    min_market_cap: float = 750_000_000.0  # >= $750M
    max_pe: float = 20.0                    # 0 < P/E <= 20 (a valid P/E implies positive earnings)
    min_eps_growth: float = 0.25            # EPS growth TTM YoY >= 25%
    max_pct_below_high: float = 0.10        # price within 0-10% of the 52W high


@dataclass(frozen=True, slots=True)
class RankWeights:
    pnl: float = 0.5
    volume: float = 0.5


class FundamentalsProvider(Protocol):
    """Data source for the screen. Implementations fetch from yfinance; tests use a stub."""

    def fundamentals(self, symbols: Sequence[str]) -> dict[str, Fundamentals]: ...

    def intraday(self, symbols: Sequence[str]) -> dict[str, Intraday]: ...


def qualify(fundamentals: Sequence[Fundamentals], criteria: ScreenCriteria) -> list[str]:
    """Symbols passing the fundamental screen, fail-closed on missing data.

    A symbol qualifies iff ALL of: market_cap >= min_market_cap, 0 < pe <= max_pe,
    eps_growth >= min_eps_growth. Any None/missing value excludes the symbol (never assumed).
    Order follows the input; duplicates collapse to first occurrence.
    """
    out: list[str] = []
    seen: set[str] = set()
    for f in fundamentals:
        if f.symbol in seen:
            continue
        if f.market_cap is None or f.pe is None or f.eps_growth is None:
            continue
        if f.market_cap < criteria.min_market_cap:
            continue
        if not (0.0 < f.pe <= criteria.max_pe):
            continue
        if f.eps_growth < criteria.min_eps_growth:
            continue
        seen.add(f.symbol)
        out.append(f.symbol)
    return out


def _near_52w_high(bar: Intraday, max_pct_below_high: float) -> bool:
    """True if price is at or within ``max_pct_below_high`` below the 52W high:
    ``0 <= (high52w - price)/price <= max_pct_below_high``. Fail-closed on missing/degenerate data."""
    if bar.price is None or bar.high_52w is None or bar.price <= 0:
        return False
    gap = (bar.high_52w - bar.price) / bar.price
    return 0.0 <= gap <= max_pct_below_high


def _normalize(values: dict[str, float]) -> dict[str, float]:
    """Min-max normalize to [0,1]; a flat set (all equal, incl. singletons) maps to 1.0."""
    if not values:
        return {}
    lo = min(values.values())
    hi = max(values.values())
    if hi <= lo:
        return {k: 1.0 for k in values}
    span = hi - lo
    return {k: (v - lo) / span for k, v in values.items()}


def rank_and_select(
    qualified: Sequence[str],
    intraday: dict[str, Intraday],
    criteria: ScreenCriteria,
    weights: RankWeights,
    n: int,
) -> list[str]:
    """Filter the fundamentally-qualified symbols to those near their 52W high, rank by the
    PnL%+volume composite (min-max normalized, weighted), and return the top ``n``.

    A symbol with no intraday row, or missing pct_change/volume, or failing the 52W-high filter is
    dropped. Ranking is descending by composite score; ties break by symbol (deterministic).
    """
    eligible: list[str] = []
    pnl: dict[str, float] = {}
    vol: dict[str, float] = {}
    for sym in dict.fromkeys(qualified):           # de-dup, preserve order
        bar = intraday.get(sym)
        if bar is None or bar.pct_change is None or bar.volume is None:
            continue
        if not _near_52w_high(bar, criteria.max_pct_below_high):
            continue
        eligible.append(sym)
        pnl[sym] = float(bar.pct_change)
        vol[sym] = float(bar.volume)

    npnl = _normalize(pnl)
    nvol = _normalize(vol)
    scored = [
        (weights.pnl * npnl[s] + weights.volume * nvol[s], s)
        for s in eligible
    ]
    # Descending score; deterministic tiebreak on symbol (ascending).
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [s for _, s in scored[: max(0, n)]]


def build_universe(
    anchors: Sequence[str],
    selected: Sequence[str],
    *,
    max_total: int = 30,
) -> list[str]:
    """Final universe: anchors first (always kept, in order), then the ranked selection, de-duped
    (first occurrence wins, so an anchor also surfacing in the selection stays an anchor) and capped
    at ``max_total``. Anchors are never dropped by the cap; the selection fills the remainder."""
    out: list[str] = []
    seen: set[str] = set()
    for sym in anchors:
        if sym and sym not in seen:
            seen.add(sym)
            out.append(sym)
    room = max(len(out), max_total)
    for sym in selected:
        if len(out) >= room:
            break
        if sym and sym not in seen:
            seen.add(sym)
            out.append(sym)
    return out
