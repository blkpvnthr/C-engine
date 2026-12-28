"""PBM-M04 — Pin-Bar-Magic-gated entries managed by the profit-funded lifecycle over the persistent
kernel. Verifies the integrated strategy runs deterministically and transacts on a trend with
injected pin-bar pullbacks. No economic claim."""
from __future__ import annotations

from cengine.profit_funded.simulation.contracts import BarEvent
from cengine.profit_funded.simulation.kernel import SimulationKernel
from cengine.profit_funded.strategies.pbm_lifecycle import make_pbm004_decider

MS = 10_000


def _trend_with_pins(n=140, start=100.0, step=0.4):
    """Rising trend (warms SMA50 + bullish fan) with periodic bullish pin bars that pierce the
    fast EMA (long lower wick, close back above) — the PBM long-entry confluence."""
    bars = []
    px = start
    for i in range(n):
        prev = px
        px = prev + step
        if i >= 60 and i % 12 == 0:
            # pin+pierce bar: deep lower wick dipping below the (lagging) fast EMA, close up
            o = prev + 0.1
            c = prev + 0.15
            lo = prev - 3.0
            h = c + 0.1
        else:
            o = prev
            c = px
            h = max(o, c) + 0.1
            lo = min(o, c) - 0.1
        bars.append(BarEvent(ts_ns=i + 1, open_ticks=int(o * MS), high_ticks=int(h * MS),
                             low_ticks=int(lo * MS), close_ticks=int(c * MS), volume=10_000))
    return bars


def test_pbm004_runs_and_transacts_over_kernel():
    sb = {"AAPL": _trend_with_pins()}
    fills = []
    k = SimulationKernel(starting_equity_dollars=50_000.0)
    result = k.run(sb, make_pbm004_decider(sb, fractionable=True),
                   on_fill=lambda o, px, q: fills.append(o.side))
    assert result.n_equity_points == 140
    assert len(fills) > 0                       # PBM-gated lifecycle actually transacts
    assert result.final_equity_ticks > 0


def test_pbm004_deterministic():
    sb = {"AAPL": _trend_with_pins(120)}
    r1 = SimulationKernel(starting_equity_dollars=10_000.0).run(sb, make_pbm004_decider(sb))
    r2 = SimulationKernel(starting_equity_dollars=10_000.0).run(sb, make_pbm004_decider(sb))
    assert r1.final_equity_ticks == r2.final_equity_ticks
    assert r1.n_fills == r2.n_fills


def test_pbm004_long_only_never_shorts():
    # even on a down-trending series, PBM-004 never opens a short (strictly long-only)
    down = []
    px = 200.0
    for i in range(120):
        px -= 0.4
        down.append(BarEvent(ts_ns=i + 1, open_ticks=int((px + 0.3) * MS),
                             high_ticks=int((px + 0.4) * MS), low_ticks=int((px - 0.1) * MS),
                             close_ticks=int(px * MS), volume=10_000))
    sb = {"AAPL": down}
    k = SimulationKernel(starting_equity_dollars=10_000.0)
    result = k.run(sb, make_pbm004_decider(sb))
    assert result.final_position_shares("AAPL") >= 0   # never negative (no shorts)


def test_pbm003_peao_concurrency_cap_limits_open_positions():
    """PBM-003: a 1-position PEAO policy must prevent PBM-004 from holding multiple simultaneous
    positions across symbols (equity-conditioned portfolio concurrency)."""
    from cengine.peao.policy import (
        EquityConditionedPolicy,
        MandatoryConstraints,
        PolicyCoefficients,
    )
    one_pos = EquityConditionedPolicy(
        account_id="t", version=1, created_ns=0,
        coefficients=PolicyCoefficients(positions_small=1.0, positions_large=1.0),
        constraints=MandatoryConstraints())
    sb = {"A": _trend_with_pins(140), "B": _trend_with_pins(140), "C": _trend_with_pins(140)}
    k = SimulationKernel(starting_equity_dollars=50_000.0)
    result = k.run(sb, make_pbm004_decider(sb, peao_policy=one_pos, fractionable=True))
    open_positions = sum(1 for s in sb if result.final_position_shares(s) > 0)
    assert open_positions <= 1          # concurrency cap honored
