"""Kernel-decider comparison harness — all strategies compete over the SAME persistent kernel on
identical bars. Comparative only; not certification."""
from __future__ import annotations

import math

from cengine.profit_funded.simulation.contracts import BarEvent
from cengine.profit_funded.simulation.kernel_comparison import (
    run_kernel_comparison,
    standard_decider_set,
)


def _bars(n, base, amp, drift, phase):
    out = []
    for i in range(n):
        mid = base * (1 + drift * i / n) + amp * math.sin(phase + i * 0.35)
        o = mid * 0.999
        up = math.sin(phase + i * 0.35) >= 0
        c = mid * 1.003 if up else mid * 0.997
        out.append(BarEvent(ts_ns=i + 1, open_ticks=int(o * 10_000),
                            high_ticks=int(max(o, c) * 1.006 * 10_000),
                            low_ticks=int(min(o, c) * 0.994 * 10_000),
                            close_ticks=int(c * 10_000), volume=20_000 if up else 8_000))
    return out


def test_standard_set_runs_all_strategies_over_kernel(tmp_path):
    sb = {"AAPL": _bars(120, 100, 18, 0.5, 0.0), "MSFT": _bars(120, 200, 30, 0.3, 1.0)}
    bench = _bars(120, 100, 18, 0.5, 0.0)
    table = run_kernel_comparison(sb, starting_equity_dollars=50_000.0,
                                  deciders=standard_decider_set(sb), benchmark_bars=bench,
                                  out_dir=tmp_path / "cmp")
    for name in ("B0", "B7", "STV-003", "PBM-004", "PBM-stop"):
        assert name in table
        assert "final_equity" in table[name] and "sharpe" in table[name]
    assert "_benchmark_buy_hold" in table
    assert (tmp_path / "cmp" / "comparison_kernel.json").exists()


def test_kernel_comparison_deterministic():
    sb = {"AAPL": _bars(80, 100, 20, 0.4, 0.0)}
    d1 = run_kernel_comparison(sb, starting_equity_dollars=10_000.0,
                               deciders={"PBM-004": standard_decider_set(sb)["PBM-004"]})
    d2 = run_kernel_comparison(sb, starting_equity_dollars=10_000.0,
                               deciders={"PBM-004": standard_decider_set(sb)["PBM-004"]})
    assert d1["PBM-004"]["final_equity"] == d2["PBM-004"]["final_equity"]


def test_identical_bars_isolate_strategy_b0_vs_b7_differ_or_equal_validly():
    # B0 (buy&hold) and B7 (full profit-funded) run over identical bars -> both produce a table row
    # with the same observation count basis; the harness isolates the strategy, not the data.
    sb = {"AAPL": _bars(100, 100, 15, 0.4, 0.0)}
    table = run_kernel_comparison(sb, starting_equity_dollars=10_000.0,
                                  deciders=standard_decider_set(sb))
    assert "B0" in table and "B7" in table
    assert isinstance(table["B0"]["final_equity"], float)
