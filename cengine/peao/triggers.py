"""PEAO optimization triggers (PEAO-M7, directive §10).

Pure decision logic for *when* to re-optimize an account's policy, designed so the asynchronous
scheduler never blocks the trading loop and never over-reacts to short-term noise:

* a **cooldown** suppresses every trigger until enough time has passed since the last run;
* a **minimum-evidence** gate (``min_new_observations``) suppresses the opportunistic triggers
  (material equity change, scheduled re-evaluation, sufficient-new-observations) so the optimizer
  does not react to thin data;
* only the **risk trigger** (drawdown deterioration) bypasses the evidence gate — but it still
  respects the cooldown, because re-optimization is a research action, not a risk action (the
  native ``RiskEngine`` owns actual risk response).

The function schedules nothing and submits nothing; it returns the list of fired trigger reasons.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class TriggerConfig:
    cooldown_ns: int
    min_new_observations: int
    equity_change_frac: float
    drawdown_frac: float
    scheduled_interval_ns: int
    sufficient_observations: int


def evaluate_triggers(
    *,
    equity: float,
    last_opt_equity: float,
    drawdown_fraction: float,
    new_observations: int,
    now_ns: int,
    last_opt_ns: int,
    config: TriggerConfig,
) -> List[str]:
    """Return the fired trigger reasons (empty if none / within cooldown)."""
    if now_ns - last_opt_ns < config.cooldown_ns:
        return []

    fired: List[str] = []

    # Risk trigger — not evidence-gated.
    if drawdown_fraction >= config.drawdown_frac:
        fired.append("drawdown_deterioration")

    # Opportunistic triggers — evidence-gated.
    if new_observations >= config.min_new_observations:
        if last_opt_equity > 0 and abs(equity / last_opt_equity - 1.0) >= config.equity_change_frac:
            fired.append("material_equity_change")
        if now_ns - last_opt_ns >= config.scheduled_interval_ns:
            fired.append("scheduled_reevaluation")
        if new_observations >= config.sufficient_observations:
            fired.append("sufficient_new_observations")

    return fired
