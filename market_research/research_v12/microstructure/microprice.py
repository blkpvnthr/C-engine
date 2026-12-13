"""V12 L1-M3 — microprice and midpoint-deviation features.

Microprice = (ask_px·bid_sz + bid_px·ask_sz) / (bid_sz + ask_sz)  — size-weighted toward the thinner
side, a well-known short-horizon fair-value proxy. Predictive skill is to be measured against FUTURE
price changes (see price_impact.py), not contemporaneous relationships.
"""
from __future__ import annotations
import numpy as np
from .quote_state import quote_validity


def microprice(q):
    bid, ask, bsz, asz = q["bid_px"], q["ask_px"], q["bid_sz"], q["ask_sz"]
    denom = bsz + asz
    v = quote_validity(q)["valid"] & (denom > 0)
    mp = np.where(v, (ask * bsz + bid * asz) / np.where(denom > 0, denom, 1.0), np.nan)
    return mp, v


def microprice_deviation(q):
    """Microprice − midpoint, in basis points of the midpoint (directional pressure proxy)."""
    mp, v = microprice(q)
    m = (q["bid_px"] + q["ask_px"]) / 2.0
    dev = np.where(v & (m > 0), 1e4 * (mp - m) / m, np.nan)
    return dev


def microprice_momentum(mp, k=10):
    """Change in microprice over the last k events (NaN until covered)."""
    out = np.full(len(mp), np.nan)
    out[k:] = mp[k:] - mp[:-k]
    return out
