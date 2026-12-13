"""PF2 — persistent position lifecycle state machine (recommendation-only, replay-deterministic)."""
from __future__ import annotations

import pytest

from cengine.profit_funded import (
    MONEY_SCALE,
    Fill,
    IllegalTransition,
    LifecycleSignal,
    LifecycleState,
    PositionLifecycle,
)
from cengine.quantity import Quantity


def _buy(seq, shares, dollars, eid=None):
    return Fill(event_id=eid or f"b{seq}", sequence=seq, side="buy",
                quantity=Quantity.from_shares(shares), price_ticks=dollars * MONEY_SCALE)


def _sell(seq, shares, dollars, eid=None):
    return Fill(event_id=eid or f"s{seq}", sequence=seq, side="sell",
                quantity=Quantity.from_shares(shares), price_ticks=dollars * MONEY_SCALE)


def _sig(seq, signal, eid=None):
    return LifecycleSignal(event_id=eid or f"g{seq}", sequence=seq, signal=signal, reason=signal)


def test_new_lifecycle_starts_as_candidate():
    lc = PositionLifecycle("AAPL")
    assert lc.state is LifecycleState.CANDIDATE
    assert lc.ledger.remaining_quantity == Quantity.from_shares(0)


def test_first_entry_fill_moves_to_tester():
    lc = PositionLifecycle("AAPL")
    lc.apply(_buy(1, 5, 10))
    assert lc.state is LifecycleState.TESTER
    assert lc.ledger.remaining_quantity == Quantity.from_shares(5)


def test_canonical_scale_harvest_reload_cycle():
    lc = PositionLifecycle("AAPL")
    lc.apply(_buy(1, 5, 10))                         # -> TESTER
    lc.apply(_sig(2, "confirm"))                     # -> CONFIRMING
    assert lc.state is LifecycleState.CONFIRMING
    lc.apply(_buy(3, 5, 11))                         # add -> SCALING
    assert lc.state is LifecycleState.SCALING
    lc.apply(_sig(4, "core"))                        # -> CORE_HOLDING
    assert lc.state is LifecycleState.CORE_HOLDING
    lc.apply(_sell(5, 4, 20))                        # profitable trim -> PROFIT_HARVESTING
    assert lc.state is LifecycleState.PROFIT_HARVESTING
    lc.apply(_sig(6, "pullback"))                    # -> PULLBACK_MONITORING
    assert lc.state is LifecycleState.PULLBACK_MONITORING
    lc.apply(_sig(7, "reload_arm"))
    lc.apply(_buy(8, 3, 12))                         # reload buy -> RELOADING
    assert lc.state is LifecycleState.RELOADING


def test_full_liquidation_transitions_to_closed():
    lc = PositionLifecycle("AAPL")
    lc.apply(_buy(1, 10, 10))
    lc.apply(_sell(2, 10, 12))
    assert lc.state is LifecycleState.CLOSED
    assert lc.ledger.is_closed


def test_invalidation_signal_from_any_active_state():
    lc = PositionLifecycle("AAPL")
    lc.apply(_buy(1, 10, 10))
    lc.apply(_sig(2, "invalidate"))
    assert lc.state is LifecycleState.INVALIDATED


def test_mandatory_exit_signal_from_any_active_state():
    lc = PositionLifecycle("AAPL")
    lc.apply(_buy(1, 10, 10))
    lc.apply(_sig(2, "core"))
    lc.apply(_sig(3, "mandatory_exit"))
    assert lc.state is LifecycleState.LIQUIDATING


def test_illegal_transition_rejected():
    lc = PositionLifecycle("AAPL")
    lc.apply(_buy(1, 10, 10))           # TESTER
    with pytest.raises(IllegalTransition):
        lc.apply(_sig(2, "reload_arm"))  # cannot arm a reload straight out of TESTER


def test_capital_recovered_is_derived_from_ledger():
    lc = PositionLifecycle("AAPL")
    lc.apply(_buy(1, 10, 10))           # $100 out
    assert not lc.capital_recovered
    lc.apply(_sig(2, "core"))
    lc.apply(_sell(3, 5, 20))           # $100 back, 5 shares still held
    assert lc.capital_recovered         # recovery fraction >= 1 with exposure remaining
    assert lc.ledger.remaining_quantity == Quantity.from_shares(5)


def test_transition_history_recorded():
    lc = PositionLifecycle("AAPL")
    lc.apply(_buy(1, 5, 10))
    lc.apply(_sig(2, "confirm"))
    states = [t.to_state for t in lc.history]
    assert LifecycleState.TESTER in states
    assert LifecycleState.CONFIRMING in states
    assert all(t.reason for t in lc.history)


def test_lifecycle_replay_is_deterministic():
    events = [_buy(1, 5, 10), _sig(2, "confirm"), _buy(3, 5, 11), _sig(4, "core"),
              _sell(5, 4, 20), _sig(6, "pullback")]
    incremental = PositionLifecycle("AAPL")
    for ev in events:
        incremental.apply(ev)
    replayed = PositionLifecycle.from_events("AAPL", events)
    assert replayed.state is incremental.state
    assert replayed.ledger.state_snapshot() == incremental.ledger.state_snapshot()
    assert [t.to_state for t in replayed.history] == [t.to_state for t in incremental.history]
