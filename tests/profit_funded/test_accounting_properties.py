"""PF1 — seeded property-based tests (repo house style: seeded `random`, many iterations).

Covers: exact conservation under randomized long-only sequences, replay determinism, rounding
boundaries, duplicate-event idempotency, corporate-action conservation, and the
liquidate-at-B-yields-zero-P&L identity.
"""
from __future__ import annotations

import random
from fractions import Fraction

from cengine.profit_funded import Dividend, Fill, PositionLedger, Split
from cengine.quantity import QUANTITY_SCALE, Quantity

SEED = 20261213
N_SCENARIOS = 400


def _random_fill_sequence(rng, held_units, seq0):
    """Yield a valid long-only fill (never oversells) given current holdings."""
    seq = seq0
    if held_units > 0 and rng.random() < 0.45:
        # sell up to current holdings (fractional allowed)
        sell_units = rng.randint(1, held_units)
        q = Quantity.from_units(sell_units)
        price = rng.randint(1, 10_000_000)
        fee = rng.randint(0, 5_000)
        return Fill(f"s{seq}", seq, "sell", q, price, fee), -sell_units
    units = rng.randint(1, 50_000_000_000)  # up to 50 shares, 9dp
    q = Quantity.from_units(units)
    price = rng.randint(1, 10_000_000)
    fee = rng.randint(0, 5_000)
    return Fill(f"b{seq}", seq, "buy", q, price, fee), units


def test_conservation_and_break_even_identity_under_random_sequences():
    rng = random.Random(SEED)
    for _ in range(N_SCENARIOS):
        led = PositionLedger("SIM")
        held = 0
        n = rng.randint(1, 20)
        for i in range(1, n + 1):
            fill, delta = _random_fill_sequence(rng, held, i)
            led.apply(fill)  # the ledger asserts conservation internally; any raise fails the test
            held = max(0, held + delta)
            if led.is_closed:
                break
            # The two theoretical-average definitions agree exactly.
            acct = led.remaining_cost_basis_ticks - led.cumulative_net_realized_ticks
            cash = led.total_purchase_expenditure_ticks - led.total_net_sale_proceeds_ticks
            assert acct == cash
            if led.remaining_quantity.units > 0:
                assert led.theoretical_average == Fraction(acct * QUANTITY_SCALE,
                                                           led.remaining_quantity.units)


def test_liquidating_at_theoretical_average_yields_zero_total_pnl():
    rng = random.Random(SEED + 1)
    for _ in range(N_SCENARIOS):
        led = PositionLedger("SIM")
        held = 0
        for i in range(1, rng.randint(2, 12)):
            fill, delta = _random_fill_sequence(rng, held, i)
            led.apply(fill)
            held = max(0, held + delta)
            if led.is_closed:
                break
        if led.remaining_quantity.units == 0:
            continue
        b = led.theoretical_average  # exact Fraction, money-ticks/share
        units = led.remaining_quantity.units
        # Exact total P&L if the remainder is liquidated at exactly B:
        exposure_at_b = b * Fraction(units, QUANTITY_SCALE)
        unrealized = exposure_at_b - led.remaining_cost_basis_ticks
        total = led.cumulative_net_realized_ticks + unrealized
        assert total == 0


def test_replay_determinism_with_mixed_events():
    rng = random.Random(SEED + 2)
    for _ in range(N_SCENARIOS):
        # Drive a live ledger while generating events so every event is valid (sells never oversell,
        # splits are reflected). Then replay the collected stream and compare snapshots.
        gen = PositionLedger("SIM")
        events = []
        seq = 0
        for _ in range(rng.randint(1, 15)):
            seq += 1
            held = gen.remaining_quantity.units
            roll = rng.random()
            if roll < 0.15 and held > 0:
                ev = Split(f"sp{seq}", seq, numerator=2, denominator=1)  # exact forward split
            elif roll < 0.25 and held > 0:
                ev = Dividend(f"dv{seq}", seq, dividend_id=f"D{seq}",
                              per_share_ticks=rng.randint(1, 5_000), action="accrue")
            else:
                ev, _ = _random_fill_sequence(rng, held, seq)
            gen.apply(ev)
            events.append(ev)
            if gen.is_closed:
                break
        replayed = PositionLedger.from_events("SIM", events)
        assert replayed.state_snapshot() == gen.state_snapshot()


def test_duplicate_injection_is_idempotent():
    rng = random.Random(SEED + 3)
    for _ in range(N_SCENARIOS):
        events = []
        held = 0
        for i in range(1, rng.randint(2, 12)):
            fill, delta = _random_fill_sequence(rng, held, i)
            events.append(fill)
            held = max(0, held + delta)
            if held == 0:
                break
        clean = PositionLedger.from_events("SIM", events)
        noisy = PositionLedger("SIM")
        for ev in events:
            noisy.apply(ev)
            if rng.random() < 0.5:
                noisy.apply(ev)  # inject exact duplicate — must be a no-op
        assert noisy.state_snapshot() == clean.state_snapshot()


def test_exact_forward_split_preserves_aggregate_basis_randomized():
    rng = random.Random(SEED + 4)
    for _ in range(N_SCENARIOS):
        led = PositionLedger("SIM")
        led.apply(Fill("b", 1, "buy", Quantity.from_units(rng.randint(1, 10_000_000_000)),
                       rng.randint(1, 1_000_000)))
        basis_before = led.remaining_cost_basis_ticks
        num = rng.choice([2, 3, 4, 5])
        led.apply(Split("sp", 2, numerator=num, denominator=1))
        assert led.remaining_cost_basis_ticks == basis_before  # aggregate basis unchanged
        assert led.cumulative_net_realized_ticks == 0
