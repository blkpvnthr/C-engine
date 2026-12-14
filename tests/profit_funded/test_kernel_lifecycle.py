"""§10 — the complete UnifiedLifecyclePolicy runs inside the persistent minute-level kernel and
naturally exercises lifecycle actions (no fabrication)."""
from __future__ import annotations

import math

from cengine.profit_funded.simulation.contracts import BarEvent
from cengine.profit_funded.simulation.kernel import SimulationKernel
from cengine.profit_funded.simulation.kernel_lifecycle import make_lifecycle_decider


def _bars(n, base, amp, drift, phase):
    out = []
    for i in range(n):
        mid = base * (1 + drift * i / n) + amp * math.sin(phase + i * 0.35)
        o = mid * 0.999
        c = mid * 1.002 if math.sin(phase + i * 0.35) >= 0 else mid * 0.997
        out.append(BarEvent(ts_ns=i + 1, open_ticks=int(o * 10_000),
                            high_ticks=int(max(o, c) * 1.005 * 10_000),
                            low_ticks=int(min(o, c) * 0.995 * 10_000),
                            close_ticks=int(c * 10_000), volume=10_000))
    return out


def test_lifecycle_policy_runs_over_persistent_kernel():
    sb = {"AAPL": _bars(120, 100, 25, 0.4, 0.0), "MSFT": _bars(120, 200, 40, 0.2, 1.0)}
    decide = make_lifecycle_decider(sb, fractionable=True)
    k = SimulationKernel(starting_equity_dollars=50_000.0)
    fills = []
    result = k.run(sb, decide, on_fill=lambda o, px, q: fills.append(o.side))
    # the integrated run transacts (enters positions) and ends with a defined equity
    assert len(fills) > 0
    assert result.n_equity_points == 120
    assert result.final_equity_ticks > 0


def test_lifecycle_kernel_deterministic():
    sb = {"AAPL": _bars(60, 100, 20, 0.3, 0.0)}
    r1 = SimulationKernel(starting_equity_dollars=10_000.0).run(sb, make_lifecycle_decider(sb))
    r2 = SimulationKernel(starting_equity_dollars=10_000.0).run(sb, make_lifecycle_decider(sb))
    assert r1.final_equity_ticks == r2.final_equity_ticks
