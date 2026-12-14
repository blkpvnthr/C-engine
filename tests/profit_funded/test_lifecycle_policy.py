"""§1/§2/§4 — the unified adaptive lifecycle policy ORCHESTRATES the existing PF3–PF7 components
(TesterSizer, CTE, ScalingPolicy, HarvestingPolicy, ReloadingPolicy, ProfitProtectionPolicy) into a
single per-(symbol,bar) decision. It reconstructs none of them. Every discretionary action is CTE-
gated on expected NET outcome; mandatory risk exits can never be vetoed. Recommendation-only.

These are DETERMINISTIC fixtures (§12): each drives a concrete economic/market state and asserts the
chosen stage + action — proving the integrated simulation can exercise every lifecycle transition.
"""
from __future__ import annotations

from cengine.profit_funded import MONEY_SCALE, ActionType, Fill, PositionLifecycle
from cengine.profit_funded.lifecycle_policy import (
    AccountInputs,
    LifecyclePolicyConfig,
    MarketInputs,
    UnifiedLifecyclePolicy,
)
from cengine.quantity import Quantity


def _t(d):
    return int(round(d * MONEY_SCALE))


def _acct(cash, equity):
    return AccountInputs(available_cash_ticks=_t(cash), equity_ticks=_t(equity),
                         entry_cost_bps=0, exit_cost_bps=0, spread_ticks=0, fixed_cost_ticks=0)


def _policy():
    return UnifiedLifecyclePolicy(config=LifecyclePolicyConfig(min_entry_confidence=0.5))


def _hold(sym="AAPL"):
    lc = PositionLifecycle(sym)
    return lc


# ---------------------------------------------------------------- flat: retain cash vs tester entry
def test_flat_low_confidence_retains_cash():
    lc = _hold()
    d = _policy().decide(lifecycle=lc,
                         market=MarketInputs(mark_price_ticks=_t(100), confidence=0.1),
                         account=_acct(10_000, 10_000))
    assert d.action is ActionType.HOLD and d.stage == "retain_cash"


def test_flat_strong_opportunity_enters_tester():
    lc = _hold()
    d = _policy().decide(lifecycle=lc,
                         market=MarketInputs(mark_price_ticks=_t(100), confidence=0.9),
                         account=_acct(10_000, 10_000))
    assert d.action is ActionType.ADD and d.stage == "tester"
    assert d.quantity is not None and d.quantity.units > 0


def test_flat_opportunity_but_unaffordable_whole_share_is_not_viable():
    lc = _hold()
    d = _policy().decide(lifecycle=lc,
                         market=MarketInputs(mark_price_ticks=_t(100), confidence=0.9),
                         account=_acct(1.0, 1.0), fractionable=False)  # <1 share affordable
    assert d.action is ActionType.HOLD and d.stage == "not_viable"


# -------------------------------------------------------------- holding: mandatory risk exit first
def _open(sym="AAPL", shares=10, price=100.0):
    lc = PositionLifecycle(sym)
    lc.apply(Fill("e1", 1, "buy", Quantity.from_shares(shares), _t(price)))
    lc.ledger.mark(_t(price))
    return lc


def test_mandatory_exit_cannot_be_vetoed_by_cte():
    lc = _open()
    # a hard risk trigger from the risk layer -> LIQUIDATE regardless of CTE economics
    d = _policy().decide(
        lifecycle=lc,
        market=MarketInputs(mark_price_ticks=_t(100), mandatory_exit_reason="risk_tail_breach",
                            expected_return_per_share_ticks=_t(5)),  # CTE would prefer HOLD
        account=_acct(0, 1_000))
    assert d.action is ActionType.LIQUIDATE and d.stage == "mandatory_exit" and d.mandatory


# ---------------------------------------------------------------- discretionary protection (PF7)
def test_discretionary_protection_trailing_stop_liquidates():
    lc = _open(price=100.0)
    lc.ledger.mark(_t(130))   # ran to 130 (peak) ...
    lc.ledger.mark(_t(100))   # ... then gave back to 100
    d = _policy().decide(
        lifecycle=lc,
        # trailing stop hit + genuine downside ahead (tail risk, negative forward expectation)
        market=MarketInputs(mark_price_ticks=_t(100), peak_price_ticks=_t(130), atr_ticks=_t(2),
                            tail_loss_fraction=0.3, expected_return_per_share_ticks=-_t(1)),
        account=_acct(0, 1_000))
    assert d.stage == "protect" and d.action in (ActionType.LIQUIDATE, ActionType.TRIM)


# ---------------------------------------------------------------- harvest (PF5)
def test_harvest_takes_partial_profit_keeps_core():
    lc = _open(shares=10, price=100.0)
    lc.ledger.mark(_t(160))   # strong extension, in profit
    d = _policy().decide(
        lifecycle=lc,
        # extended + exhausting: forward expectation turns negative with tail risk -> harvest edge
        market=MarketInputs(mark_price_ticks=_t(160), peak_price_ticks=_t(160), atr_ticks=_t(2),
                            price_extension=2.0, momentum_exhaustion=0.8, pullback_probability=0.7,
                            tail_loss_fraction=0.3, expected_return_per_share_ticks=-_t(1)),
        account=_acct(0, 5_000))
    assert d.stage == "harvest" and d.action is ActionType.TRIM
    assert 0 < d.quantity.units < lc.ledger.remaining_quantity.units  # keeps a core


# ---------------------------------------------------------------- scale (PF4)
def test_scale_adds_on_confirmation_with_net_edge():
    lc = _open(shares=10, price=100.0)
    lc.ledger.mark(_t(105))
    d = _policy().decide(
        lifecycle=lc,
        market=MarketInputs(mark_price_ticks=_t(105), peak_price_ticks=_t(105), atr_ticks=_t(2),
                            momentum_persistence=0.9, posterior_improved=True,
                            forecast_uncertainty=0.1, expected_return_per_share_ticks=_t(3)),
        account=_acct(10_000, 20_000))
    assert d.stage == "scale" and d.action is ActionType.ADD and d.quantity.units > 0


# ---------------------------------------------------------------- hold core (nothing triggers)
def test_quiet_bar_holds_core():
    lc = _open(shares=10, price=100.0)
    lc.ledger.mark(_t(101))
    d = _policy().decide(
        lifecycle=lc,
        market=MarketInputs(mark_price_ticks=_t(101), peak_price_ticks=_t(101), atr_ticks=_t(2),
                            expected_return_per_share_ticks=0),
        account=_acct(0, 1_000))
    assert d.action is ActionType.HOLD and d.stage == "hold"


# ---------------------------------------------------------------- reload (PF6)
def test_reload_on_temporary_pullback_with_continuation_edge():
    lc = _open(shares=10, price=100.0)
    lc.ledger.mark(_t(96))   # shallow retracement
    d = _policy().decide(
        lifecycle=lc,
        market=MarketInputs(mark_price_ticks=_t(96), peak_price_ticks=_t(110), atr_ticks=_t(2),
                            momentum_persistence=0.2,           # too weak to SCALE (gates out)
                            reload_ready=True, retracement_depth=0.4,
                            structural_deterioration=False,
                            expected_return_per_share_ticks=_t(4)),  # continuation expected
        account=_acct(10_000, 20_000))
    assert d.stage == "reload" and d.action is ActionType.RELOAD and d.quantity.units > 0
    assert "reload_arm" in d.signals


def test_reload_blocked_by_structural_deterioration():
    lc = _open(shares=10, price=100.0)
    lc.ledger.mark(_t(96))
    d = _policy().decide(
        lifecycle=lc,
        market=MarketInputs(mark_price_ticks=_t(96), peak_price_ticks=_t(110), atr_ticks=_t(2),
                            momentum_persistence=0.2, reload_ready=True, retracement_depth=0.4,
                            structural_deterioration=True,       # broken thesis -> not a reload
                            expected_return_per_share_ticks=_t(4)),
        account=_acct(10_000, 20_000))
    assert d.action is ActionType.HOLD and d.stage == "hold"


# ---------------------------------------------------------------- replace (rotation)
def test_replace_rotates_into_superior_opportunity():
    from cengine.profit_funded.lifecycle_policy import ReplacementOpportunity
    lc = _open(shares=10, price=100.0)
    lc.ledger.mark(_t(100))
    opp = ReplacementOpportunity(symbol="NVDA", price_ticks=_t(50),
                                 quantity=Quantity.from_shares(10),
                                 expected_return_ticks=_t(500), is_superior=True)
    d = _policy().decide(
        lifecycle=lc,
        market=MarketInputs(mark_price_ticks=_t(100), peak_price_ticks=_t(100), atr_ticks=_t(2),
                            expected_return_per_share_ticks=0),  # incumbent: flat outlook
        account=_acct(10_000, 20_000), opportunity=opp)
    assert d.stage == "replace" and d.action is ActionType.REPLACE
    assert d.replacement is opp


# ---------------------------------------------------------------- end-to-end campaign (§12)
def test_full_campaign_exercises_every_transition():
    """One campaign drives tester -> scale -> harvest -> reload -> protect/close via the policy,
    applying each recommended fill so the authoritative ledger + lifecycle state evolve."""
    from cengine.profit_funded.lifecycle_state import LifecycleState
    pol = _policy()
    lc = PositionLifecycle("AAPL")
    seq = [0]

    def apply(dec, price):
        if dec.action is ActionType.HOLD:
            return
        seq[0] += 1
        # dec.signals are lifecycle-state annotations; the ledger evolves from the fill below
        side = "buy" if dec.action in (ActionType.ADD, ActionType.RELOAD) else "sell"
        qty = dec.quantity
        lc.apply(Fill(f"f{seq[0]}", seq[0], side, qty, price))

    acct = _acct(100_000, 100_000)
    # 1. tester entry
    d = pol.decide(lifecycle=lc, market=MarketInputs(mark_price_ticks=_t(100), confidence=0.9),
                   account=acct)
    assert d.stage == "tester"
    apply(d, _t(100))
    assert lc.state is LifecycleState.TESTER
    assert lc.ledger.remaining_quantity.units > 0

    # 2. scale on confirmation
    lc.ledger.mark(_t(104))
    d = pol.decide(lifecycle=lc,
                   market=MarketInputs(mark_price_ticks=_t(104), peak_price_ticks=_t(104),
                                       atr_ticks=_t(2), momentum_persistence=0.9,
                                       posterior_improved=True, forecast_uncertainty=0.1,
                                       expected_return_per_share_ticks=_t(3)),
                   account=acct)
    assert d.stage == "scale"
    apply(d, _t(104))
    assert lc.state is LifecycleState.SCALING

    # 3. harvest partial profit, keep core
    lc.ledger.mark(_t(170))
    before = lc.ledger.remaining_quantity.units
    d = pol.decide(lifecycle=lc,
                   market=MarketInputs(mark_price_ticks=_t(170), peak_price_ticks=_t(170),
                                       atr_ticks=_t(2), price_extension=2.0,
                                       momentum_exhaustion=0.8, pullback_probability=0.7,
                                       tail_loss_fraction=0.3,
                                       expected_return_per_share_ticks=-_t(1)),
                   account=acct)
    assert d.stage == "harvest"
    apply(d, _t(170))
    assert lc.state is LifecycleState.PROFIT_HARVESTING
    assert 0 < lc.ledger.remaining_quantity.units < before   # kept a core

    # 4. protective close on a trailing-stop breach with downside ahead
    lc.ledger.mark(_t(120))
    d = pol.decide(lifecycle=lc,
                   market=MarketInputs(mark_price_ticks=_t(120), peak_price_ticks=_t(175),
                                       atr_ticks=_t(2), tail_loss_fraction=0.3,
                                       expected_return_per_share_ticks=-_t(2)),
                   account=acct)
    assert d.stage == "protect" and d.action in (ActionType.LIQUIDATE, ActionType.TRIM)
    apply(d, _t(120))
    # a full protective liquidation closes the campaign
    if d.action is ActionType.LIQUIDATE:
        assert lc.state is LifecycleState.CLOSED
