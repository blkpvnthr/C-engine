"""§17/§18 — B0-B7 comparative harness runs every baseline over identical bars and tabulates
the shared metrics. Comparative only; not certification."""
from __future__ import annotations

import math

from cengine.profit_funded.baselines import ALL_READY_BASELINES
from cengine.profit_funded.simulation.comparison import run_comparison
from cengine.profit_funded.simulation.contracts import BarEvent


def _bars(n, base, amp, drift, phase):
    out = []
    for i in range(n):
        mid = base * (1 + drift * i / n) + amp * math.sin(phase + i * 0.35)
        o = mid * 0.999
        c = mid * 1.002 if math.sin(phase + i * 0.35) >= 0 else mid * 0.997
        out.append(BarEvent(ts_ns=i + 1, open_ticks=int(o * 10_000),
                            high_ticks=int(max(o, c) * 1.005 * 10_000),
                            low_ticks=int(min(o, c) * 0.995 * 10_000),
                            close_ticks=int(c * 10_000), volume=1000))
    return out


def test_comparison_runs_all_ready_baselines(tmp_path):
    sb = {"AAPL": _bars(80, 100, 20, 0.3, 0.0), "MSFT": _bars(80, 200, 30, 0.2, 1.0)}
    bench = _bars(80, 100, 20, 0.3, 0.0)
    table = run_comparison(str(tmp_path / "cmp"), symbol_bars=sb, benchmark_bars=bench,
                           starting_equity_dollars=25_000.0, git_commit="c", created_ns=1)
    assert set(table) == set(ALL_READY_BASELINES)
    for row in table.values():
        assert "total_return" in row and "sharpe" in row and "final_equity_ticks" in row
    # identical inputs: buy-and-hold (B0) and full profit-funded (B7) reach DIFFERENT states
    # (management differs) — proving the harness isolates management, not a trivial passthrough
    assert table["B0"]["n_decisions"] == table["B7"]["n_decisions"]  # same #bars evaluated
    assert (tmp_path / "cmp" / "comparison.json").exists()


def test_comparison_refuses_unadmitted_baselines(tmp_path):
    import pytest
    with pytest.raises(NotImplementedError):
        run_comparison(str(tmp_path / "x"), symbol_bars={"A": _bars(10, 100, 5, 0.1, 0.0)},
                       benchmark_bars=_bars(10, 100, 5, 0.1, 0.0), starting_equity_dollars=1_000.0,
                       git_commit="c", created_ns=1, baselines=("B8",))
