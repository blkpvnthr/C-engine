"""V12 L1-M3 — price-impact / predictive-skill measurement.

Predictive skill of order flow must be measured against FUTURE price changes, not contemporaneous
relationships. This module regresses future midpoint returns on current OFI (causal, forward-looking
label) and reports the conditional price response and in/out-of-sample R². All labels are strictly
forward of the feature timestamp.
"""
from __future__ import annotations
import numpy as np


def forward_return(ts, mid, horizon_ns):
    """Forward midpoint return over `horizon_ns` (NaN near the end where the horizon is unavailable)."""
    ts = np.asarray(ts); out = np.full(len(mid), np.nan)
    for i in range(len(mid)):
        if not np.isfinite(mid[i]) or mid[i] <= 0:
            continue
        j = np.searchsorted(ts, ts[i] + horizon_ns, side="left")
        if j < len(mid) and np.isfinite(mid[j]) and mid[j] > 0:
            out[i] = mid[j] / mid[i] - 1.0
    return out


def conditional_price_response(ofi, fwd_ret):
    """OLS slope beta of forward return on OFI + R² (predictive, not contemporaneous).
    Positive beta ⇒ OFI leads price in the expected direction."""
    m = np.isfinite(ofi) & np.isfinite(fwd_ret)
    x = ofi[m]; y = fwd_ret[m]
    if len(x) < 30 or np.std(x) == 0:
        return dict(n=int(m.sum()), beta=None, r2=None)
    X = np.column_stack([np.ones_like(x), x])
    coef, *_ = np.linalg.lstsq(X, y, rcond=None)
    pred = X @ coef
    ss_res = np.sum((y - pred) ** 2); ss_tot = np.sum((y - y.mean()) ** 2)
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0
    return dict(n=int(len(x)), beta=float(coef[1]), intercept=float(coef[0]), r2=float(r2))


def oos_predictive_skill(ofi, fwd_ret, train_frac=0.6):
    """Chronological out-of-sample R² of the OFI→forward-return model (fit on first train_frac)."""
    m = np.isfinite(ofi) & np.isfinite(fwd_ret)
    x = ofi[m]; y = fwd_ret[m]
    if len(x) < 100 or np.std(x) == 0:
        return dict(n=int(len(x)), oos_r2=None)
    cut = int(len(x) * train_frac)
    X = np.column_stack([np.ones(cut), x[:cut]])
    coef, *_ = np.linalg.lstsq(X, y[:cut], rcond=None)
    xt = x[cut:]; yt = y[cut:]
    pred = coef[0] + coef[1] * xt
    ss_res = np.sum((yt - pred) ** 2); ss_tot = np.sum((yt - yt.mean()) ** 2)
    return dict(n=int(len(x)), train=cut, oos_r2=float(1 - ss_res / ss_tot) if ss_tot > 0 else None,
                beta=float(coef[1]))
