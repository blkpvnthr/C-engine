"""UniverseRotationCoordinator — TTL-cached qualification, single-writer gate, write-on-change,
failure isolation. Uses a stub provider, a fake monotonic clock, and an in-memory writer."""
from __future__ import annotations

from cengine.universe_rotation.coordinator import UniverseRotationCoordinator
from cengine.universe_rotation.screener import Fundamentals, Intraday

ANCHORS = ["SOXS", "SQQQ", "SOXX", "SOXL", "TQQQ"]


class StubProvider:
    def __init__(self, funds, bars):
        self._funds = funds
        self._bars = bars
        self.fund_calls = 0
        self.intraday_calls = 0

    def fundamentals(self, symbols):
        self.fund_calls += 1
        return {s: self._funds[s] for s in symbols if s in self._funds}

    def intraday(self, symbols):
        self.intraday_calls += 1
        return {s: self._bars[s] for s in symbols if s in self._bars}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _recorder():
    writes: list[list[str]] = []

    def write_fn(symbols):
        writes.append(list(symbols))
        return list(symbols)

    return writes, write_fn


def _good_fund(sym):
    return Fundamentals(sym, market_cap=5e9, pe=15.0, eps_growth=0.40)


def _good_bar(sym, pct, vol=1_000_000):
    return Intraday(sym, price=100.0, pct_change=pct, volume=vol, high_52w=101.0)


def _coord(provider, write_fn, *, is_writer=True, now_fn=None, candidates=("NVDA", "AAPL", "AMD")):
    return UniverseRotationCoordinator(
        provider=provider, candidate_source=lambda: list(candidates), anchors=ANCHORS,
        write_fn=write_fn, is_writer=is_writer, n=25, max_total=30,
        now_fn=now_fn or (lambda: 1000.0))


def test_writer_qualifies_ranks_and_publishes():
    funds = {s: _good_fund(s) for s in ("NVDA", "AAPL", "AMD")}
    bars = {"NVDA": _good_bar("NVDA", 0.05), "AAPL": _good_bar("AAPL", 0.03),
            "AMD": _good_bar("AMD", 0.01)}
    prov = StubProvider(funds, bars)
    writes, wf = _recorder()
    uni = _coord(prov, wf).rotate_once()
    assert uni[:5] == ANCHORS
    assert uni[5:] == ["NVDA", "AAPL", "AMD"]    # ranked by pnl desc (equal volume)
    assert writes == [uni]


def test_non_writer_is_inert_and_never_writes():
    prov = StubProvider({s: _good_fund(s) for s in ("NVDA",)}, {"NVDA": _good_bar("NVDA", 0.05)})
    writes, wf = _recorder()
    assert _coord(prov, wf, is_writer=False).rotate_once() is None
    assert writes == []
    assert prov.fund_calls == 0        # didn't even fetch


def test_fundamentals_cached_within_ttl_rerun_after():
    funds = {s: _good_fund(s) for s in ("NVDA", "AAPL")}
    bars = {"NVDA": _good_bar("NVDA", 0.05), "AAPL": _good_bar("AAPL", 0.03)}
    prov = StubProvider(funds, bars)
    writes, wf = _recorder()
    clock = Clock()
    c = _coord(prov, wf, now_fn=clock, candidates=("NVDA", "AAPL"))
    c.rotate_once()
    clock.t += 60          # 1 min later, within 6h TTL
    c.rotate_once()
    assert prov.fund_calls == 1        # qualification cached
    assert prov.intraday_calls == 2    # intraday re-ranked every cycle
    clock.t += 21_601      # past the 6h TTL
    c.rotate_once()
    assert prov.fund_calls == 2        # re-qualified


def test_write_only_on_change():
    funds = {s: _good_fund(s) for s in ("NVDA", "AAPL")}
    bars = {"NVDA": _good_bar("NVDA", 0.05), "AAPL": _good_bar("AAPL", 0.03)}
    prov = StubProvider(funds, bars)
    writes, wf = _recorder()
    c = _coord(prov, wf, candidates=("NVDA", "AAPL"))
    c.rotate_once()
    c.rotate_once()        # identical inputs -> identical universe
    assert len(writes) == 1            # second cycle did not rewrite


def test_empty_selection_keeps_last_universe():
    funds = {s: _good_fund(s) for s in ("NVDA",)}
    # first cycle: NVDA near high -> published; second cycle: NVDA now far below high -> drops out
    prov = StubProvider(funds, {"NVDA": _good_bar("NVDA", 0.05)})
    writes, wf = _recorder()
    c = _coord(prov, wf, candidates=("NVDA",))
    first = c.rotate_once()
    assert "NVDA" in first
    prov._bars["NVDA"] = Intraday("NVDA", price=100.0, pct_change=0.05, volume=1e6, high_52w=130.0)
    second = c.rotate_once()
    assert second == first             # kept last; did NOT collapse to anchors-only
    assert len(writes) == 1


def test_empty_selection_never_writes_anchors_only():
    # nothing qualifies (e.g. first-run fetch failure) -> NEVER overwrite the existing universe.txt
    # with a watch-only anchors-only set; keep what's on disk (no write).
    prov = StubProvider({}, {})
    writes, wf = _recorder()
    uni = _coord(prov, wf, candidates=("NVDA",)).rotate_once()
    assert uni is None
    assert writes == []


def test_provider_error_is_isolated_keeps_last():
    class Boom:
        def fundamentals(self, symbols):
            raise RuntimeError("yfinance down")

        def intraday(self, symbols):
            return {}

    writes, wf = _recorder()
    c = _coord(Boom(), wf, candidates=("NVDA",))
    assert c.rotate_once() is None     # error -> last (None on first run), no raise
    assert writes == []
