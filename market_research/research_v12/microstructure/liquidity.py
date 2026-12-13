"""V12 L1-M3 — spread / displayed-liquidity / resilience features (Level 1 proxies).

Absorption, replenishment and exhaustion are labelled PROXIES: Level 1 cannot directly identify
hidden/iceberg liquidity or queue dynamics. Nothing here infers Level 2 depth.
"""
from __future__ import annotations
import numpy as np
from .quote_state import quote_validity


def spread_features(q):
    v = quote_validity(q)["valid"]
    mid = (q["bid_px"] + q["ask_px"]) / 2.0
    abs_spread = np.where(v, q["ask_px"] - q["bid_px"], np.nan)
    rel_spread_bps = np.where(v & (mid > 0), 1e4 * (q["ask_px"] - q["bid_px"]) / mid, np.nan)
    depth = np.where(v, q["bid_sz"] + q["ask_sz"], np.nan)
    return dict(abs_spread=abs_spread, rel_spread_bps=rel_spread_bps, top_depth=depth)


def spread_change(abs_spread):
    d = np.full(len(abs_spread), np.nan); d[1:] = abs_spread[1:] - abs_spread[:-1]
    return d


def depth_depletion_replenishment(depth):
    """Per-event change in displayed top-of-book depth: negative=depletion, positive=replenishment
    (PROXY — cannot distinguish cancellation from execution at Level 1)."""
    d = np.full(len(depth), np.nan); d[1:] = depth[1:] - depth[:-1]
    return dict(depth_change=d,
                depletion=np.where(np.isfinite(d), np.minimum(d, 0.0), np.nan),
                replenishment=np.where(np.isfinite(d), np.maximum(d, 0.0), np.nan))


def quote_update_intensity(ts, valid, window_ns):
    """Count of valid quote updates in a trailing window (liquidity/activity proxy)."""
    ts = np.asarray(ts); out = np.full(len(ts), np.nan)
    vi = valid.astype(int); cs = np.cumsum(vi)
    for i in range(len(ts)):
        j = np.searchsorted(ts, ts[i] - window_ns, side="right")
        out[i] = cs[i] - (cs[j - 1] if j > 0 else 0)
    return out
