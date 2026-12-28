"""PF8 — Bayesian lifecycle intelligence (calibrated probabilistic forecasting).

Produces the forecasts the CTE currently takes as caller-supplied assumptions: regime probabilities
(continuation / retracement / reversal), expected remaining return by horizon with Student-t tails,
probability of reaching a target before invalidation, and separated aleatoric vs epistemic
uncertainty.

DEFAULT RESEARCH-ONLY. A forecaster carries an ``admitted`` flag; :func:`forecast_to_context`
refuses to translate a forecast into an executable CTE context unless ``admitted`` is True.
Admission is granted only by :mod:`cengine.profit_funded.forecast_validation` on a chronological
holdout
(measurable predictive value + calibration). These are tractable conjugate / closed-form models
design (the directive: begin with tractable models); richer state-space / regime-switching /
change-point variants are future work. Nothing here asserts a real predictive edge; PF12 tests it.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import stats


class DirichletRegime:
    """Dirichlet-multinomial over [continuation, retracement, reversal]. Conjugate, deterministic.

    ``prior`` is the initial concentration vector (the posterior alpha after :meth:`update`)."""

    def __init__(self, prior=(1.0, 1.0, 1.0)) -> None:
        self.alpha = tuple(float(a) for a in prior)
        if len(self.alpha) != 3 or any(a <= 0 for a in self.alpha):
            raise ValueError("DirichletRegime prior must be 3 positive concentrations")

    def update(self, counts) -> "DirichletRegime":
        c = tuple(float(x) for x in counts)
        return DirichletRegime(prior=tuple(a + x for a, x in zip(self.alpha, c, strict=True)))

    def __eq__(self, other) -> bool:
        return isinstance(other, DirichletRegime) and self.alpha == other.alpha

    def __hash__(self) -> int:
        return hash(("DirichletRegime", self.alpha))

    @property
    def concentration(self) -> float:
        return float(sum(self.alpha))

    def probabilities(self) -> tuple[float, float, float]:
        s = self.concentration
        return tuple(a / s for a in self.alpha)

    @property
    def epistemic_uncertainty(self) -> float:
        """Shrinks as evidence accumulates: total posterior std over the simplex (~1/sqrt(conc))."""
        a = np.asarray(self.alpha, dtype=float)
        s = a.sum()
        var = a * (s - a) / (s ** 2 * (s + 1.0))
        return float(np.sqrt(var.sum()))


@dataclass(frozen=True)
class StudentTReturn:
    """Student-t predictive for per-step return (as a fraction of price). ``scale`` is aleatoric
    dispersion; ``epistemic`` is parameter uncertainty on the location (e.g. SE of the mean)."""

    location: float
    scale: float
    dof: float
    epistemic: float

    @classmethod
    def from_samples(cls, returns, min_dof: float = 3.0) -> "StudentTReturn":
        r = np.asarray(returns, dtype=float)
        n = r.size
        if n < 2:
            raise ValueError("need at least two return samples")
        loc = float(np.mean(r))
        scale = float(np.std(r, ddof=1))
        dof = max(min_dof, float(n - 1))
        epistemic = scale / np.sqrt(n)
        return cls(location=loc, scale=max(scale, 1e-12), dof=dof, epistemic=float(epistemic))

    def expected_return(self) -> float:
        return self.location

    def tail_quantile(self, q: float) -> float:
        """Left-tail quantile of the predictive return (q in (0,1))."""
        return float(stats.t.ppf(q, self.dof, loc=self.location, scale=self.scale))

    def expected_shortfall(self, q: float) -> float:
        """Mean return in the left q-tail (below :meth:`tail_quantile`). Analytic Student-t ES."""
        t_q = stats.t.ppf(q, self.dof)
        pdf = stats.t.pdf(t_q, self.dof)
        es_std = -(self.dof + t_q ** 2) / (self.dof - 1.0) * pdf / q  # standardized ES (negative)
        return float(self.location + self.scale * es_std)

    def prob_at_least(self, threshold: float) -> float:
        return float(stats.t.sf(threshold, self.dof, loc=self.location, scale=self.scale))

    def prob_at_most(self, threshold: float) -> float:
        return float(stats.t.cdf(threshold, self.dof, loc=self.location, scale=self.scale))


@dataclass(frozen=True)
class LifecycleForecast:
    continuation_prob: float
    retracement_prob: float
    reversal_prob: float
    momentum_persistence: float
    expected_return_by_horizon: dict
    expected_pullback_magnitude: float
    prob_target_before_invalidation: float
    downside_quantile: float
    expected_shortfall: float
    aleatoric_uncertainty: float
    epistemic_uncertainty: float


class ForecastNotAdmitted(Exception):
    """A research-only (unadmitted) forecast was asked to influence an executable decision."""


class BayesianLifecycleForecaster:
    """Composes regime + return models into a :class:`LifecycleForecast`; ``admitted`` gates use."""

    def __init__(self, *, admitted: bool = False, tail_q: float = 0.05) -> None:
        self.admitted = bool(admitted)
        self.tail_q = tail_q

    def forecast(self, regime: DirichletRegime, returns: StudentTReturn, *, horizons,
                 target_return: float, invalidation_return: float) -> LifecycleForecast:
        cont, retr, rev = regime.probabilities()
        p_up = returns.prob_at_least(target_return)
        p_down = returns.prob_at_most(invalidation_return)
        denom = p_up + p_down
        p_target_first = p_up / denom if denom > 0 else 0.5
        # Simple horizon scaling: drift linear in steps (the mean needs only the drift term).
        by_h = {int(h): returns.location * int(h) for h in horizons}
        es = returns.expected_shortfall(self.tail_q)
        return LifecycleForecast(
            continuation_prob=cont,
            retracement_prob=retr,
            reversal_prob=rev,
            momentum_persistence=cont,
            expected_return_by_horizon=by_h,
            expected_pullback_magnitude=abs(es) * retr,
            prob_target_before_invalidation=p_target_first,
            downside_quantile=returns.tail_quantile(self.tail_q),
            expected_shortfall=es,
            aleatoric_uncertainty=returns.scale,
            epistemic_uncertainty=returns.epistemic + regime.epistemic_uncertainty,
        )


def forecast_to_context(forecast: LifecycleForecast, *, admitted: bool, mark_price_ticks: int,
                        horizon: int, base_context=None):
    """Translate a forecast into CTE inputs. REFUSES unless the forecast is admitted (PF8 gate).

    Returns a :class:`~cengine.profit_funded.counterfactual.DecisionContext` with the expected
    per-share return over ``horizon`` and a tail-loss fraction from the Student-t shortfall.
    """
    if not admitted:
        raise ForecastNotAdmitted(
            "forecast is research-only; it must pass validation before executable use")
    from .counterfactual import DecisionContext

    expected_fraction = forecast.expected_return_by_horizon.get(
        int(horizon), forecast.expected_return_by_horizon[min(forecast.expected_return_by_horizon)])
    expected_per_share = int(round(expected_fraction * mark_price_ticks))
    tail_fraction = float(abs(forecast.expected_shortfall))
    if base_context is None:
        return DecisionContext(mark_price_ticks=mark_price_ticks,
                               expected_return_per_share_ticks=expected_per_share,
                               tail_loss_fraction=tail_fraction)
    from dataclasses import replace
    return replace(base_context, expected_return_per_share_ticks=expected_per_share,
                   tail_loss_fraction=tail_fraction)
