"""Stage 6d — delayed-historical BOATS backfill + warm-up (§C / convergence §5)."""

from __future__ import annotations

import pytest

from cengine.historical_backfill import (
    BackfillFeedError,
    HistBar,
    HistoricalBackfill,
    WarmupTracker,
    dedup_bars,
    detect_gaps,
    plan_windows,
    reconcile_historical_live,
    resolve_historical_feed,
)

MIN = 60_000_000_000


def _bar(start, c=100, v=1):
    return HistBar("QQQ", start, c, c, c, c, v)


def test_historical_feed_rule_boats_yes_overnight_no():
    assert resolve_historical_feed("boats") == "boats"
    assert resolve_historical_feed("sip") == "sip"
    # the DERIVED overnight feed has no historical interface -> fail-closed (§C)
    with pytest.raises(BackfillFeedError):
        resolve_historical_feed("overnight")


def test_plan_windows_paginates():
    w = plan_windows(0, 10 * MIN, 4 * MIN)
    assert [(x.start_ns, x.end_ns) for x in w] == [
        (0, 4 * MIN), (4 * MIN, 8 * MIN), (8 * MIN, 10 * MIN)]
    assert plan_windows(5, 5, MIN) == []


def test_dedup_is_deterministic():
    bars = [_bar(2 * MIN), _bar(0), _bar(2 * MIN, c=999), _bar(MIN)]
    out = dedup_bars(bars)
    assert [b.interval_start_ns for b in out] == [0, MIN, 2 * MIN]
    assert out[-1].close_ticks == 999  # last write wins, order-independent


def test_detect_gaps():
    bars = [_bar(0), _bar(2 * MIN)]  # minute 1 missing
    gaps = detect_gaps(bars, start_ns=0, end_ns=3 * MIN, interval_ns=MIN)
    assert gaps == [(MIN, 2 * MIN)]


def test_ingest_paginates_dedups_and_gaps():
    # fetcher returns overlapping windows with a duplicate and a missing minute.
    def fetch(symbol, feed_param, window):
        assert feed_param == "boats"
        return [b for b in [_bar(0), _bar(2 * MIN)]
                if window.start_ns <= b.interval_start_ns < window.end_ns]

    bf = HistoricalBackfill(feed="boats", interval_ns=MIN, window_ns=2 * MIN)
    res = bf.ingest("QQQ", 0, 3 * MIN, fetch)
    assert res.feed_param == "boats"
    assert [b.interval_start_ns for b in res.bars] == [0, 2 * MIN]
    assert res.gaps == ((MIN, 2 * MIN),)
    assert res.windows_fetched == 2
    assert 0.0 < res.coverage_ratio < 1.0


def test_ingest_rate_limit_hook_called_per_window():
    calls = []
    bf = HistoricalBackfill(feed="boats", interval_ns=MIN, window_ns=MIN)
    bf.ingest("QQQ", 0, 3 * MIN, lambda s, f, w: [], on_rate_limit=calls.append)
    assert calls == [0, 1, 2]


def test_reconcile_live_wins_on_overlap():
    hist = [_bar(0, c=100), _bar(MIN, c=101)]
    live = [_bar(MIN, c=201), _bar(2 * MIN, c=202)]
    merged, conflicts = reconcile_historical_live(hist, live)
    assert [b.interval_start_ns for b in merged] == [0, MIN, 2 * MIN]
    assert dict((b.interval_start_ns, b.close_ticks) for b in merged)[MIN] == 201  # live wins
    assert conflicts == [MIN]


def test_warmup_tracker_per_account():
    w = WarmupTracker(min_observations=3)
    w.observe("account02", "QQQ", 2)
    assert w.is_ready("account02", "QQQ") is False
    w.observe("account02", "QQQ", 1)
    assert w.is_ready("account02", "QQQ") is True
    # account01 is independent
    assert w.is_ready("account01", "QQQ") is False


def test_warmup_rejects_bad_min():
    with pytest.raises(ValueError):
        WarmupTracker(min_observations=0)
