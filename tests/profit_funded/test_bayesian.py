"""PF8 — Bayesian lifecycle forecasting + CTE admission gate."""
from __future__ import annotations

import numpy as np
import pytest

from cengine.profit_funded import MONEY_SCALE
from cengine.profit_funded.bayesian import (
    BayesianLifecycleForecaster,
    DirichletRegime,
    ForecastNotAdmitted,
    LifecycleForecast,
    StudentTReturn,
    forecast_to_context,
)


# ----------------------------------------------------------- DirichletRegime
def test_dirichlet_probabilities_sum_to_one_and_update():
    reg = DirichletRegime()  # prior (1,1,1)
    assert abs(sum(reg.probabilities()) - 1.0) < 1e-12
    reg2 = reg.update((30, 5, 1))  # mostly continuation
    p = reg2.probabilities()
    assert p[0] > p[1] > p[2]
    assert abs(sum(p) - 1.0) < 1e-12


def test_dirichlet_concentration_grows_with_data_epistemic():
    weak = DirichletRegime().update((3, 1, 1))
    strong = DirichletRegime().update((300, 100, 100))
    assert strong.concentration > weak.concentration
    assert strong.epistemic_uncertainty < weak.epistemic_uncertainty


def test_dirichlet_small_sample_shrinks_toward_prior():
    # one observation barely moves away from the uniform prior
    reg = DirichletRegime(prior=(10.0, 10.0, 10.0)).update((1, 0, 0))
    p = reg.probabilities()
    assert abs(p[0] - 1 / 3) < 0.05  # strong prior dominates a single observation


# -------------------------------------------------------------- StudentTReturn
def test_student_t_expected_return_and_tails():
    rng = np.random.default_rng(10)
    samples = rng.standard_t(df=6, size=5000) * 0.01 + 0.002  # loc 0.002, scale ~0.01
    st = StudentTReturn.from_samples(samples)
    assert abs(st.expected_return() - 0.002) < 0.002
    assert st.tail_quantile(0.05) < st.expected_return()        # left tail below mean
    assert st.expected_shortfall(0.05) < st.tail_quantile(0.05)  # ES beyond the quantile


def test_student_t_higher_dof_thinner_tails():
    thin = StudentTReturn(location=0.0, scale=0.01, dof=100, epistemic=0.0)
    fat = StudentTReturn(location=0.0, scale=0.01, dof=3, epistemic=0.0)
    assert thin.tail_quantile(0.01) > fat.tail_quantile(0.01)   # fat tail is more negative


# ---------------------------------------------------- BayesianLifecycleForecaster
def _forecaster(admitted=False):
    return BayesianLifecycleForecaster(admitted=admitted)


def test_forecast_produces_coherent_fields():
    reg = DirichletRegime().update((60, 25, 15))
    ret = StudentTReturn(location=0.003, scale=0.02, dof=8, epistemic=0.001)
    fc = _forecaster().forecast(reg, ret, horizons=(1, 5, 20),
                                target_return=0.05, invalidation_return=-0.03)
    assert isinstance(fc, LifecycleForecast)
    assert abs(fc.continuation_prob + fc.retracement_prob + fc.reversal_prob - 1.0) < 1e-9
    assert 0.0 <= fc.prob_target_before_invalidation <= 1.0
    assert set(fc.expected_return_by_horizon) == {1, 5, 20}
    assert fc.expected_return_by_horizon[20] > fc.expected_return_by_horizon[1]  # drift scales up
    assert fc.aleatoric_uncertainty > 0 and fc.epistemic_uncertainty > 0


def test_forecast_is_deterministic():
    reg = DirichletRegime().update((60, 25, 15))
    ret = StudentTReturn(location=0.003, scale=0.02, dof=8, epistemic=0.001)
    f = _forecaster()
    a = f.forecast(reg, ret, horizons=(1, 5), target_return=0.05, invalidation_return=-0.03)
    b = f.forecast(reg, ret, horizons=(1, 5), target_return=0.05, invalidation_return=-0.03)
    assert a == b


# ------------------------------------------------------------- admission gate
def test_unadmitted_forecast_cannot_feed_executable_context():
    reg = DirichletRegime().update((60, 25, 15))
    ret = StudentTReturn(location=0.003, scale=0.02, dof=8, epistemic=0.001)
    fc = _forecaster(admitted=False).forecast(reg, ret, horizons=(5,),
                                              target_return=0.05, invalidation_return=-0.03)
    with pytest.raises(ForecastNotAdmitted):
        forecast_to_context(fc, admitted=False, mark_price_ticks=50 * MONEY_SCALE, horizon=5)


def test_admitted_forecast_maps_to_cte_context():
    reg = DirichletRegime().update((60, 25, 15))
    ret = StudentTReturn(location=0.003, scale=0.02, dof=8, epistemic=0.001)
    fc = _forecaster(admitted=True).forecast(reg, ret, horizons=(5,),
                                             target_return=0.05, invalidation_return=-0.03)
    ctx = forecast_to_context(fc, admitted=True, mark_price_ticks=50 * MONEY_SCALE, horizon=5)
    assert ctx.expected_return_per_share_ticks > 0   # positive drift over 5 steps
    assert ctx.tail_loss_fraction > 0
