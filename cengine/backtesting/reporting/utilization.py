"""§8 — capital-utilization analytics.

Summarizes how much of an account's equity is actually deployed in positions across the backtest
horizon, from the same immutable equity records that feed every other report. Under-deployment —
the pathology behind the $821 inactivity (whole-share starvation) — thereby becomes a first-class,
reconciled, reported quantity rather than something inferred by eye. Undefined (no sessions) is
reported as ``None``, never fabricated as zero.
"""
from __future__ import annotations

from statistics import median


def capital_utilization(records, *, idle_threshold: float = 0.01) -> dict:
    """Per-session deployed fraction = position_market_value / equity.

    ``idle_threshold`` is the deployed fraction below which a session counts as idle (default 1%).
    Returns mean/median/max deployed fraction and the idle/active session shares. All ``None`` when
    there are no sessions.
    """
    fracs = []
    for r in records:
        eq = r.equity_ticks
        frac = (r.position_market_value_ticks / eq) if eq > 0 else 0.0
        fracs.append(frac)

    n = len(fracs)
    if n == 0:
        return {"n_sessions": 0, "mean_deployed_fraction": None,
                "median_deployed_fraction": None, "max_deployed_fraction": None,
                "pct_sessions_idle": None, "pct_sessions_active": None,
                "idle_threshold": idle_threshold}

    idle = sum(1 for f in fracs if f < idle_threshold)
    return {
        "n_sessions": n,
        "mean_deployed_fraction": sum(fracs) / n,
        "median_deployed_fraction": median(fracs),
        "max_deployed_fraction": max(fracs),
        "pct_sessions_idle": idle / n,
        "pct_sessions_active": (n - idle) / n,
        "idle_threshold": idle_threshold,
    }
