"""V12 L1 — training-only feature normalization (no leakage)."""
from __future__ import annotations
import numpy as np


def fit_normalizer(values, partition="train"):
    """Fit per-feature mean/std on TRAINING data only. Raises if asked to fit on a non-train partition."""
    if partition != "train":
        raise ValueError("normalization statistics must be fit on the training partition only")
    v = np.asarray(values, float)
    finite = np.isfinite(v)
    mean = np.nanmean(np.where(finite, v, np.nan), axis=0)
    std = np.nanstd(np.where(finite, v, np.nan), axis=0)
    return dict(mean=mean, std=np.where(std > 1e-12, std, 1.0), n=int(finite.sum()))


def apply_normalizer(values, stats):
    v = np.asarray(values, float)
    return (v - stats["mean"]) / stats["std"]
