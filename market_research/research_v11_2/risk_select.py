"""M3 scaffold — risk-aware selection/sizing from distributional (quantile) outputs. NO training.

Pure functions over quantile atoms (the session-return distribution per action). All degenerate to the
legacy expectation-only behaviour at the neutral settings (alpha=1.0, lam=0.0), so enabling them can
never silently change the control policy. These are read-side transforms only; they do not modify the
reward or the environment identity.
"""
from __future__ import annotations
import numpy as np


def cvar(atoms, alpha):
    """CVaR_alpha (expected shortfall of the lower tail). atoms: (..., K) sorted or unsorted.
    alpha=1.0 -> full mean (no tail emphasis)."""
    a = np.sort(np.asarray(atoms, dtype="float64"), axis=-1)
    k = a.shape[-1]
    m = max(1, int(np.ceil(alpha * k)))
    return a[..., :m].mean(axis=-1)


def distorted_score(atoms, lam=0.0, alpha=0.1):
    """Risk-distorted action score: (1-lam)*mean + lam*CVaR_alpha. lam=0 -> plain expectation."""
    mean = np.asarray(atoms, dtype="float64").mean(axis=-1)
    if lam <= 0.0:
        return mean
    return (1.0 - lam) * mean + lam * cvar(atoms, alpha)


def size_scale(atoms, alpha=0.1, floor=0.0, cap=1.0):
    """Distributional size multiplier in [floor, cap]. Shrinks toward `floor` as the lower-tail CVaR
    turns negative (a distributional fractional-Kelly analogue). Returns 1.0 for a non-negative tail."""
    c = cvar(atoms, alpha)
    disp = np.std(np.asarray(atoms, dtype="float64"), axis=-1) + 1e-12
    # positive-tail -> full size; negative-tail -> shrink proportional to |CVaR|/dispersion
    scale = np.where(c >= 0, cap, np.clip(cap + c / disp, floor, cap))
    return scale
