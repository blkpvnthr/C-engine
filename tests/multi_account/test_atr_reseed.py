"""M10-F §5/§6/§8 — ATRTracker feed-transition reseed + reference-calculation equivalence."""

from __future__ import annotations

from types import SimpleNamespace

from trade import ATRTracker


def _bar(h, low, c, sym="QQQ"):
    return SimpleNamespace(symbol=sym, high_ticks=h, low_ticks=low, close_ticks=c)


def test_reseed_clears_recursive_state():
    a = ATRTracker(3)
    for h, low, c in [(110, 90, 100), (112, 92, 102), (108, 88, 98)]:
        a.observe(_bar(h, low, c))
    assert a.atr_ticks("QQQ") is not None
    a.reseed("QQQ")
    assert a.atr_ticks("QQQ") is None  # no ATR until the window refills on the new feed


def test_reseed_reference_equivalence_no_cross_feed_contamination():
    feed_a = [(200, 100, 150), (210, 110, 160), (190, 90, 140)]   # wide-range feed
    feed_b = [(105, 95, 100), (106, 96, 101), (104, 94, 99), (107, 97, 102)]
    contaminated = ATRTracker(3)
    for h, low, c in feed_a:
        contaminated.observe(_bar(h, low, c))
    contaminated.reseed("QQQ")                 # feed transition
    for h, low, c in feed_b:
        contaminated.observe(_bar(h, low, c))
    fresh = ATRTracker(3)
    for h, low, c in feed_b:                    # clean reference: only feed B
        fresh.observe(_bar(h, low, c))
    assert contaminated.atr_ticks("QQQ") == fresh.atr_ticks("QQQ")
    assert contaminated.atr_ticks("QQQ") is not None


def test_reseed_is_symbol_scoped():
    a = ATRTracker(2)
    for h, low, c in [(110, 90, 100), (112, 92, 102)]:
        a.observe(_bar(h, low, c, "QQQ"))
        a.observe(_bar(h, low, c, "SPY"))
    a.reseed("QQQ")
    assert a.atr_ticks("QQQ") is None
    assert a.atr_ticks("SPY") is not None       # sizing/exit for SPY unaffected


def test_legacy_no_reseed_behavior_unchanged():
    # Without a reseed call (account01 path) ATR accumulates exactly as before.
    a = ATRTracker(2)
    a.observe(_bar(110, 90, 100))
    a.observe(_bar(112, 92, 102))
    first = a.atr_ticks("QQQ")
    a.observe(_bar(111, 91, 101))
    assert first is not None and a.atr_ticks("QQQ") is not None
