"""PBM-M03 execution — faithful Pin-Bar-Magic stop-entry + protective-stop over the persistent
kernel. Verifies it opens positions via buy-stops on PBM signals, never shorts, is deterministic,
and the protective sell-stop closes a long on a crash through the stop."""
from __future__ import annotations

from cengine.profit_funded.simulation.contracts import BarEvent
from cengine.profit_funded.simulation.kernel import SimulationKernel
from cengine.profit_funded.strategies.pbm_execution import make_pbm_stop_entry_decider

MS = 10_000


def _trend_with_pins(n=140, start=100.0, step=0.4, crash_at=None):
    bars = []
    px = start
    for i in range(n):
        prev = px
        px = prev + step
        if crash_at is not None and i >= crash_at:
            o = prev
            c = prev - 8.0            # sustained crash -> trades through protective stops
            h = o + 0.1
            lo = c - 0.2
        elif i >= 60 and i % 12 == 0:
            o, c, lo, h = prev + 0.1, prev + 0.15, prev - 3.0, prev + 0.25
        else:
            o, c = prev, px
            h, lo = max(o, c) + 0.1, min(o, c) - 0.1
        bars.append(BarEvent(ts_ns=i + 1, open_ticks=int(o * MS), high_ticks=int(h * MS),
                             low_ticks=int(lo * MS), close_ticks=int(c * MS), volume=10_000))
    return bars


def test_pbm_stop_entry_opens_positions():
    sb = {"AAPL": _trend_with_pins()}
    fills = []
    k = SimulationKernel(starting_equity_dollars=50_000.0)
    result = k.run(sb, make_pbm_stop_entry_decider(sb, fractionable=True),
                   on_fill=lambda o, px, q: fills.append(o.side))
    assert result.n_equity_points == 140
    assert "buy" in fills                       # buy-stop entries triggered and filled


def test_pbm_stop_entry_deterministic():
    sb = {"AAPL": _trend_with_pins(120)}
    r1 = SimulationKernel(starting_equity_dollars=10_000.0).run(sb, make_pbm_stop_entry_decider(sb))
    r2 = SimulationKernel(starting_equity_dollars=10_000.0).run(sb, make_pbm_stop_entry_decider(sb))
    assert r1.final_equity_ticks == r2.final_equity_ticks and r1.n_fills == r2.n_fills


def test_protective_stop_closes_on_crash():
    # uptrend that opens a position, then a sustained crash -> protective sell-stop must flatten it
    sb = {"AAPL": _trend_with_pins(120, crash_at=90)}
    k = SimulationKernel(starting_equity_dollars=50_000.0)
    result = k.run(sb, make_pbm_stop_entry_decider(sb, fractionable=True))
    assert result.final_position_shares("AAPL") == 0        # protective stop (or recross) flattened


def test_pbm_stop_entry_never_shorts():
    # a pure downtrend: no long signal, no short ever opened
    down = []
    px = 200.0
    for i in range(120):
        px -= 0.4
        down.append(BarEvent(ts_ns=i + 1, open_ticks=int((px + 0.3) * MS),
                             high_ticks=int((px + 0.4) * MS), low_ticks=int((px - 0.1) * MS),
                             close_ticks=int(px * MS), volume=10_000))
    result = SimulationKernel(starting_equity_dollars=10_000.0).run(
        {"AAPL": down}, make_pbm_stop_entry_decider({"AAPL": down}))
    assert result.final_position_shares("AAPL") == 0
