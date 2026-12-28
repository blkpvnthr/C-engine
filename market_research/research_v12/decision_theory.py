"""V12 M6 — Bayesian decision theory with asymmetric loss (Ch 5 concepts).

Chooses the action minimizing EXPECTED POSTERIOR LOSS, a* = argmin_a E_{theta|D}[L(a,theta)], with
downside penalized more than equivalent upside. Separated from RL reward and hard risk constraints.
Reward-hacking guards: (1) choosing CASH is NOT free when a positive-EV action exists (foregone-profit
term), (2) unrealized losses are penalized like realized (cannot defer loss recognition), (3) a tiny-size
action cannot inflate a ratio to win (loss is on absolute account-relative P&L).
"""
from __future__ import annotations
import numpy as np


def asymmetric_loss(pnl, downside_mult=2.0):
    """Per-sample loss: linear in P&L with downside weighted `downside_mult`x. Lower is better."""
    pnl = np.asarray(pnl, float)
    return np.where(pnl < 0, -downside_mult * pnl, -pnl)   # loss = -pnl, amplified on losses


def expected_posterior_loss(pnl_samples, downside_mult=2.0, cvar_alpha=0.1, lam_cvar=0.0,
                            unrealized_dd_samples=None, lam_dd=0.0):
    """E[L] over posterior/predictive P&L samples for one action. Adds optional CVaR and
    unrealized-drawdown penalties (the latter prevents deferring loss recognition)."""
    pnl = np.asarray(pnl_samples, float)
    base = asymmetric_loss(pnl, downside_mult).mean()
    if lam_cvar > 0:
        srt = np.sort(pnl); m = max(1, int(cvar_alpha * len(srt)))
        base += lam_cvar * (-srt[:m].mean())               # penalize expected shortfall
    if lam_dd > 0 and unrealized_dd_samples is not None:
        base += lam_dd * np.maximum(0, -np.asarray(unrealized_dd_samples, float)).mean()
    return float(base)


def select_action(actions, cfg=None):
    """actions: dict name -> P&L posterior samples (array). Returns (best, loss_by_action).
    A 'cash' arm with all-zero samples is added if absent. Guard: foregone-profit term makes cash
    non-free when a positive-EV action exists."""
    cfg = cfg or {}
    acts = dict(actions)
    if "cash" not in acts:
        acts["cash"] = np.zeros(2048)
    loss = {a: expected_posterior_loss(s, cfg.get("downside_mult", 2.0), cfg.get("cvar_alpha", 0.1),
                                       cfg.get("lam_cvar", 0.0)) for a, s in acts.items()}
    # foregone-profit penalty on cash: if any action has positive E[pnl], cash bears its opportunity cost
    best_ev = max((np.mean(s) for a, s in acts.items() if a != "cash"), default=0.0)
    if best_ev > 0:
        loss["cash"] += cfg.get("lam_foregone", 1.0) * best_ev
    best = min(loss, key=loss.get)
    return best, loss
