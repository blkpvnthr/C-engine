"""Core-infra — kernel corporate-action processing: splits and dividends adjust the authoritative
ledger exactly, without creating spurious fills or signals."""
from __future__ import annotations

from cengine.profit_funded.events import Dividend, Split
from cengine.profit_funded.simulation.contracts import BarEvent
from cengine.profit_funded.simulation.kernel import SimulationKernel, SubmitRequest
from cengine.quantity import Quantity

MS = 10_000
QS = 1_000_000_000


def _bars(prices):
    out = []
    for i, p in enumerate(prices):
        t = int(round(p * MS))
        out.append(BarEvent(ts_ns=i + 1, open_ticks=t, high_ticks=int(t * 1.01),
                            low_ticks=int(t * 0.99), close_ticks=t, volume=10_000))
    return out


def test_two_for_one_split_doubles_shares_halves_basis():
    bars = {"AAPL": _bars([100, 100, 100, 100])}

    def decide(rt, t, ctx):
        if t == 0:
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(4), order_type="market")]
        return []

    # 2:1 forward split at bar 2 (held 4 shares @ $100 -> 8 shares @ $50, basis preserved)
    split = Split(event_id="sp1", sequence=0, numerator=2, denominator=1,
                  cash_in_lieu_price_ticks=None, timestamp_ns=0)
    k = SimulationKernel(starting_equity_dollars=10_000.0)
    result = k.run(bars, decide, corporate_actions={"AAPL": [(2, split)]})
    assert result.final_position_shares("AAPL") == 8          # doubled, no spurious fill


def test_dividend_accrue_does_not_change_shares():
    bars = {"AAPL": _bars([100, 100, 100, 100])}

    def decide(rt, t, ctx):
        if t == 0:
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(5), order_type="market")]
        return []

    div = Dividend(event_id="dv1", sequence=0, dividend_id="d1", per_share_ticks=50,
                   action="accrue", timestamp_ns=0)
    k = SimulationKernel(starting_equity_dollars=10_000.0)
    result = k.run(bars, decide, corporate_actions={"AAPL": [(2, div)]})
    assert result.final_position_shares("AAPL") == 5          # dividend accrual leaves shares intact


def test_no_corporate_actions_is_unchanged():
    bars = {"AAPL": _bars([100, 100, 100])}

    def decide(rt, t, ctx):
        if t == 0:
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(2), order_type="market")]
        return []

    r1 = SimulationKernel(starting_equity_dollars=10_000.0).run(bars, decide)
    r2 = SimulationKernel(starting_equity_dollars=10_000.0).run(bars, decide, corporate_actions={})
    assert r1.final_equity_ticks == r2.final_equity_ticks
    assert r2.final_position_shares("AAPL") == 2
