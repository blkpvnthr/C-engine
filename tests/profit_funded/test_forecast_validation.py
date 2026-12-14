"""PF8 — forecast validation & admission gate (Brier, log loss, calibration)."""
from __future__ import annotations

import numpy as np

from cengine.profit_funded.forecast_validation import (
    brier_score,
    expected_calibration_error,
    log_loss,
    reliability_curve,
    validate_forecaster,
)


def test_brier_score_perfect_and_worst():
    probs = np.array([1.0, 0.0, 1.0, 0.0])
    outcomes = np.array([1, 0, 1, 0])
    assert brier_score(probs, outcomes) == 0.0
    assert brier_score(1.0 - probs, outcomes) == 1.0


def test_log_loss_rewards_confident_correct():
    outcomes = np.array([1, 0, 1, 0])
    good = log_loss(np.array([0.9, 0.1, 0.9, 0.1]), outcomes)
    bad = log_loss(np.array([0.6, 0.4, 0.6, 0.4]), outcomes)
    assert good < bad


def test_reliability_curve_perfectly_calibrated():
    rng = np.random.default_rng(1)
    probs = rng.uniform(0, 1, size=20_000)
    outcomes = (rng.uniform(0, 1, size=20_000) < probs).astype(int)
    centers, acc, counts = reliability_curve(probs, outcomes, n_bins=10)
    # bin accuracy tracks the bin's predicted probability closely
    mask = counts > 0
    assert np.max(np.abs(acc[mask] - centers[mask])) < 0.05


def test_expected_calibration_error_small_when_calibrated():
    rng = np.random.default_rng(2)
    probs = rng.uniform(0, 1, size=20_000)
    outcomes = (rng.uniform(0, 1, size=20_000) < probs).astype(int)
    assert expected_calibration_error(probs, outcomes, n_bins=10) < 0.02


def test_validate_admits_informative_rejects_noise():
    rng = np.random.default_rng(3)
    n = 20_000
    # Informative, calibrated predictor: outcomes drawn from the predicted probability.
    probs = rng.uniform(0, 1, size=n)
    outcomes = (rng.uniform(0, 1, size=n) < probs).astype(int)
    good = validate_forecaster(probs, outcomes)
    assert good.beats_baseline and good.calibrated and good.admitted

    # Noise predictor: always the base rate -> cannot beat the base-rate baseline.
    base = outcomes.mean()
    noise = validate_forecaster(np.full(n, base), outcomes)
    assert not noise.beats_baseline
    assert not noise.admitted
