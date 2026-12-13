"""V13 — long-only weight generators: baselines, time-series & cross-sectional momentum, short-term
reversal, and a volatility-targeting overlay. Every signal at rebalance close d uses ONLY data through d.

A target-weight matrix (D,N) has finite entries only on rebalance days (month-end trading days by
default); all other days are 'hold'. Weights are long-only and sum to <= 1 (remainder = cash).
"""
from __future__ import annotations
import numpy as np
import pandas as pd


def month_end_idx(dates):
    """Indices of the last trading day in each calendar month."""
    s = pd.Series(np.arange(len(dates)), index=dates)
    return s.groupby([dates.year, dates.month]).last().to_numpy()


def week_end_idx(dates):
    s = pd.Series(np.arange(len(dates)), index=dates)
    iso = dates.isocalendar()
    return s.groupby([iso.year.to_numpy(), iso.week.to_numpy()]).last().to_numpy()


def trailing_return(close, d, lookback, skip=0):
    """(N,) total return over [d-skip-lookback, d-skip], NaN where insufficient/absent."""
    a = d - skip - lookback; b = d - skip
    if a < 0:
        return np.full(close.shape[1], np.nan)
    out = close[b] / close[a] - 1.0
    out[~np.isfinite(close[a]) | ~np.isfinite(close[b]) | (close[a] <= 0)] = np.nan
    return out


# Leveraged / inverse products: structurally decaying derivatives, NOT assets to rank cross-sectionally.
LEVERAGED_INVERSE = ["TQQQ", "SQQQ", "UPRO", "SPXU", "SOXL", "SOXS", "TNA", "TZA", "RWM", "TECL", "TECS"]


def clean_universe(panel):
    bad = set(LEVERAGED_INVERSE)
    return [s for s in panel.symbols if s not in bad]


# ---------- baselines ----------
def const_weight(panel, weights, rebalance="M"):
    """Rebalance monthly to a fixed {symbol: weight} target (so overlays can re-scale it)."""
    D, N = panel.close.shape
    tgt = np.full((D, N), np.nan)
    idx = {s: panel.symbols.index(s) for s in weights}
    reb = month_end_idx(panel.dates) if rebalance == "M" else week_end_idx(panel.dates)
    for d in reb:
        if all(panel.elig[d, idx[s]] for s in weights):
            row = np.zeros(N)
            for s, w in weights.items():
                row[idx[s]] = w
            tgt[d] = row
    return tgt


def const_weight_equal(panel, universe, rebalance="M"):
    """Equal-weight the eligible members of a fixed universe, rebalanced monthly."""
    D, N = panel.close.shape
    tgt = np.full((D, N), np.nan)
    umask = _umask(panel, universe)
    reb = month_end_idx(panel.dates) if rebalance == "M" else week_end_idx(panel.dates)
    for d in reb:
        ok = panel.elig[d] & umask
        k = ok.sum()
        if k:
            tgt[d] = np.where(ok, 1.0 / k, 0.0)
    return tgt


def risk_parity(panel, universe=None, vol_lookback=60, rebalance="M"):
    """Long-only inverse-volatility (naive risk parity): weight_j proportional to 1/trailing-vol_j."""
    D, N = panel.close.shape
    tgt = np.full((D, N), np.nan)
    umask = _umask(panel, universe)
    rets = panel.rets
    reb = month_end_idx(panel.dates) if rebalance == "M" else week_end_idx(panel.dates)
    for d in reb:
        lo = max(0, d - vol_lookback + 1)
        seg = rets[lo:d + 1]
        vol = np.nanstd(seg, axis=0)
        ok = panel.elig[d] & umask & np.isfinite(vol) & (vol > 0)
        if ok.sum() == 0:
            tgt[d] = np.zeros(N); continue
        iv = np.where(ok, 1.0 / vol, 0.0)
        tgt[d] = iv / iv.sum()
    return tgt


def buy_hold(panel, sym):
    D, N = panel.close.shape
    tgt = np.full((D, N), np.nan)
    j = panel.symbols.index(sym)
    first = np.argmax(panel.elig[:, j])
    tgt[first] = 0.0 * np.ones(N); tgt[first, :] = 0.0; tgt[first, j] = 1.0
    return tgt


def equal_weight(panel, rebalance="M"):
    D, N = panel.close.shape
    tgt = np.full((D, N), np.nan)
    reb = month_end_idx(panel.dates) if rebalance == "M" else week_end_idx(panel.dates)
    for d in reb:
        elig = panel.elig[d]
        k = elig.sum()
        if k:
            tgt[d] = np.where(elig, 1.0 / k, 0.0)
    return tgt


def sixty_forty(panel):
    D, N = panel.close.shape
    tgt = np.full((D, N), np.nan)
    a, b = panel.symbols.index("SPY"), panel.symbols.index("IEF")
    for d in month_end_idx(panel.dates):
        if panel.elig[d, a] and panel.elig[d, b]:
            row = np.zeros(N); row[a] = 0.6; row[b] = 0.4; tgt[d] = row
    return tgt


# ---------- momentum / reversal ----------
def ts_momentum(panel, lookback=252, rebalance="M", universe=None):
    """Long-only absolute momentum: equal-weight the eligible names with trailing return > 0; else cash."""
    D, N = panel.close.shape
    tgt = np.full((D, N), np.nan)
    umask = _umask(panel, universe)
    reb = month_end_idx(panel.dates) if rebalance == "M" else week_end_idx(panel.dates)
    for d in reb:
        tr = trailing_return(panel.close, d, lookback)
        pick = np.isfinite(tr) & (tr > 0) & panel.elig[d] & umask
        k = pick.sum()
        tgt[d] = np.where(pick, 1.0 / k, 0.0) if k else np.zeros(N)
    return tgt


def xs_momentum(panel, lookback=252, skip=21, k=10, rebalance="M", universe=None):
    """Cross-sectional 12-1 momentum: long the top-k eligible names by trailing (lookback, skip)."""
    D, N = panel.close.shape
    tgt = np.full((D, N), np.nan)
    umask = _umask(panel, universe)
    reb = month_end_idx(panel.dates) if rebalance == "M" else week_end_idx(panel.dates)
    for d in reb:
        tr = trailing_return(panel.close, d, lookback, skip=skip)
        ok = np.isfinite(tr) & panel.elig[d] & umask
        if ok.sum() == 0:
            tgt[d] = np.zeros(N); continue
        order = np.argsort(np.where(ok, tr, -np.inf))[::-1]
        chosen = order[:min(k, int(ok.sum()))]
        row = np.zeros(N); row[chosen] = 1.0 / len(chosen); tgt[d] = row
    return tgt


def st_reversal(panel, lookback=21, k=10, rebalance="M", universe=None):
    """Short-term reversal: long the bottom-k eligible names by trailing short-horizon return."""
    D, N = panel.close.shape
    tgt = np.full((D, N), np.nan)
    umask = _umask(panel, universe)
    reb = month_end_idx(panel.dates) if rebalance == "M" else week_end_idx(panel.dates)
    for d in reb:
        tr = trailing_return(panel.close, d, lookback)
        ok = np.isfinite(tr) & panel.elig[d] & umask
        if ok.sum() == 0:
            tgt[d] = np.zeros(N); continue
        order = np.argsort(np.where(ok, tr, np.inf))     # ascending: worst first
        chosen = order[:min(k, int(ok.sum()))]
        row = np.zeros(N); row[chosen] = 1.0 / len(chosen); tgt[d] = row
    return tgt


def _umask(panel, universe):
    if universe is None:
        return np.ones(len(panel.symbols), bool)
    keep = set(universe)
    return np.array([s in keep for s in panel.symbols])


# ---------- volatility-targeting overlay (Moreira-Muir style) ----------
def vol_target_overlay(panel, target, target_vol=0.12, vol_lookback=20, cap=1.0):
    """Scale a target-weight matrix each rebalance so the portfolio's recent realized vol ~ target_vol.
    Causal: uses the trailing realized vol of the CURRENT target basket through the rebalance day."""
    D, N = panel.close.shape
    rets = panel.rets
    out = np.full((D, N), np.nan)
    reb = np.where(np.isfinite(target).any(axis=1))[0]
    for d in reb:
        w = np.where(np.isfinite(target[d]), target[d], 0.0)
        s = w.sum()
        if s <= 0:
            out[d] = w; continue
        wn = w / s
        lo = max(0, d - vol_lookback + 1)
        seg = rets[lo:d + 1]                      # trailing realized returns through close d
        port = np.nansum(seg * wn[None, :], axis=1)
        rv = np.nanstd(port) * np.sqrt(252) if np.isfinite(port).any() else np.nan
        scale = min(cap, target_vol / rv) if (rv and rv > 0) else cap
        out[d] = w * scale                         # scales gross exposure; remainder to cash
    return out
