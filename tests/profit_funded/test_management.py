"""PF4-PF7 — the cohesive position-management cycle (scale / harvest / reload / protect).

All policies are recommendation-only and decide via the Counterfactual Transaction Evaluator (never
on the theoretical-average level). The final test drives a full multi-session lifecycle.
"""
from __future__ import annotations

from cengine.profit_funded import (
    MONEY_SCALE,
    ActionType,
    CounterfactualEvaluator,
    DecisionContext,
    Fill,
    LifecycleSignal,
    PositionLifecycle,
)
from cengine.profit_funded.management import (
    HarvestingPolicy,
    ProfitProtectionPolicy,
    ReloadingPolicy,
    ScalingPolicy,
)
from cengine.quantity import Quantity


def _ticks(d):
    return int(round(d * MONEY_SCALE))


def _led(shares=10, price=10):
    from cengine.profit_funded import PositionLedger
    led = PositionLedger("AAPL")
    led.apply(Fill("b1", 1, "buy", Quantity.from_shares(shares), _ticks(price)))
    return led


# ----------------------------------------------------------------- PF4 scaling
def test_scaling_requires_evidence_and_positive_expected_edge():
    cte = CounterfactualEvaluator()
    pol = ScalingPolicy(cte)
    led = _led()
    ctx = DecisionContext(mark_price_ticks=_ticks(10), available_cash_ticks=_ticks(10_000),
                          entry_cost_bps=1, expected_return_per_share_ticks=_ticks(1))
    rec = pol.evaluate(led, ctx, add_quantity=Quantity.from_shares(10),
                       momentum_persistence=0.8, posterior_improved=True, forecast_uncertainty=0.3)
    assert rec.accept and rec.action is ActionType.ADD


def test_scaling_abstains_when_evidence_weak():
    cte = CounterfactualEvaluator()
    pol = ScalingPolicy(cte)
    led = _led()
    ctx = DecisionContext(mark_price_ticks=_ticks(10), available_cash_ticks=_ticks(10_000),
                          expected_return_per_share_ticks=_ticks(1))
    rec = pol.evaluate(led, ctx, add_quantity=Quantity.from_shares(10),
                       momentum_persistence=0.1, posterior_improved=False, forecast_uncertainty=5.0)
    assert not rec.accept


def test_scaling_abstains_when_no_expected_edge_even_if_evidence_ok():
    """Never add merely to move the accounting average."""
    cte = CounterfactualEvaluator()
    pol = ScalingPolicy(cte)
    led = _led()
    ctx = DecisionContext(mark_price_ticks=_ticks(10), available_cash_ticks=_ticks(10_000),
                          entry_cost_bps=10, expected_return_per_share_ticks=0)
    rec = pol.evaluate(led, ctx, add_quantity=Quantity.from_shares(10),
                       momentum_persistence=0.9, posterior_improved=True, forecast_uncertainty=0.1)
    assert not rec.accept


# -------------------------------------------------------------- PF5 harvesting
def test_harvesting_triggers_and_preserves_core():
    cte = CounterfactualEvaluator()
    pol = HarvestingPolicy(cte)
    led = _led(shares=10, price=10)
    # exhaustion/pullback thesis -> near-term expected return low, tail risk present
    ctx = DecisionContext(mark_price_ticks=_ticks(20), tail_loss_fraction=0.25,
                          expected_return_per_share_ticks=0, available_cash_ticks=0)
    rec = pol.evaluate(led, ctx, price_extension=2.5, momentum_exhaustion=0.8,
                       pullback_probability=0.7, harvest_fraction=0.9)
    assert rec.accept and rec.action is ActionType.TRIM
    # core preserved: never trims more than (1 - core_fraction) of the position
    assert rec.quantity.units <= (led.remaining_quantity.units // 2)  # default core_fraction 0.5


def test_harvesting_abstains_without_trigger():
    cte = CounterfactualEvaluator()
    pol = HarvestingPolicy(cte)
    led = _led(shares=10, price=10)
    ctx = DecisionContext(mark_price_ticks=_ticks(11), tail_loss_fraction=0.1,
                          expected_return_per_share_ticks=_ticks(2))
    rec = pol.evaluate(led, ctx, price_extension=0.1, momentum_exhaustion=0.1,
                       pullback_probability=0.1, harvest_fraction=0.5)
    assert not rec.accept


# -------------------------------------------------------------- PF6 reloading
def test_reloading_on_temporary_retracement():
    cte = CounterfactualEvaluator()
    pol = ReloadingPolicy(cte)
    led = _led(shares=5, price=10)
    ctx = DecisionContext(mark_price_ticks=_ticks(9), available_cash_ticks=_ticks(10_000),
                          entry_cost_bps=1, expected_return_per_share_ticks=_ticks(2))
    rec = pol.evaluate(led, ctx, reload_quantity=Quantity.from_shares(5),
                       retracement_depth=0.1, structural_deterioration=False)
    assert rec.accept and rec.action is ActionType.RELOAD


def test_reloading_blocked_by_structural_deterioration():
    cte = CounterfactualEvaluator()
    pol = ReloadingPolicy(cte)
    led = _led(shares=5, price=10)
    ctx = DecisionContext(mark_price_ticks=_ticks(9), available_cash_ticks=_ticks(10_000),
                          expected_return_per_share_ticks=_ticks(2))
    rec = pol.evaluate(led, ctx, reload_quantity=Quantity.from_shares(5),
                       retracement_depth=0.4, structural_deterioration=True)
    assert not rec.accept
    assert "structural" in " ".join(rec.reasons).lower()


# ----------------------------------------------------------- PF7 profit protection
def test_profit_protection_triggers_on_giveback():
    cte = CounterfactualEvaluator()
    pol = ProfitProtectionPolicy(cte)
    led = _led(shares=10, price=10)
    led.mark(_ticks(20))         # peak: +$100 total P&L
    led.mark(_ticks(13))         # gave back most of it
    ctx = DecisionContext(mark_price_ticks=_ticks(13), tail_loss_fraction=0.2,
                          expected_return_per_share_ticks=0, available_cash_ticks=0)
    rec = pol.evaluate(led, ctx, peak_price_ticks=_ticks(20), atr_ticks=_ticks(0.5),
                       asset_class="large_cap")
    assert rec.accept
    assert rec.action in (ActionType.TRIM, ActionType.LIQUIDATE)


def test_profit_protection_holds_when_trend_intact():
    cte = CounterfactualEvaluator()
    pol = ProfitProtectionPolicy(cte)
    led = _led(shares=10, price=10)
    led.mark(_ticks(20))
    led.mark(_ticks(19.9))       # 0.5% giveback, inside the trailing band
    ctx = DecisionContext(mark_price_ticks=_ticks(19.9), tail_loss_fraction=0.2,
                          expected_return_per_share_ticks=_ticks(1))
    rec = pol.evaluate(led, ctx, peak_price_ticks=_ticks(20), atr_ticks=_ticks(0.5),
                       asset_class="large_cap")
    assert not rec.accept


def test_negative_theoretical_average_never_suppresses_protection():
    cte = CounterfactualEvaluator()
    pol = ProfitProtectionPolicy(cte)
    led = _led(shares=10, price=10)
    led.apply(Fill("s1", 2, "sell", Quantity.from_shares(9), _ticks(100)))  # B very negative
    led.mark(_ticks(100))
    led.mark(_ticks(40))         # sharp giveback on the remaining share
    ctx = DecisionContext(mark_price_ticks=_ticks(40), tail_loss_fraction=0.3,
                          expected_return_per_share_ticks=0)
    rec = pol.evaluate(led, ctx, peak_price_ticks=_ticks(100), atr_ticks=_ticks(1),
                       asset_class="large_cap")
    # negative B must not make the position look risk-free and suppress protection
    assert rec.accept


# ----------------------------------------------- integrated multi-session cycle
def test_integrated_multi_session_lifecycle():
    """Tester -> confirm -> scale -> mark up -> harvest -> pullback -> reload -> giveback -> close.
    Accounting conserved throughout; replay-deterministic; terminal state CLOSED."""
    events = [
        Fill("b1", 1, "buy", Quantity.from_shares(5), _ticks(10)),     # tester
        LifecycleSignal("g2", 2, "confirm"),
        Fill("b3", 3, "buy", Quantity.from_shares(5), _ticks(11)),     # scale ($105 out, 10 sh)
        LifecycleSignal("g4", 4, "core"),
        Fill("s5", 5, "sell", Quantity.from_shares(6), _ticks(20)),    # harvest $120 -> recovered
        LifecycleSignal("g6", 6, "pullback"),
        LifecycleSignal("g7", 7, "reload_arm"),
        Fill("b8", 8, "buy", Quantity.from_shares(3), _ticks(14)),     # reload (7 sh)
        LifecycleSignal("g9", 9, "core"),
        Fill("s10", 10, "sell", Quantity.from_shares(7), _ticks(22)),  # full liquidation
    ]
    lc = PositionLifecycle("AAPL")
    recovered_seen = False
    for ev in events:
        lc.apply(ev)
        # conservation holds at every step
        led = lc.ledger
        if not led.is_closed:
            assert (led.remaining_cost_basis_ticks - led.cumulative_net_realized_ticks
                    == led.total_purchase_expenditure_ticks - led.total_net_sale_proceeds_ticks)
        if lc.capital_recovered:
            recovered_seen = True

    from cengine.profit_funded import LifecycleState
    assert lc.state is LifecycleState.CLOSED
    assert lc.ledger.is_closed
    assert recovered_seen  # capital was fully recovered at some point in the cycle

    # whole-stream replay determinism
    replay = PositionLifecycle.from_events("AAPL", events)
    assert replay.state is lc.state
    assert replay.ledger.state_snapshot() == lc.ledger.state_snapshot()
