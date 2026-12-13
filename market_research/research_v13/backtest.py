"""V13 — causal long-only portfolio simulator + net performance metrics.

Semantics (no look-ahead): target weights are decided at the CLOSE of a rebalance day t from data <= t and
are HELD INTO day t+1, so a 1-day implementation lag separates every signal from the return it earns.
Between rebalances, held weights drift with realized returns; turnover cost at each rebalance is charged
against the DRIFTED weights (realistic), as cost_bps_per_side * sum|w_target - w_drifted|. Cash earns 0
(conservative). Metrics are computed on NET daily returns restricted to a split window, while the
simulation itself runs over all history so trailing-lookback signals have genuine warmup.
"""
from __future__ import annotations
import numpy as np

ANN = 252.0


def simulate(panel, target, cost_bps_per_side=5.0):
    """target: (D,N) target weights; a row with any finite entry is a rebalance at that day's close.
    Returns dict of per-day (D,) arrays: net, gross, exposure, turnover, cost."""
    rets = panel.rets
    D, N = panel.close.shape
    h = np.zeros(N)                      # held weights into the current day (sum <= 1; rest cash)
    net = np.zeros(D); gross = np.zeros(D); expo = np.zeros(D); turn = np.zeros(D); costs = np.zeros(D)
    cps = cost_bps_per_side / 1e4
    for d in range(D):
        r = rets[d]
        rok = np.where(np.isfinite(r), r, 0.0)
        g = float(np.sum(h * rok))       # gross return earned today by weights held into today
        gross[d] = g; expo[d] = float(h.sum())
        # drift held weights to end of day (renormalize vs total equity incl cash)
        denom = 1.0 + g
        h = (h * (1.0 + rok)) / denom if denom > 0 else h
        cost_today = 0.0
        if np.isfinite(target[d]).any():
            tw = np.where(np.isfinite(target[d]), target[d], 0.0)
            tw = np.where(panel.elig[d], tw, 0.0)       # cannot hold a non-trading name
            s = tw.sum()
            if s > 1.0 + 1e-9:                          # enforce long-only <=100% invested
                tw = tw / s
            t = float(np.abs(tw - h).sum())
            cost_today = cps * t
            turn[d] = t
            h = tw                                      # held into tomorrow
        net[d] = g - cost_today
        costs[d] = cost_today
    return dict(net=net, gross=gross, exposure=expo, turnover=turn, cost=costs)


def metrics(net, idx=None):
    r = net if idx is None else net[idx]
    r = r[np.isfinite(r)]
    n = len(r)
    if n < 2:
        return dict(n=n)
    mu, sd = r.mean(), r.std(ddof=1)
    downside = r[r < 0]
    dsd = downside.std(ddof=1) if len(downside) > 1 else np.nan
    eq = np.cumprod(1.0 + r)
    dd = eq / np.maximum.accumulate(eq) - 1.0
    ann_ret = float(eq[-1] ** (ANN / n) - 1.0)
    return dict(n=int(n),
                ann_return=ann_ret,
                ann_vol=float(sd * np.sqrt(ANN)),
                sharpe=float(mu / sd * np.sqrt(ANN)) if sd > 0 else 0.0,
                sortino=float(mu / dsd * np.sqrt(ANN)) if dsd and dsd > 0 else None,
                max_drawdown=float(dd.min()),
                total_return=float(eq[-1] - 1.0),
                cum_equity=float(eq[-1]))


def exposure_turnover(res, idx):
    return dict(avg_exposure=float(np.nanmean(res["exposure"][idx])),
                ann_turnover=float(np.nansum(res["turnover"][idx]) * ANN / len(idx)),
                total_cost_drag=float(np.nansum(res["cost"][idx])))


def summarize(panel, res, split_idxs):
    out = {}
    for sp, idx in split_idxs.items():
        if len(idx) == 0:
            continue
        m = metrics(res["net"], idx); m.update(exposure_turnover(res, idx))
        m["gross_sharpe"] = metrics(res["gross"], idx).get("sharpe")
        out[sp] = m
    return out
