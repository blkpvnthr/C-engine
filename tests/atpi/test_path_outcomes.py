"""M9.6 labels — path-dependent / barrier / MAE-MFE outcomes (directive §16/§17).

Executable entry = next-bar open (same convention as portfolio_replay.resolve_exit). Barriers use
first-passage on bar high/low; same-bar ambiguity resolves conservatively to ADVERSE and is flagged.
Production -0.5% protective threshold is unchanged; research barriers are separate parameters.
"""
from __future__ import annotations

import numpy as np

from cengine.alpha.temporal.path_outcomes import PATH_OUTCOMES_VERSION, compute_path_outcomes


def _bars(o, h, low, c, ts=None):
    o = np.asarray(o, float)
    n = len(o)
    return {"o": o, "h": np.asarray(h, float), "l": np.asarray(low, float), "c": np.asarray(c, float),
            "v": np.ones(n), "ts": (np.arange(n, dtype=np.int64) * 60_000_000_000 if ts is None
                                    else np.asarray(ts, np.int64))}


def test_version():
    assert isinstance(PATH_OUTCOMES_VERSION, str) and PATH_OUTCOMES_VERSION


def test_entry_price_is_next_bar_open():
    b = _bars([100, 101, 102, 103], [100, 101.5, 102.5, 103.5],
              [99.5, 100.5, 101.5, 102.5], [100.8, 101.8, 102.8, 103.2])
    r = compute_path_outcomes(b, [0], horizon_bars=2, favorable_barrier=0.02, adverse_barrier=0.01)
    assert r["exec_price"][0] == 101.0        # open[1]


def test_favorable_barrier_first():
    # rising: exec=open[1]=100, favorable +2% (>=102) hit at some fwd bar; adverse -1% never
    o = [100, 100, 101, 102, 103]
    h = [100, 100.5, 101.6, 102.6, 103.6]
    low = [99.9, 99.8, 100.9, 101.9, 102.9]
    c = [100, 100.4, 101.4, 102.4, 103.4]
    r = compute_path_outcomes(_bars(o, h, low, c), [0], horizon_bars=3,
                              favorable_barrier=0.02, adverse_barrier=0.01)
    assert bool(r["fav_hit"][0]) is True
    assert bool(r["adv_hit"][0]) is False
    assert r["first_barrier"][0] == "favorable"
    assert r["mfe"][0] > 0
    assert bool(r["stop_hit"][0]) is False


def test_adverse_barrier_and_stop():
    # falling: exec=100, lows breach -1% adverse and -0.5% stop
    o = [100, 100, 99.3, 98.5, 97.5]
    h = [100, 100.2, 99.6, 98.9, 98.0]
    low = [99.9, 99.4, 98.9, 98.0, 97.0]
    c = [100, 99.5, 99.0, 98.2, 97.2]
    r = compute_path_outcomes(_bars(o, h, low, c), [0], horizon_bars=3,
                              favorable_barrier=0.02, adverse_barrier=0.01)
    assert bool(r["adv_hit"][0]) is True
    assert r["first_barrier"][0] == "adverse"
    assert bool(r["stop_hit"][0]) is True
    assert r["mae"][0] < 0


def test_timeout_when_neither_barrier():
    # flat within +/-0.5%: exec=100, no barrier hit within horizon
    o = [100, 100, 100.1, 99.95, 100.05]
    h = [100, 100.2, 100.25, 100.1, 100.2]
    low = [99.9, 99.85, 99.9, 99.8, 99.9]
    c = [100, 100.0, 100.0, 100.0, 100.0]
    r = compute_path_outcomes(_bars(o, h, low, c), [0], horizon_bars=3,
                              favorable_barrier=0.02, adverse_barrier=0.01)
    assert r["first_barrier"][0] == "timeout"
    assert bool(r["fav_hit"][0]) is False
    assert bool(r["adv_hit"][0]) is False


def test_same_bar_ambiguity_resolves_adverse():
    # fwd bar whose [low,high] spans BOTH barriers -> conservative adverse + ambiguous flag
    # exec bar (index 1) spans BOTH barriers: high +3% and low -2%
    o = [100, 100, 100]
    h = [100, 103.0, 100.2]     # exec-bar high hits +2%
    low = [99.9, 98.0, 99.9]    # same (exec) bar low hits -1%
    c = [100, 100.0, 100.0]
    r = compute_path_outcomes(_bars(o, h, low, c), [0], horizon_bars=1,
                              favorable_barrier=0.02, adverse_barrier=0.01)
    assert r["first_barrier"][0] == "adverse"
    assert bool(r["barrier_ambiguous"][0]) is True


def test_censoring_no_execution_bar():
    b = _bars([100, 101], [100, 101.5], [99.5, 100.5], [100.8, 101.2])
    r = compute_path_outcomes(b, [1], horizon_bars=2, favorable_barrier=0.02, adverse_barrier=0.01)
    assert bool(r["valid"][0]) is False
    assert r["censored_reason"][0] == "no_execution_bar"


def test_censoring_insufficient_horizon():
    b = _bars([100, 101, 102], [100, 101.5, 102.5], [99.5, 100.5, 101.5], [100.8, 101.2, 102.2])
    r = compute_path_outcomes(b, [0], horizon_bars=10, favorable_barrier=0.02, adverse_barrier=0.01)
    assert bool(r["valid"][0]) is False
    assert r["censored_reason"][0] == "insufficient_horizon"


def test_resolved_net_matches_resolve_exit():
    from cengine.alpha.portfolio_replay import resolve_exit
    o = [100, 100, 99.3, 98.5, 97.5, 97.0]
    h = [100, 100.2, 99.6, 98.9, 98.0, 97.4]
    low = [99.9, 99.4, 98.9, 98.0, 97.0, 96.5]
    c = [100, 99.5, 99.0, 98.2, 97.2, 97.0]
    b = _bars(o, h, low, c)
    r = compute_path_outcomes(b, [0], horizon_bars=4, favorable_barrier=0.02,
                              adverse_barrier=0.01, cost_frac=0.0004)
    ref = resolve_exit(b, 0, cost_frac=0.0004, protective_stop=0.005, emergency_stop=0.03, max_hold=4)
    assert ref is not None
    assert abs(r["resolved_net_return"][0] - ref[3]) < 1e-12


def test_session_crossing_flag():
    # two bars in day A, forward bar in day B (ns ~ 1 day apart) -> session_crossed True
    day = 24 * 3600 * 1_000_000_000
    ts = [0, 60_000_000_000, day + 0]          # exec bar (idx1) day A, horizon-end bar (idx2) day B
    b = _bars([100, 100, 100], [100, 100.5, 101], [99.9, 99.8, 99.9], [100, 100.2, 100.5], ts=ts)
    r = compute_path_outcomes(b, [0], horizon_bars=2, favorable_barrier=0.02, adverse_barrier=0.01)
    assert bool(r["session_crossed"][0]) is True


def test_batch_entries_shapes():
    rng = np.random.default_rng(0)
    n = 300
    c = 100 + np.cumsum(rng.normal(0, 0.1, n))
    o = c + rng.normal(0, 0.02, n)
    h = np.maximum(o, c) + np.abs(rng.normal(0, 0.05, n))
    low = np.minimum(o, c) - np.abs(rng.normal(0, 0.05, n))
    b = _bars(o, h, low, c)
    entries = list(range(0, n - 10, 7))
    r = compute_path_outcomes(b, entries, horizon_bars=5, favorable_barrier=0.01, adverse_barrier=0.005)
    for k in r:
        assert len(r[k]) == len(entries), k
