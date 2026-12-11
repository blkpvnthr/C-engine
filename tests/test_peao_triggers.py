"""PEAO-M7 optimization triggers (directive §10 scheduler decision logic).

Decides WHEN to re-optimize without blocking the trading loop and without over-reacting to
short-term noise: a cooldown suppresses all triggers, a minimum-evidence gate suppresses the
opportunistic triggers, and only a risk trigger (drawdown deterioration) bypasses the evidence
gate. Pure decision logic — it schedules nothing and submits nothing.
"""

from __future__ import annotations

from cengine.peao.triggers import TriggerConfig, evaluate_triggers

CFG = TriggerConfig(
    cooldown_ns=1_000,
    min_new_observations=100,
    equity_change_frac=0.10,
    drawdown_frac=0.10,
    scheduled_interval_ns=10_000,
    sufficient_observations=500,
)


def test_material_equity_change_fires_when_eligible() -> None:
    fired = evaluate_triggers(
        equity=1_200.0, last_opt_equity=1_000.0, drawdown_fraction=0.0,
        new_observations=200, now_ns=5_000, last_opt_ns=0, config=CFG,
    )
    assert "material_equity_change" in fired


def test_cooldown_suppresses_everything() -> None:
    fired = evaluate_triggers(
        equity=2_000.0, last_opt_equity=1_000.0, drawdown_fraction=0.50,
        new_observations=9_999, now_ns=500, last_opt_ns=0, config=CFG,  # 500 < cooldown 1000
    )
    assert fired == []


def test_drawdown_bypasses_the_evidence_gate() -> None:
    # Severe drawdown fires even with too few new observations; the opportunistic equity-change
    # trigger stays suppressed by the evidence gate.
    fired = evaluate_triggers(
        equity=1_300.0, last_opt_equity=1_000.0, drawdown_fraction=0.20,
        new_observations=5, now_ns=5_000, last_opt_ns=0, config=CFG,
    )
    assert "drawdown_deterioration" in fired
    assert "material_equity_change" not in fired


def test_scheduled_reevaluation_fires_after_interval() -> None:
    fired = evaluate_triggers(
        equity=1_000.0, last_opt_equity=1_000.0, drawdown_fraction=0.0,
        new_observations=200, now_ns=20_000, last_opt_ns=0, config=CFG,  # 20000 >= interval 10000
    )
    assert "scheduled_reevaluation" in fired
    assert "material_equity_change" not in fired  # equity flat


def test_insufficient_evidence_suppresses_opportunistic_triggers() -> None:
    fired = evaluate_triggers(
        equity=1_300.0, last_opt_equity=1_000.0, drawdown_fraction=0.0,
        new_observations=5, now_ns=5_000, last_opt_ns=0, config=CFG,
    )
    assert fired == []  # equity changed but too few new observations, no drawdown


def test_quiet_market_does_not_trigger() -> None:
    fired = evaluate_triggers(
        equity=1_000.0, last_opt_equity=1_000.0, drawdown_fraction=0.0,
        new_observations=120, now_ns=5_000, last_opt_ns=0, config=CFG,
    )
    assert fired == []  # flat equity, no drawdown, below sufficient-obs, before scheduled interval
