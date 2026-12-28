"""§5 — persistent minute-level event-driven simulation kernel.

Verifies the invariants the directive stresses: PERSISTENT account/position/reservation state across
events (not reconstructed per order), NO same-bar look-ahead (an order decided after observing bar t
executes against bar t+1), reservation-aware acceptance, partial fills shrinking reservations, T+N
settlement (unsettled -> settled), deterministic replay, and adaptive multi-session holding (no
forced end-of-day liquidation).
"""
from __future__ import annotations

from cengine.profit_funded.simulation.contracts import BarEvent
from cengine.profit_funded.simulation.kernel import (
    SimulationKernel,
    SubmitRequest,
)
from cengine.quantity import Quantity

SCALE = 1_000_000_000


def _bars(prices):
    out = []
    for i, p in enumerate(prices):
        t = int(round(p * 10_000))
        out.append(BarEvent(ts_ns=i + 1, open_ticks=t, high_ticks=int(t * 1.01),
                            low_ticks=int(t * 0.99), close_ticks=t, volume=10_000))
    return out


def test_no_same_bar_lookahead_order_fills_next_bar():
    # decide to BUY after observing bar 0 (price 100); it must fill against bar 1 (price 110), the
    # NEXT bar — never the same bar it was decided on.
    bars = {"AAPL": _bars([100, 110, 120])}
    fills = []

    def decide(rt, t, ctx):
        if t == 0 and not rt.has_position("AAPL"):
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(1), order_type="market")]
        return []

    k = SimulationKernel(starting_equity_dollars=10_000.0, settle_sessions=1)
    k.run(bars, decide, on_fill=lambda o, px, q: fills.append((o.submit_index, px)))
    assert fills, "order should fill"
    submit_idx, fill_px = fills[0]
    assert submit_idx == 0                  # decided on bar 0
    assert fill_px >= 110 * 10_000          # filled at bar 1 open (110), not bar 0 (100)


def test_persistent_state_across_events():
    # a position opened early persists and marks across many later bars (state not reset per order)
    bars = {"AAPL": _bars([100, 100, 100, 100, 100])}

    def decide(rt, t, ctx):
        if t == 0:
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(2), order_type="market")]
        return []

    k = SimulationKernel(starting_equity_dollars=10_000.0)
    result = k.run(bars, decide)
    assert result.final_position_shares("AAPL") == 2       # still held at the end (multi-session)
    assert result.n_equity_points == 5


def test_partial_fill_shrinks_reservation_and_fills_remainder():
    # a 10-share order against thin liquidity partially fills, then completes next bar
    bars = {"AAPL": _bars([100, 100, 100, 100, 100])}   # enough bars for 10sh @ 4/bar

    def decide(rt, t, ctx):
        if t == 0:
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(10), order_type="market")]
        return []

    k = SimulationKernel(starting_equity_dollars=10_000.0, max_fill_shares_per_bar=4)
    result = k.run(bars, decide)
    # 10 shares over 4/bar -> fully filled by bar's end of horizon; reservation fully released
    assert result.final_position_shares("AAPL") == 10
    assert result.open_reservation_count() == 0


def test_settlement_unsettled_then_settled():
    # sell proceeds are unsettled for settle_sessions, then settle
    bars = {"AAPL": _bars([100, 100, 100, 100])}

    def decide(rt, t, ctx):
        if t == 0:
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(5), order_type="market")]
        if t == 1:
            return [SubmitRequest("AAPL", "sell", Quantity.from_shares(5), order_type="market")]
        return []

    # settle_sessions=1: sell fills at t=2, proceeds settle at t=3 (within the 4-bar horizon)
    k = SimulationKernel(starting_equity_dollars=10_000.0, settle_sessions=1)
    result = k.run(bars, decide)
    # after the sell settles, all cash is settled again and position is flat
    assert result.final_position_shares("AAPL") == 0
    assert result.final_unsettled_cash_ticks() == 0        # fully settled by end


def test_limit_order_only_fills_through_limit():
    # a buy limit at 95 must NOT fill while the market trades at 100+, but fills if it trades down
    bars = {"AAPL": _bars([100, 90, 90])}

    def decide(rt, t, ctx):
        if t == 0:
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(1), order_type="limit",
                                  limit_ticks=95 * 10_000)]
        return []

    k = SimulationKernel(starting_equity_dollars=10_000.0)
    result = k.run(bars, decide)
    assert result.final_position_shares("AAPL") == 1       # filled when price fell through 95


def test_cancellation_releases_reservation():
    bars = {"AAPL": _bars([100, 90, 90])}

    def decide(rt, t, ctx):
        if t == 0:
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(1), order_type="limit",
                                  limit_ticks=80 * 10_000, client_order_id="o1")]  # never fills
        if t == 1:
            return [SubmitRequest.cancel("o1")]
        return []

    k = SimulationKernel(starting_equity_dollars=10_000.0)
    result = k.run(bars, decide)
    assert result.final_position_shares("AAPL") == 0
    assert result.open_reservation_count() == 0            # cancel released the reservation


def test_deterministic_replay():
    bars = {"AAPL": _bars([100, 110, 105, 115, 120])}

    def decide(rt, t, ctx):
        if t in (0, 2):
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(1), order_type="market")]
        return []

    r1 = SimulationKernel(starting_equity_dollars=10_000.0).run(bars, decide)
    r2 = SimulationKernel(starting_equity_dollars=10_000.0).run(bars, decide)
    assert r1.final_equity_ticks == r2.final_equity_ticks
    assert r1.n_fills == r2.n_fills


def test_native_risk_gate_consulted_with_persistent_buying_power():
    import pytest
    pytest.importorskip("_cengine_native")
    from cengine.backtesting.risk_gate import SimulatedRiskGate
    # tiny account: a 100-share buy @ $100 = $10k notional must be rejected by the native engine
    bars = {"AAPL": _bars([100, 100, 100])}

    def decide(rt, t, ctx):
        if t == 0:
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(100), order_type="market")]
        return []

    k = SimulationKernel(starting_equity_dollars=500.0, risk_gate=SimulatedRiskGate())
    result = k.run(bars, decide)
    assert result.final_position_shares("AAPL") == 0        # rejected: no position acquired
    assert result.open_reservation_count() == 0


def test_buy_stop_fills_only_through_trigger():
    # buy-stop @105: no fill while price stays below; fills once a bar trades up through 105.
    bars = {"AAPL": _bars([100, 103, 106, 106])}

    def decide(rt, t, ctx):
        if t == 0:
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(1), order_type="stop",
                                  stop_ticks=105 * 10_000)]
        return []

    k = SimulationKernel(starting_equity_dollars=10_000.0)
    fills = []
    result = k.run(bars, decide, on_fill=lambda o, px, q: fills.append(px))
    assert result.final_position_shares("AAPL") == 1
    assert fills and fills[0] >= 105 * 10_000       # filled at/above the trigger, never below


def test_buy_stop_never_fills_if_trigger_unreached():
    bars = {"AAPL": _bars([100, 99, 98, 97])}

    def decide(rt, t, ctx):
        if t == 0:
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(1), order_type="stop",
                                  stop_ticks=110 * 10_000, client_order_id="o1")]
        return []

    result = SimulationKernel(starting_equity_dollars=10_000.0).run(bars, decide)
    assert result.final_position_shares("AAPL") == 0
    assert result.open_reservation_count() == 1     # still resting (never triggered, not cancelled)


def test_protective_sell_stop_fills_through_trigger():
    # enter long, then a protective sell-stop that triggers when price falls through it.
    bars = {"AAPL": _bars([100, 100, 100, 92, 92])}

    def decide(rt, t, ctx):
        if t == 0:
            return [SubmitRequest("AAPL", "buy", Quantity.from_shares(1), order_type="market")]
        if t == 1:
            return [SubmitRequest("AAPL", "sell", Quantity.from_shares(1), order_type="stop",
                                  stop_ticks=95 * 10_000)]
        return []

    result = SimulationKernel(starting_equity_dollars=10_000.0).run(bars, decide)
    assert result.final_position_shares("AAPL") == 0   # protective stop closed the position
