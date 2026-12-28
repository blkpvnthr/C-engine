"""Pure screen/rank logic for the universe rotator — deterministic, no I/O."""
from __future__ import annotations

from cengine.universe_rotation.screener import (
    Fundamentals,
    Intraday,
    RankWeights,
    ScreenCriteria,
    build_universe,
    qualify,
    rank_and_select,
)

CRIT = ScreenCriteria()  # $750M, P/E<=20, EPS growth>=25%, within 10% of 52W high
W = RankWeights()


# ── qualify (fundamental screen, fail-closed) ───────────────────────────────

def _f(sym, mc=1e9, pe=15.0, g=0.30):
    return Fundamentals(sym, market_cap=mc, pe=pe, eps_growth=g)


def test_qualify_passes_a_clean_candidate():
    assert qualify([_f("AAA")], CRIT) == ["AAA"]


def test_qualify_rejects_each_failed_filter():
    cands = [
        _f("SMALL", mc=700_000_000),      # mcap below 750M
        _f("EXPENSIVE", pe=25.0),         # P/E above 20
        _f("UNPROFITABLE", pe=-5.0),      # negative P/E (no earnings)
        _f("ZEROPE", pe=0.0),             # P/E == 0 excluded (needs > 0)
        _f("SLOW", g=0.10),               # EPS growth below 25%
        _f("GOOD"),
    ]
    assert qualify(cands, CRIT) == ["GOOD"]


def test_qualify_fails_closed_on_missing_data():
    cands = [
        Fundamentals("NOMC", market_cap=None, pe=15.0, eps_growth=0.3),
        Fundamentals("NOPE", market_cap=1e9, pe=None, eps_growth=0.3),
        Fundamentals("NOG", market_cap=1e9, pe=15.0, eps_growth=None),
        _f("OK"),
    ]
    assert qualify(cands, CRIT) == ["OK"]


def test_qualify_boundaries_are_inclusive():
    # exactly $750M, P/E exactly 20, growth exactly 25% all qualify
    assert qualify([_f("B", mc=750_000_000, pe=20.0, g=0.25)], CRIT) == ["B"]


def test_qualify_dedups_first_occurrence():
    assert qualify([_f("X"), _f("X")], CRIT) == ["X"]


# ── 52W-high proximity filter (via rank_and_select) ─────────────────────────

def _bar(sym, price=100.0, pct=0.01, vol=1_000_000, high=105.0):
    return Intraday(sym, price=price, pct_change=pct, volume=vol, high_52w=high)


def test_52w_filter_boundaries():
    q = ["AT_HIGH", "AT_10", "OVER_10", "ABOVE_HIGH", "FAR"]
    bars = {
        "AT_HIGH": _bar("AT_HIGH", price=100, high=100),      # gap 0% -> keep
        "AT_10": _bar("AT_10", price=100, high=110),          # gap 10% -> keep
        "OVER_10": _bar("OVER_10", price=100, high=110.01),   # gap >10% -> drop
        "ABOVE_HIGH": _bar("ABOVE_HIGH", price=100, high=99), # price above 52W high -> drop
        "FAR": _bar("FAR", price=100, high=150),              # gap 50% -> drop
    }
    kept = set(rank_and_select(q, bars, CRIT, W, n=10))
    assert kept == {"AT_HIGH", "AT_10"}


# ── ranking by PnL% + volume composite ──────────────────────────────────────

def test_rank_orders_by_composite_and_takes_top_n():
    q = ["HI", "MID", "LO"]
    bars = {
        "HI": _bar("HI", pct=0.05, vol=3_000_000, high=101),   # best pnl + best vol
        "MID": _bar("MID", pct=0.02, vol=2_000_000, high=101),
        "LO": _bar("LO", pct=0.01, vol=1_000_000, high=101),   # worst both
    }
    assert rank_and_select(q, bars, CRIT, W, n=2) == ["HI", "MID"]


def test_rank_volume_weight_can_outrank_pnl():
    # pure-volume weighting: the highest-volume name wins regardless of pnl
    q = ["BIGVOL", "BIGPNL"]
    bars = {
        "BIGVOL": _bar("BIGVOL", pct=0.001, vol=9_000_000, high=101),
        "BIGPNL": _bar("BIGPNL", pct=0.090, vol=1_000_000, high=101),
    }
    w_vol = RankWeights(pnl=0.0, volume=1.0)
    assert rank_and_select(q, bars, CRIT, w_vol, n=1) == ["BIGVOL"]


def test_rank_drops_missing_intraday_rows():
    q = ["HAS", "NOBAR", "NOVOL", "NOPCT"]
    bars = {
        "HAS": _bar("HAS", high=101),
        "NOVOL": Intraday("NOVOL", price=100, pct_change=0.02, volume=None, high_52w=101),
        "NOPCT": Intraday("NOPCT", price=100, pct_change=None, volume=1e6, high_52w=101),
        # NOBAR intentionally absent
    }
    assert rank_and_select(q, bars, CRIT, W, n=10) == ["HAS"]


def test_rank_tiebreak_is_deterministic_by_symbol():
    q = ["BBB", "AAA"]
    bars = {s: _bar(s, pct=0.02, vol=1_000_000, high=101) for s in q}  # identical -> tie
    assert rank_and_select(q, bars, CRIT, W, n=2) == ["AAA", "BBB"]


def test_rank_returns_fewer_than_n_when_pool_small():
    assert rank_and_select(["A"], {"A": _bar("A", high=101)}, CRIT, W, n=25) == ["A"]


# ── build_universe (anchors + selection, dedup + cap) ───────────────────────

ANCHORS = ["SOXS", "SQQQ", "SOXX", "SOXL", "TQQQ"]


def test_build_anchors_first_then_selection_capped():
    selected = [f"S{i}" for i in range(40)]
    uni = build_universe(ANCHORS, selected, max_total=30)
    assert uni[:5] == ANCHORS          # anchors always first, in order
    assert len(uni) == 30              # capped
    assert uni[5:] == [f"S{i}" for i in range(25)]  # 25 selection slots


def test_build_dedups_anchor_appearing_in_selection():
    uni = build_universe(ANCHORS, ["TQQQ", "NVDA", "AAPL"], max_total=30)
    assert uni.count("TQQQ") == 1
    assert uni == ANCHORS + ["NVDA", "AAPL"]


def test_build_never_drops_anchors_even_if_more_than_cap():
    many_anchors = [f"A{i}" for i in range(35)]
    uni = build_universe(many_anchors, ["X"], max_total=30)
    assert uni == many_anchors         # all anchors kept; cap doesn't truncate anchors
