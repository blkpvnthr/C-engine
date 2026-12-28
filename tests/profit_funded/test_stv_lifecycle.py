"""STV-003 — SuperTrend-gated entries managed by the profit-funded lifecycle over the persistent
kernel. Verifies the integrated strategy runs deterministically and transacts."""
from __future__ import annotations

import math

from cengine.profit_funded.simulation.contracts import BarEvent
from cengine.profit_funded.simulation.kernel import SimulationKernel
from cengine.profit_funded.strategies.stv_lifecycle import make_stv003_decider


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
                            close_ticks=int(c * 10_000),
                            volume=30_000 if up else 8_000))   # whale volume on up-bars
    return out


def test_stv003_runs_and_transacts_over_kernel():
    sb = {"AAPL": _bars(160, 100, 18, 0.5, 0.0), "MSFT": _bars(160, 200, 30, 0.3, 1.0)}
    fills = []
    k = SimulationKernel(starting_equity_dollars=50_000.0)
    result = k.run(sb, make_stv003_decider(sb, fractionable=True),
                   on_fill=lambda o, px, q: fills.append(o.side))
    assert result.n_equity_points == 160
    assert len(fills) > 0                       # SuperTrend-gated lifecycle actually transacts
    assert result.final_equity_ticks > 0


def test_stv003_deterministic():
    sb = {"AAPL": _bars(80, 100, 20, 0.4, 0.0)}
    r1 = SimulationKernel(starting_equity_dollars=10_000.0).run(sb, make_stv003_decider(sb))
    r2 = SimulationKernel(starting_equity_dollars=10_000.0).run(sb, make_stv003_decider(sb))
    assert r1.final_equity_ticks == r2.final_equity_ticks
    assert r1.n_fills == r2.n_fills
