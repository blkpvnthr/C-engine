"""§8/§9 — integrated lifecycle simulation: the episode runner drives the UnifiedLifecyclePolicy
(the real PF3-PF7 intelligence) over historical bars, applying each recommendation through the
authoritative ledger (and native risk gate when provided), with full per-decision instrumentation
and NO arbitrary end-of-day liquidation. Positions carry across sessions."""
from __future__ import annotations

import pandas as pd

from cengine.profit_funded.simulation.contracts import BarEvent
from cengine.profit_funded.simulation.lifecycle_episode import run_lifecycle_episode


def _bars(n, base, amp, drift, phase):
    import math
    out = []
    for i in range(n):
        mid = base * (1 + drift * i / n) + amp * math.sin(phase + i * 0.35)
        o = mid * 0.999
        c = mid * 1.002 if math.sin(phase + i * 0.35) >= 0 else mid * 0.997
        hi = max(o, c) * 1.005
        lo = min(o, c) * 0.995
        out.append(BarEvent(ts_ns=i + 1, open_ticks=int(o * 10_000), high_ticks=int(hi * 10_000),
                            low_ticks=int(lo * 10_000), close_ticks=int(c * 10_000), volume=1000))
    return out


def test_episode_runs_and_exercises_multiple_stages(tmp_path):
    bars = {"AAPL": _bars(120, 100, 25, 0.4, 0.0),
            "MSFT": _bars(120, 200, 40, 0.2, 1.0)}
    bench = _bars(120, 100, 25, 0.4, 0.0)
    out = tmp_path / "ep"
    run_lifecycle_episode(
        str(out), account_id="EP", starting_equity_dollars=50_000.0, symbol_bars=bars,
        benchmark_bars=bench, git_commit="c", created_ns=1, allow_fractional=True)
    # artifacts + instrumentation present
    assert (out / "metrics.json").exists()
    assert (out / "lifecycle_decisions.parquet").exists()
    dec = pd.read_parquet(out / "lifecycle_decisions.parquet")
    # a genuine integrated run exercises more than tester-entry: at least 2 distinct action stages
    applied = dec[dec["applied"]]
    assert set(applied["stage"]) & {"tester", "scale", "harvest", "protect", "reload"}
    assert len(set(applied["stage"])) >= 2
    # every decision row carries the §9 economic record
    for col in ("ts_ns", "symbol", "stage", "action", "applied", "reason",
                "theoretical_average_before", "exposure_after", "cash_after",
                "realized_after", "unrealized_after"):
        assert col in dec.columns


def test_episode_has_no_forced_end_of_day_liquidation(tmp_path):
    # A steadily rising series -> the policy should hold core exposure to the end, NOT be
    # force-flattened on the final bar.
    bars = {"AAPL": _bars(80, 100, 5, 0.8, 0.0)}
    bench = _bars(80, 100, 5, 0.8, 0.0)
    out = tmp_path / "noeod"
    run_lifecycle_episode(str(out), account_id="H", starting_equity_dollars=20_000.0,
                          symbol_bars=bars, benchmark_bars=bench, git_commit="c", created_ns=1,
                          allow_fractional=True)
    dec = pd.read_parquet(out / "lifecycle_decisions.parquet")
    last_ts = dec["ts_ns"].max()
    final = dec[dec["ts_ns"] == last_ts]
    # no mandatory/forced liquidation appears purely because it is the last bar
    assert not ((final["stage"] == "mandatory_exit").any())


def test_episode_deterministic_replay(tmp_path):
    bars = {"AAPL": _bars(60, 100, 20, 0.3, 0.0)}
    bench = _bars(60, 100, 20, 0.3, 0.0)
    kw = dict(account_id="D", starting_equity_dollars=10_000.0, symbol_bars=bars,
              benchmark_bars=bench, git_commit="c", created_ns=1, allow_fractional=True)
    r1 = run_lifecycle_episode(str(tmp_path / "a"), **kw)
    r2 = run_lifecycle_episode(str(tmp_path / "b"), **kw)
    assert r1["final_equity_ticks"] == r2["final_equity_ticks"]
    assert r1["n_decisions"] == r2["n_decisions"]
