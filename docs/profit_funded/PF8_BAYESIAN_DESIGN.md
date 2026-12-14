# PF8 — Bayesian Lifecycle Intelligence (design & decisions)

Status: DONE (machinery + admission gate; real-data predictive validation is PF12).
Modules: `cengine/profit_funded/bayesian.py`, `forecast_validation.py`.
Tests: `test_bayesian.py` (9) + `test_forecast_validation.py` (5).

## Purpose

Replace the CTE's caller-supplied assumptions (expected return, tail, regime probabilities) with
*calibrated probabilistic forecasts* — but only after they earn admission. Honest by construction: a
forecaster is RESEARCH-ONLY until it demonstrates measurable predictive value on a chronological holdout.

## Models (tractable by design — the directive: begin with tractable models)

- **`DirichletRegime`** — Dirichlet-multinomial over [continuation, retracement, reversal]. Conjugate,
  deterministic; posterior probabilities, total concentration, and an epistemic-uncertainty measure that
  shrinks as evidence accumulates. Small samples shrink toward the prior (verified).
- **`StudentTReturn`** — Student-t predictive for per-step return (fraction of price): expected return
  (location), left-tail quantile and analytic expected shortfall (`scipy.stats.t`), with **aleatoric**
  dispersion (`scale`) separated from **epistemic** parameter uncertainty (SE of the mean). Fatter tails at
  low dof (verified).
- **`BayesianLifecycleForecaster.forecast(...)`** composes them into a `LifecycleForecast`: regime probs
  (sum to 1), momentum persistence, expected return by horizon, expected pullback magnitude,
  P(target before invalidation) via the predictive CDF, downside quantile, expected shortfall, and both
  uncertainty channels. Deterministic (conjugate + closed-form).

Richer variants named in the directive (hierarchical regression, state-space / Kalman, regime-switching,
competing-risk survival, Bayesian change-point) are future work; the interfaces here are the insertion
points. Memory note: prior V7–V13 research found selection edge DECAYS / no durable edge — consistent with
defaulting forecasts to research-only and placing the program's bet on management, tested at PF12.

## Validation & admission gate (the honesty mechanism)

`forecast_validation.py` scores calibrated binary forecasts: **Brier**, **log loss**, **reliability
curve**, **expected calibration error (ECE)**. `validate_forecaster(probs, outcomes)` returns a
`ValidationReport` and sets `admitted = beats_baseline AND calibrated`, where the baseline always predicts
the holdout base rate and `calibrated` means `ece ≤ max_ece`. Tests prove the gate **admits a genuinely
informative, calibrated predictor and rejects a base-rate noise predictor** on synthetic data.

`forecast_to_context(forecast, admitted=..., ...)` maps a forecast into a CTE `DecisionContext`
(`expected_return_per_share_ticks`, `tail_loss_fraction`) and **raises `ForecastNotAdmitted` unless
admitted** — so an unvalidated forecast can never influence an executable decision. This is the seam by
which PF8 (once validated on real data at PF12) supersedes the CTE's caller-supplied assumptions.

## No edge claim

Nothing in PF8 asserts a real predictive edge. The models are correct and calibrated *as probability
machines*; whether they carry economic signal on real market data is exactly what PF12's walk-forward,
holdout, multiple-testing-corrected evaluation will determine — and the admission gate ensures a negative
result keeps forecasts out of executable policy.
