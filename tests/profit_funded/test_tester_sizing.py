"""PF3 — equity-aware tester sizing (recommendation-only; reuses PEAO sizing policy)."""
from __future__ import annotations

from cengine.profit_funded import MONEY_SCALE
from cengine.profit_funded.sizing import TesterSizer as Sizer
from cengine.profit_funded.sizing import TesterSizingConfig as SizingConfig
from cengine.quantity import Quantity


def _ticks(dollars):
    return int(round(dollars * MONEY_SCALE))


def test_tester_is_a_fraction_of_the_full_target():
    sizer = Sizer()
    plan = sizer.plan("AAPL", equity_ticks=_ticks(10_000), available_cash_ticks=_ticks(10_000),
                      price_ticks=_ticks(50), confidence=1.0, fractionable=True)
    # tester fraction strictly below a full-size entry
    assert 0 < plan.tester_fraction < 1.0
    assert plan.deployed_notional_ticks <= int(plan.full_target_weight * _ticks(10_000))
    assert plan.viable
    assert isinstance(plan.quantity, Quantity)


def test_higher_confidence_sizes_tester_larger_lower_uncertainty_too():
    sizer = Sizer()
    common = dict(equity_ticks=_ticks(10_000), available_cash_ticks=_ticks(10_000),
                  price_ticks=_ticks(50), fractionable=True)
    low = sizer.plan("AAPL", confidence=0.3, **common)
    high = sizer.plan("AAPL", confidence=1.0, **common)
    assert high.tester_fraction > low.tester_fraction

    unc = sizer.plan("AAPL", confidence=1.0, forecast_uncertainty=2.0, **common)
    assert unc.tester_fraction < high.tester_fraction


def test_available_cash_caps_the_tester():
    sizer = Sizer()
    plan = sizer.plan("AAPL", equity_ticks=_ticks(10_000), available_cash_ticks=_ticks(20),
                      price_ticks=_ticks(50), confidence=1.0, fractionable=True)
    assert plan.deployed_notional_ticks <= _ticks(20)


def test_whole_share_viability_differs_by_equity():
    """A pricey whole-share-only name: not viable for a tiny account, viable for a large one."""
    sizer = Sizer()
    small = sizer.plan("BRK", equity_ticks=_ticks(821), available_cash_ticks=_ticks(821),
                       price_ticks=_ticks(300), confidence=1.0, fractionable=False)
    large = sizer.plan("BRK", equity_ticks=_ticks(100_000), available_cash_ticks=_ticks(100_000),
                       price_ticks=_ticks(300), confidence=1.0, fractionable=False)
    assert not small.viable            # 0.33 * 20% * $821 ~= $54 -> 0 whole shares of a $300 name
    assert small.quantity == Quantity.from_shares(0)
    assert large.viable
    assert large.quantity.units > 0
    assert large.quantity.is_integral  # whole shares when not fractionable


def test_fractional_account_yields_fractional_quantity_for_pricey_name():
    sizer = Sizer()
    plan = sizer.plan("BRK", equity_ticks=_ticks(821), available_cash_ticks=_ticks(821),
                      price_ticks=_ticks(300), confidence=1.0, fractionable=True)
    assert plan.viable
    assert plan.quantity.units > 0
    assert not plan.quantity.is_integral  # a fractional tester

def test_plan_is_deterministic():
    sizer = Sizer()
    kw = dict(equity_ticks=_ticks(5_000), available_cash_ticks=_ticks(5_000),
              price_ticks=_ticks(37), confidence=0.7, forecast_uncertainty=0.4,
              volatility=0.2, fractionable=True)
    a = sizer.plan("AAPL", **kw)
    b = sizer.plan("AAPL", **kw)
    assert a == b


def test_concentration_and_correlated_exposure_reduce_target():
    sizer = Sizer()
    common = dict(equity_ticks=_ticks(10_000), available_cash_ticks=_ticks(10_000),
                  price_ticks=_ticks(50), confidence=1.0, fractionable=True)
    base = sizer.plan("AAPL", **common)
    crowded = sizer.plan("AAPL", concentration_used_weight=0.15,
                         correlated_exposure_weight=0.03, **common)
    assert crowded.full_target_weight < base.full_target_weight
    assert crowded.deployed_notional_ticks < base.deployed_notional_ticks


def test_configurable_min_viable_notional_floor():
    sizer = Sizer(config=SizingConfig(min_viable_notional_ticks=_ticks(100)))
    # tester below $100 economic floor -> not viable even though shares > 0 are affordable
    plan = sizer.plan("AAPL", equity_ticks=_ticks(1_000), available_cash_ticks=_ticks(1_000),
                      price_ticks=_ticks(10), confidence=0.3, fractionable=True)
    assert plan.deployed_notional_ticks < _ticks(100)
    assert not plan.viable
