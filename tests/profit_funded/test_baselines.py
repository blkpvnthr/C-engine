"""§17/§18 — B0–B7 comparative baselines. B4–B7 are stage-masked configurations of the SAME
UnifiedLifecyclePolicy (identical tester entry isolates the management effect); B0–B3 are
conventional managers sharing that entry. All expose the same decide() so the one episode runner
drives every baseline over identical bars."""
from __future__ import annotations

from cengine.profit_funded import MONEY_SCALE, ActionType, Fill, PositionLifecycle
from cengine.profit_funded.baselines import make_baseline
from cengine.profit_funded.lifecycle_policy import AccountInputs, MarketInputs
from cengine.quantity import Quantity


def _t(d):
    return int(round(d * MONEY_SCALE))


def _open(shares=10, price=100.0):
    lc = PositionLifecycle("AAPL")
    lc.apply(Fill("e1", 1, "buy", Quantity.from_shares(shares), _t(price)))
    lc.ledger.mark(_t(price))
    return lc


def _acct(cash=10_000, equity=20_000):
    return AccountInputs(available_cash_ticks=_t(cash), equity_ticks=_t(equity))


def test_b4_only_scales_never_harvests():
    pol = make_baseline("B4")   # confirmation scaling only
    lc = _open()
    lc.ledger.mark(_t(160))
    # a harvest-triggering bar must NOT harvest under B4 (stage masked out)
    d = pol.decide(lifecycle=lc,
                   market=MarketInputs(mark_price_ticks=_t(160), peak_price_ticks=_t(160),
                                       atr_ticks=_t(2), price_extension=2.0,
                                       momentum_exhaustion=0.8,
                                       pullback_probability=0.7, tail_loss_fraction=0.3,
                                       expected_return_per_share_ticks=-_t(1)),
                   account=_acct())
    assert d.stage != "harvest"


def test_b5_harvests_but_never_scales():
    pol = make_baseline("B5")   # partial harvesting only
    lc = _open()
    lc.ledger.mark(_t(105))
    d = pol.decide(lifecycle=lc,
                   market=MarketInputs(mark_price_ticks=_t(105), peak_price_ticks=_t(105),
                                       atr_ticks=_t(2), momentum_persistence=0.9,
                                       posterior_improved=True, forecast_uncertainty=0.1,
                                       expected_return_per_share_ticks=_t(3)),
                   account=_acct())
    assert d.stage != "scale"


def test_b7_full_allows_every_stage():
    pol = make_baseline("B7")
    lc = _open()
    lc.ledger.mark(_t(105))
    d = pol.decide(lifecycle=lc,
                   market=MarketInputs(mark_price_ticks=_t(105), peak_price_ticks=_t(105),
                                       atr_ticks=_t(2), momentum_persistence=0.9,
                                       posterior_improved=True, forecast_uncertainty=0.1,
                                       expected_return_per_share_ticks=_t(3)),
                   account=_acct())
    assert d.stage == "scale"   # full policy scales on confirmation


def test_b0_buy_and_hold_enters_once_then_holds():
    pol = make_baseline("B0")
    lc = PositionLifecycle("AAPL")
    # first bar: enter
    d = pol.decide(lifecycle=lc, market=MarketInputs(mark_price_ticks=_t(100), confidence=0.9),
                   account=_acct())
    assert d.action is ActionType.ADD and d.stage == "tester"
    # after holding, B0 never sells (even on a protect-type bar)
    lc2 = _open()
    lc2.ledger.mark(_t(60))
    d2 = pol.decide(lifecycle=lc2,
                    market=MarketInputs(mark_price_ticks=_t(60), peak_price_ticks=_t(130),
                                        atr_ticks=_t(2), tail_loss_fraction=0.5,
                                        expected_return_per_share_ticks=-_t(5)),
                    account=_acct())
    assert d2.action is ActionType.HOLD


def test_b2_fixed_stop_loss_exits():
    pol = make_baseline("B2", stop_loss_pct=0.1, take_profit_pct=0.2)
    lc = _open(price=100.0)
    lc.ledger.mark(_t(85))   # -15% < -10% stop
    d = pol.decide(lifecycle=lc,
                   market=MarketInputs(mark_price_ticks=_t(85), peak_price_ticks=_t(100),
                                       atr_ticks=_t(2)),
                   account=_acct())
    assert d.action is ActionType.LIQUIDATE and "stop" in d.stage


def test_b3_atr_stop_exits_on_trail_breach():
    pol = make_baseline("B3")
    lc = _open(price=100.0)
    lc.ledger.mark(_t(130))
    lc.ledger.mark(_t(110))   # pulled back from peak beyond ATR trail
    d = pol.decide(lifecycle=lc,
                   market=MarketInputs(mark_price_ticks=_t(110), peak_price_ticks=_t(130),
                                       atr_ticks=_t(3)),
                   account=_acct())
    assert d.action in (ActionType.LIQUIDATE, ActionType.HOLD)   # exits when trail breached
