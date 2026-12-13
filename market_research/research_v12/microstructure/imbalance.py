"""V12 L1-M3 — quote (size) imbalance features. QI = (bid_size − ask_size)/(bid_size + ask_size)."""
from __future__ import annotations
import numpy as np
from .quote_state import quote_validity


def quote_imbalance(q):
    """Per-quote QI in [-1, 1] with an explicit validity mask (NaN where denominator invalid)."""
    bsz, asz = q["bid_sz"], q["ask_sz"]
    denom = bsz + asz
    v = quote_validity(q)["valid"] & (denom > 0)
    qi = np.where(v, (bsz - asz) / np.where(denom > 0, denom, 1.0), np.nan)
    return qi, v


def time_weighted_qi(ts, qi, valid, window_ns):
    """Time-weighted QI over a trailing window at each quote event (causal; NaN until covered)."""
    ts = np.asarray(ts); out = np.full(len(qi), np.nan)
    for i in range(len(qi)):
        lo = ts[i] - window_ns
        j = np.searchsorted(ts, lo, side="left")
        seg_ts = ts[j:i + 1]; seg_q = qi[j:i + 1]; seg_v = valid[j:i + 1]
        if seg_v.sum() < 2:
            continue
        # weight each level by the time it persisted until the next event
        dt = np.diff(np.append(seg_ts, ts[i])).astype("float64")
        m = seg_v & np.isfinite(seg_q) & (dt > 0)
        if m.sum() and dt[m].sum() > 0:
            out[i] = float(np.sum(seg_q[m] * dt[m]) / np.sum(dt[m]))
    return out


def qi_delta(qi):
    """Change in QI between consecutive valid quotes."""
    d = np.full(len(qi), np.nan)
    d[1:] = qi[1:] - qi[:-1]
    return d


def qi_persistence(qi, valid, k=5):
    """Fraction of the last k valid QI observations with the same sign as the current (persistence)."""
    out = np.full(len(qi), np.nan)
    for i in range(len(qi)):
        if not valid[i] or not np.isfinite(qi[i]) or qi[i] == 0:
            continue
        lo = max(0, i - k + 1)
        seg = qi[lo:i + 1][valid[lo:i + 1]]
        seg = seg[np.isfinite(seg)]
        if len(seg):
            out[i] = float(np.mean(np.sign(seg) == np.sign(qi[i])))
    return out
