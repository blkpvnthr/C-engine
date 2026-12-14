"""PF8 — forecast validation & admission gate.

Probabilistic lifecycle forecasts (PF8) are RESEARCH-ONLY until they demonstrate measurable
predictive value on a chronological holdout. This module scores calibrated binary forecasts (Brier,
log loss, reliability / expected-calibration-error) and decides admission: a forecaster is admitted
only if it (a) beats the base-rate baseline on Brier score and (b) is adequately calibrated. The
admission flag is what the CTE adapter checks before a forecast may influence an executable call.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def _arrays(probs, outcomes):
    p = np.asarray(probs, dtype=float)
    y = np.asarray(outcomes, dtype=float)
    if p.shape != y.shape:
        raise ValueError("probs and outcomes must have the same shape")
    if p.size == 0:
        raise ValueError("empty forecast set")
    if np.any((p < 0) | (p > 1)):
        raise ValueError("probabilities must lie in [0, 1]")
    return p, y


def brier_score(probs, outcomes) -> float:
    """Mean squared error of probabilistic predictions (0 best, 1 worst)."""
    p, y = _arrays(probs, outcomes)
    return float(np.mean((p - y) ** 2))


def log_loss(probs, outcomes, eps: float = 1e-15) -> float:
    """Binary cross-entropy (lower is better)."""
    p, y = _arrays(probs, outcomes)
    p = np.clip(p, eps, 1 - eps)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def reliability_curve(probs, outcomes, n_bins: int = 10):
    """Return (bin_centers, bin_accuracy, bin_counts) for a reliability diagram."""
    p, y = _arrays(probs, outcomes)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    idx = np.clip(np.digitize(p, edges[1:-1]), 0, n_bins - 1)
    centers = np.zeros(n_bins)
    acc = np.zeros(n_bins)
    counts = np.zeros(n_bins, dtype=int)
    for b in range(n_bins):
        m = idx == b
        counts[b] = int(np.sum(m))
        if counts[b]:
            centers[b] = float(np.mean(p[m]))
            acc[b] = float(np.mean(y[m]))
    return centers, acc, counts


def expected_calibration_error(probs, outcomes, n_bins: int = 10) -> float:
    """Weighted mean gap between predicted probability and realized frequency per bin."""
    centers, acc, counts = reliability_curve(probs, outcomes, n_bins)
    total = counts.sum()
    if total == 0:
        return 0.0
    return float(np.sum(counts * np.abs(acc - centers)) / total)


@dataclass(frozen=True)
class ValidationReport:
    n: int
    brier: float
    log_loss: float
    ece: float
    baseline_brier: float
    beats_baseline: bool
    calibrated: bool
    admitted: bool


def validate_forecaster(probs, outcomes, *, max_ece: float = 0.1,
                        min_brier_improvement: float = 0.0) -> ValidationReport:
    """Score a forecaster on a holdout and decide admission.

    Baseline = always predict the holdout base rate. Admitted iff the forecaster beats that baseline
    on Brier (by >= ``min_brier_improvement``) AND its expected calibration error <= ``max_ece``.
    """
    p, y = _arrays(probs, outcomes)
    base_rate = float(np.mean(y))
    bs = brier_score(p, y)
    baseline_bs = brier_score(np.full(p.shape, base_rate), y)
    ece = expected_calibration_error(p, y)
    beats = bs < baseline_bs - min_brier_improvement
    calibrated = ece <= max_ece
    return ValidationReport(
        n=int(p.size),
        brier=bs,
        log_loss=log_loss(p, y),
        ece=ece,
        baseline_brier=baseline_bs,
        beats_baseline=beats,
        calibrated=calibrated,
        admitted=bool(beats and calibrated),
    )
