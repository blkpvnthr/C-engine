"""V12 L1-M3 — event-based Order Flow Imbalance (OFI).

Uses the documented Cont–Kukanov–Stoikov best-bid/best-ask event formulation rather than treating every
displayed size change as a confirmed order addition/cancellation. For consecutive valid quotes n-1 → n:

  e_n = q^b_n·1{P^b_n ≥ P^b_{n-1}} − q^b_{n-1}·1{P^b_n ≤ P^b_{n-1}}
      − q^a_n·1{P^a_n ≤ P^a_{n-1}} + q^a_{n-1}·1{P^a_n ≥ P^a_{n-1}}

Positive e_n ⇒ net buy-side pressure. OFI over a window = Σ e_n. This is a Level 1 proxy for order flow;
it is NOT exchange-confirmed add/cancel attribution.
"""
from __future__ import annotations
import numpy as np
from .quote_state import quote_validity


def ofi_events(q):
    """Per-step OFI contribution e_n (e[0]=0). NaN where either endpoint quote is invalid."""
    v = quote_validity(q)["valid"]
    Pb, Pa, Qb, Qa = q["bid_px"], q["ask_px"], q["bid_sz"], q["ask_sz"]
    e = np.zeros(len(q))
    e[0] = np.nan
    for n in range(1, len(q)):
        if not (v[n] and v[n - 1]):
            e[n] = np.nan
            continue
        bid = Qb[n] * (Pb[n] >= Pb[n - 1]) - Qb[n - 1] * (Pb[n] <= Pb[n - 1])
        ask = -Qa[n] * (Pa[n] <= Pa[n - 1]) + Qa[n - 1] * (Pa[n] >= Pa[n - 1])
        e[n] = bid + ask
    return e


def rolling_ofi(ts, e, window_ns):
    """Trailing-window OFI = sum of e over (t-window, t], causal."""
    ts = np.asarray(ts); out = np.full(len(e), np.nan)
    ef = np.where(np.isfinite(e), e, 0.0)
    csum = np.cumsum(ef)
    for i in range(len(e)):
        lo = ts[i] - window_ns
        j = np.searchsorted(ts, lo, side="right")
        out[i] = csum[i] - (csum[j - 1] if j > 0 else 0.0)
    return out


def cumulative_ofi(e):
    return np.cumsum(np.where(np.isfinite(e), e, 0.0))


def depth_normalized_ofi(window_ofi, q):
    """OFI normalized by average displayed top-of-book depth (dimensionless pressure)."""
    depth = (q["bid_sz"] + q["ask_sz"]) / 2.0
    return np.where(depth > 0, window_ofi / depth, np.nan)


def ofi_acceleration(window_ofi):
    a = np.full(len(window_ofi), np.nan)
    a[1:] = window_ofi[1:] - window_ofi[:-1]
    return a
