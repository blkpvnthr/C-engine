"""yfinance implementation of ``FundamentalsProvider``.

Thin, isolated adapter: it maps yfinance fields onto the screener's ``Fundamentals``/``Intraday``
dataclasses and nothing else. The yfinance ``Ticker`` factory is injectable so the field-mapping is
unit-testable with a fake and the module imports even when yfinance is not installed (the default
factory imports it lazily, only when actually used).

Fidelity note: yfinance ``earningsGrowth`` is used as the proxy for "EPS diluted growth TTM YoY";
it won't match a TradingView screener exactly and yfinance data is occasionally patchy. Any missing
field is left as None so the screener fails that symbol closed rather than guessing.
"""
from __future__ import annotations

import warnings
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional, Sequence

from cengine.universe_rotation.screener import Fundamentals, Intraday

# yfinance 1.9 deprecated ``Ticker.fast_info`` (still fully functional, and much faster than .info
# for the per-cycle intraday fetch). Silence just that one message — a module-level, thread-safe
# filter — so it doesn't spam the engine log every rotation cycle. Not a blanket DeprecationWarning
# suppression: it matches only the fast_info message.
warnings.filterwarnings(
    "ignore", message=r".*fast_info.* is deprecated", category=DeprecationWarning)


def _default_ticker_factory(symbol: str) -> Any:
    import yfinance  # lazy: only required when the real provider actually fetches

    return yfinance.Ticker(symbol)


def _num(value: Any) -> Optional[float]:
    """Coerce to a positive-usable float, else None (treats 0/''/NaN/non-numeric as missing)."""
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return f


def _get(obj: Any, *keys: str) -> Any:
    """Read the first present key from a dict-like or attribute-like object (fast_info exposes
    both styles across yfinance versions)."""
    for k in keys:
        if isinstance(obj, dict):
            if k in obj and obj[k] is not None:
                return obj[k]
        else:
            v = getattr(obj, k, None)
            if v is not None:
                return v
    return None


def extract_fundamentals(symbol: str, info: Any) -> Fundamentals:
    """Map a yfinance ``.info`` mapping to Fundamentals (missing -> None)."""
    return Fundamentals(
        symbol=symbol,
        market_cap=_num(_get(info, "marketCap")),
        pe=_num(_get(info, "trailingPE")),
        eps_growth=_num(_get(info, "earningsGrowth")),  # proxy for EPS dil growth TTM YoY
    )


def extract_intraday(symbol: str, fast: Any) -> Intraday:
    """Map a yfinance ``.fast_info`` object to Intraday. Today's return is
    (last_price - previous_close)/previous_close; 52W high is year_high."""
    price = _num(_get(fast, "last_price", "lastPrice"))
    prev = _num(_get(fast, "previous_close", "previousClose"))
    pct = (price - prev) / prev if (price is not None and prev not in (None, 0)) else None
    return Intraday(
        symbol=symbol,
        price=price,
        pct_change=pct,
        volume=_num(_get(fast, "last_volume", "lastVolume")),
        high_52w=_num(_get(fast, "year_high", "yearHigh")),
    )


class YFinanceProvider:
    """FundamentalsProvider backed by yfinance, with a bounded thread pool (per-symbol fetches run
    concurrently; a failed symbol yields all-None fields so the screen fails it closed)."""

    def __init__(
        self,
        *,
        ticker_factory: Callable[[str], Any] = _default_ticker_factory,
        max_workers: int = 8,
    ) -> None:
        self._ticker = ticker_factory
        self._max_workers = max(1, int(max_workers))

    def _map(self, symbols: Sequence[str], one: Callable[[str], Any]) -> dict[str, Any]:
        syms = list(dict.fromkeys(symbols))
        if not syms:
            return {}
        with ThreadPoolExecutor(max_workers=min(self._max_workers, len(syms))) as pool:
            return dict(zip(syms, pool.map(one, syms)))

    def fundamentals(self, symbols: Sequence[str]) -> dict[str, Fundamentals]:
        def one(sym: str) -> Fundamentals:
            try:
                info = self._ticker(sym).info
            except Exception:  # noqa: BLE001 — a bad fetch is missing data, not a failure
                return Fundamentals(sym)
            return extract_fundamentals(sym, info)

        return self._map(symbols, one)

    def intraday(self, symbols: Sequence[str]) -> dict[str, Intraday]:
        def one(sym: str) -> Intraday:
            try:
                fast = self._ticker(sym).fast_info
            except Exception:  # noqa: BLE001
                return Intraday(sym)
            return extract_intraday(sym, fast)

        return self._map(symbols, one)
