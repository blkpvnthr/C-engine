"""PF10.5 §16 — financial-metrics engine, validated against independent hand-computed fixtures.

Every expected value here is computed by hand (not by echoing the implementation). Undefined metrics
must return None, never a silent 0.
"""
from __future__ import annotations

import math

import pytest

from cengine.backtesting.reporting import metrics as m


# ------------------------------------------------------------------- returns
def test_simple_returns_and_total_return():
    eq = [100.0, 120.0, 90.0, 150.0]
    assert m.simple_returns(eq) == pytest.approx([0.2, -0.25, 2.0 / 3.0])
    assert m.total_return(eq) == pytest.approx(0.5)


def test_cagr_known():
    assert m.cagr([100.0, 200.0], years=1.0) == pytest.approx(1.0)       # 100%/yr
    assert m.cagr([100.0, 400.0], years=2.0) == pytest.approx(1.0)       # 4x over 2y -> 100%/yr
    assert m.cagr([100.0, 100.0], years=0.0) is None                     # undefined, not 0


# ------------------------------------------------------------------ drawdown
def test_max_drawdown_and_series():
    eq = [100.0, 120.0, 90.0, 150.0]
    assert m.max_drawdown(eq) == pytest.approx(0.25)                     # (90-120)/120
    assert m.drawdown_series(eq) == pytest.approx([0.0, 0.0, -0.25, 0.0])


def test_monotonic_equity_has_zero_drawdown():
    assert m.max_drawdown([100.0, 101.0, 102.0]) == pytest.approx(0.0)


# ---------------------------------------------------------- volatility / risk
def test_volatility_annualization_scales_by_sqrt_ppy():
    r = [0.01, -0.01, 0.02, -0.02]
    v1 = m.volatility(r, periods_per_year=1)
    v252 = m.volatility(r, periods_per_year=252)
    assert v252 == pytest.approx(v1 * math.sqrt(252))


def test_volatility_undefined_for_single_observation():
    assert m.volatility([0.01], periods_per_year=1) is None             # sample std needs >= 2


# ------------------------------------------------------ risk-adjusted ratios
def test_sharpe_hand_computed():
    r = [0.01, 0.02, 0.03, 0.04]        # mean 0.025, sample std 0.0129099
    assert m.sharpe(r, risk_free_annual=0.0, periods_per_year=1) == pytest.approx(1.93649, rel=1e-4)


def test_sortino_hand_computed():
    r = [0.1, -0.2, 0.1, -0.2]          # mean -0.05; downside dev sqrt(0.08/4)=0.141421
    assert m.sortino(r, mar_annual=0.0, periods_per_year=1) == pytest.approx(-0.35355, rel=1e-4)


def test_sortino_undefined_without_downside():
    assert m.sortino([0.01, 0.02, 0.03], periods_per_year=1) is None    # no downside -> undefined


def test_sharpe_undefined_for_single_observation():
    assert m.sharpe([0.02], periods_per_year=1) is None


def test_calmar_hand_computed():
    # CAGR 100%/yr over the series, max drawdown (90-120)/120 = 0.25 -> Calmar = 1.0 / 0.25 = 4.0
    eq = [100.0, 120.0, 90.0, 200.0]
    assert m.cagr(eq, years=1.0) == pytest.approx(1.0)
    assert m.max_drawdown(eq) == pytest.approx(0.25)
    assert m.calmar(eq, years=1.0) == pytest.approx(4.0)


# --------------------------------------------------------------- VaR / ES
def test_var_and_es_sanity_and_exact():
    r = [-0.1, -0.05, 0.0, 0.05, 0.1]
    var = m.value_at_risk(r, level=0.5)   # median-ish of the left half
    assert var <= 0.0
    es = m.expected_shortfall(r, level=0.4)   # mean of worst 40% = mean(-0.1,-0.05) = -0.075
    assert es == pytest.approx(-0.075)
    assert es <= var or es <= 0.0


# ------------------------------------------------------------ benchmark attr
def test_beta_alpha_correlation():
    bench = [0.1, 0.2, 0.3, -0.1]
    same = list(bench)
    assert m.beta(same, bench) == pytest.approx(1.0)
    assert m.correlation(same, bench) == pytest.approx(1.0)
    twice = [2 * x for x in bench]
    assert m.beta(twice, bench) == pytest.approx(2.0)


# ---------------------------------------------------------- trade statistics
def test_trade_statistics_hand_computed():
    pnls = [10.0, -5.0, 20.0, -5.0]
    assert m.win_rate(pnls) == pytest.approx(0.5)
    assert m.profit_factor(pnls) == pytest.approx(3.0)                   # 30 / 10
    assert m.payoff_ratio(pnls) == pytest.approx(3.0)                    # avg win 15 / avg loss 5
    assert m.expectancy(pnls) == pytest.approx(5.0)                      # mean


def test_profit_factor_undefined_without_losses():
    assert m.profit_factor([10.0, 20.0]) is None                        # no losses -> undefined
    assert m.win_rate([]) is None


# ---------------------------------------------------------- report assembler
def test_compute_report_is_serializable_and_flags_undefined():
    eq = [100.0, 120.0, 90.0, 150.0]
    rep = m.compute_report(eq, periods_per_year=1)
    d = rep.to_dict()
    assert d["total_return"] == pytest.approx(0.5)
    assert d["max_drawdown"] == pytest.approx(0.25)
    assert "sharpe" in d  # present (may be a number or None), never silently dropped
    import json
    json.dumps(d)  # fully JSON-serializable for metrics.json
