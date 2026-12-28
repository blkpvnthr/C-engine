"""yfinance adapter field-mapping — fake ticker, no network, no yfinance import required."""
from __future__ import annotations

from cengine.universe_rotation.yfinance_provider import (
    YFinanceProvider,
    extract_fundamentals,
    extract_intraday,
)


class FastInfo:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class FakeTicker:
    def __init__(self, info=None, fast=None, raise_info=False):
        self._info = info or {}
        self._fast = fast
        self._raise_info = raise_info

    @property
    def info(self):
        if self._raise_info:
            raise RuntimeError("yfinance 404")
        return self._info

    @property
    def fast_info(self):
        return self._fast


def test_extract_fundamentals_maps_fields():
    f = extract_fundamentals("NVDA", {"marketCap": 5e11, "trailingPE": 18.3, "earningsGrowth": 0.42})
    assert f.market_cap == 5e11 and f.pe == 18.3 and f.eps_growth == 0.42


def test_extract_fundamentals_missing_fields_are_none():
    f = extract_fundamentals("X", {"marketCap": None, "trailingPE": "n/a"})
    assert f.market_cap is None and f.pe is None and f.eps_growth is None


def test_extract_intraday_computes_pct_change_and_maps_high_volume():
    bar = extract_intraday("AAPL", FastInfo(last_price=103.0, previous_close=100.0,
                                            last_volume=2_000_000, year_high=110.0))
    assert bar.price == 103.0
    assert abs(bar.pct_change - 0.03) < 1e-9       # (103-100)/100
    assert bar.volume == 2_000_000 and bar.high_52w == 110.0


def test_extract_intraday_handles_camelcase_keys_and_zero_prevclose():
    bar = extract_intraday("Z", FastInfo(lastPrice=50.0, previousClose=0.0, yearHigh=55.0))
    assert bar.price == 50.0 and bar.pct_change is None     # no divide-by-zero


def test_provider_returns_mapped_dicts_and_fails_closed_on_error():
    def factory(sym):
        if sym == "BAD":
            return FakeTicker(raise_info=True)
        return FakeTicker(
            info={"marketCap": 1e9, "trailingPE": 12.0, "earningsGrowth": 0.3},
            fast=FastInfo(last_price=100.0, previous_close=98.0, last_volume=1e6, year_high=101.0),
        )

    prov = YFinanceProvider(ticker_factory=factory, max_workers=2)
    funds = prov.fundamentals(["NVDA", "BAD"])
    assert funds["NVDA"].pe == 12.0
    assert funds["BAD"].market_cap is None and funds["BAD"].pe is None   # fail-closed
    bars = prov.intraday(["NVDA"])
    assert abs(bars["NVDA"].pct_change - (2 / 98)) < 1e-9
