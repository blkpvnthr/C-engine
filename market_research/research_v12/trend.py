"""V12 M17 — causal multiscale trend features (daily SMA60/SMA260 + derived), from the session store.

Daily closes = RTH session closes in chronological order. Trend state at session S uses ONLY closes
strictly before S (excludes S's own incomplete daily close — the M17 causality rule). Requires >=260
prior valid closes else masked. Vectorized per instrument (cumsum rolling means); O(1) lookup per
session. No CSV backfill, no look-ahead. Intraday completed-bar SMAs are computed per session.
"""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST

FAST, SLOW = 60, 260


def _roll_mean(x, w):
    """Trailing mean over the previous w elements, at each position (strictly-before: result[i] uses
    x[i-w:i]). result[i] NaN for i<w."""
    c = np.concatenate([[0.0], np.cumsum(x)])
    out = np.full(len(x), np.nan)
    if len(x) >= w:
        idx = np.arange(w, len(x) + 1)
        out[idx - 1] = (c[idx] - c[idx - w]) / w   # mean of x[i-w:i] placed at i-1? adjust below
    # want result at session row r to use closes strictly before r; handled by caller via valid-index p
    return out


def build_trend_tables(store, sess):
    """Return dict of (n_sessions, N) arrays of causal daily trend features, indexed by chronological
    session row, plus sid_to_row. Masked (NaN/False) where <SLOW prior valid closes."""
    n = len(sess); N = len(store.symbols)
    order = sorted(range(n), key=lambda i: sess[i]["date"])
    sid_to_row = {}
    closes = np.full((n, N), np.nan)
    for row, i in enumerate(order):
        sid = sess[i]["id"]; sid_to_row[sid] = row
        bars = np.asarray(store.read(sid).bars); c = bars[-1, :, 3]
        elig = np.isfinite(bars).all((0, 2)) & (c > 0)
        closes[row] = np.where(elig, c, np.nan)

    keys = ["available", "bullish", "strength", "slope_fast", "slope_slow", "accel",
            "dist_fast", "dist_slow", "crossover_age", "vol_norm_strength"]
    T = {k: np.zeros((n, N)) for k in keys}
    T["available"][:] = 0.0
    for j in range(N):
        col = closes[:, j]
        valid_rows = np.where(np.isfinite(col))[0]
        v = col[valid_rows]                                # chronological valid closes
        if len(v) < SLOW + 11:
            continue
        # trailing means using strictly-prior valid closes: trend for valid position p uses v[:p]
        for p in range(SLOW, len(v)):
            r = valid_rows[p]                              # session row whose close is v[p]
            smaF = v[p - FAST:p].mean(); smaS = v[p - SLOW:p].mean()
            if smaS <= 0:
                continue
            strength = (smaF - smaS) / smaS
            smaF5 = v[p - FAST - 5:p - 5].mean(); smaS5 = v[p - SLOW - 5:p - 5].mean()
            smaF10 = v[p - FAST - 10:p - 10].mean()
            slopeF = (smaF - smaF5) / smaF5 if smaF5 > 0 else 0.0
            slopeS = (smaS - smaS5) / smaS5 if smaS5 > 0 else 0.0
            accel = slopeF - ((smaF5 - smaF10) / smaF10 if smaF10 > 0 else 0.0)
            px = v[p - 1]
            vol = np.std(np.diff(v[p - FAST:p]) / v[p - FAST:p - 1]) if p >= FAST + 1 else 1e-9
            T["available"][r, j] = 1.0
            T["bullish"][r, j] = 1.0 if smaF > smaS else 0.0
            T["strength"][r, j] = strength
            T["slope_fast"][r, j] = slopeF
            T["slope_slow"][r, j] = slopeS
            T["accel"][r, j] = accel
            T["dist_fast"][r, j] = (px - smaF) / smaF if smaF > 0 else 0.0
            T["dist_slow"][r, j] = (px - smaS) / smaS if smaS > 0 else 0.0
            T["vol_norm_strength"][r, j] = strength / (vol + 1e-9)
        # crossover age over valid positions: trailing run of same sign(strength)
        strseries = np.full(len(v), np.nan)
        for p in range(SLOW, len(v)):
            s2 = v[p - SLOW:p].mean()
            strseries[p] = v[p - FAST:p].mean() - s2 if s2 > 0 else np.nan
        sign = np.sign(strseries)
        age = 0
        for p in range(SLOW, len(v)):
            if p > SLOW and sign[p] == sign[p - 1]:
                age += 1
            else:
                age = 0
            T["crossover_age"][valid_rows[p], j] = age
    return T, sid_to_row, closes


def trend_at(tables, row, j):
    T = tables
    if not T["available"][row, j]:
        return dict(available=False)
    return dict(available=True, bullish=bool(T["bullish"][row, j]), strength=float(T["strength"][row, j]),
                slope_fast=float(T["slope_fast"][row, j]), slope_slow=float(T["slope_slow"][row, j]),
                accel=float(T["accel"][row, j]), dist_fast=float(T["dist_fast"][row, j]),
                dist_slow=float(T["dist_slow"][row, j]), crossover_age=float(T["crossover_age"][row, j]),
                vol_norm_strength=float(T["vol_norm_strength"][row, j]))


def intraday_sma_features(bars, j, upto_bar):
    cl = bars[:upto_bar, j, 3]; cl = cl[np.isfinite(cl) & (cl > 0)]
    out = {}
    for fast, slow in [(5, 15), (15, 30), (30, 60)]:
        if len(cl) >= slow:
            f = cl[-fast:].mean(); s = cl[-slow:].mean()
            out[f"sma_{fast}_{slow}_spread"] = float((f - s) / s) if s > 0 else 0.0
        else:
            out[f"sma_{fast}_{slow}_spread"] = 0.0
    out["intraday_up"] = float(out.get("sma_30_60_spread", 0) > 0)
    return out
