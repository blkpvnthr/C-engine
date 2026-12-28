"""§13/§14 — demonstration pipeline + behavioral cloning (ENGINEERING VERIFICATION, not economic
training). Verifies demonstrations are collected from the deterministic teacher and a pure-numpy BC
policy learns to imitate the teacher's masked actions, respects masks, and is deterministic."""
from __future__ import annotations

import math

from cengine.profit_funded.rl.behavioral_cloning import BehavioralCloningPolicy
from cengine.profit_funded.rl.demonstrations import (
    ACTIONS,
    generate_demonstrations,
)
from cengine.profit_funded.simulation.contracts import BarEvent

MS = 10_000


def _bars(n):
    out = []
    px = 100.0
    for i in range(n):
        up = math.sin(i * 0.4) >= 0
        o = px
        c = px * (1.004 if up else 0.997)
        # inject long lower wicks periodically so the teacher issues BUY signals
        lo = (c - 2.0) if (i % 7 == 0) else min(o, c) * 0.996
        h = max(o, c) * 1.004
        out.append(BarEvent(ts_ns=i + 1, open_ticks=int(o * MS), high_ticks=int(h * MS),
                            low_ticks=int(lo * MS), close_ticks=int(c * MS), volume=10_000))
        px = c
    return out


def test_generate_demonstrations_has_variety():
    demos = generate_demonstrations("AAPL", _bars(120), starting_equity_dollars=10_000.0)
    assert len(demos) > 50
    actions = {ACTIONS[d.action] for d in demos}
    assert len(actions) >= 2                 # teacher exercises more than one action
    # every demonstration carries a mask aligned to the chosen action being feasible
    assert all(d.mask[d.action] for d in demos)


def test_bc_learns_to_imitate_teacher():
    demos = generate_demonstrations("AAPL", _bars(160), starting_equity_dollars=10_000.0)
    policy = BehavioralCloningPolicy(epochs=500).fit(demos)
    acc = policy.accuracy(demos)
    assert acc >= 0.9                        # imitates the deterministic teacher on train
    assert policy.mask_compliance(demos) == 1.0   # never predicts an infeasible action


def test_bc_is_deterministic():
    demos = generate_demonstrations("AAPL", _bars(140), starting_equity_dollars=10_000.0)
    a = BehavioralCloningPolicy(epochs=300).fit(demos)
    b = BehavioralCloningPolicy(epochs=300).fit(demos)
    preds_a = [a.predict(d.observation, d.mask) for d in demos]
    preds_b = [b.predict(d.observation, d.mask) for d in demos]
    assert preds_a == preds_b


def test_bc_respects_mask_excludes_short_actions():
    demos = generate_demonstrations("AAPL", _bars(120), starting_equity_dollars=10_000.0)
    policy = BehavioralCloningPolicy(epochs=200).fit(demos)
    # force a flat-position mask (no sell actions feasible) -> prediction must be a buy/hold/cash
    flat_mask = [a in ("HOLD", "BUY", "MAINTAIN_CASH") for a in ACTIONS]
    pred = policy.predict(demos[0].observation, flat_mask)
    assert ACTIONS[pred] in ("HOLD", "BUY", "MAINTAIN_CASH")
