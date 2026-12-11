"""Equity-conditioned RL layer (PEAO-M6, directive §9).

Lets ONE shared market-intelligence model behave account-appropriately via equity conditioning,
**without training the 250M model** — the deterministic/classical PEAO paths (M1–M4, M7) operate
independently of anything here. Three pure, reusable pieces that plug into the existing
``cengine.learning.offline_rl`` abstractions:

* :func:`build_equity_observation` — the directive's observation vector. Equity enters as a
  log-NORMALIZED continuous feature and **no account identifier is present**, so account identity
  can never become a learned shortcut for account-size behavior (directive: "prevent account
  identity from becoming an unintended shortcut").
* :func:`feasible_action_mask` — dynamic masking: capital-consuming actions are masked when
  infeasible (no buying power, or an unaffordable whole share without fractional capability);
  mandatory exits and exposure-reducing actions are always allowed.
* :func:`log_return_reward` — percentage/log-return reward so a large dollar portfolio does not
  dominate training, with the directive's penalties and external flows excluded from the return.

Nothing here submits orders; it produces observations, masks, and scalar rewards only.
"""

from __future__ import annotations

import math
from typing import Dict, List

from cengine.learning.offline_rl.transitions import MANDATORY_EXIT_ACTIONS, ActionSpace

# Log-equity normalization anchors ($100 .. $1,000,000).
_EQ_LO = 2.0  # log10(100)
_EQ_HI = 6.0  # log10(1_000_000)

# Capital-consuming action name hints (require buying-power feasibility).
_CAPITAL_CONSUMING_HINTS = ("enter", "increase", "buy", "add", "open", "long")
# Always-allowed hints (reduce exposure or do nothing).
_ALWAYS_ALLOWED_HINTS = ("hold", "no_trade", "noop", "reduce", "exit", "sell", "close", "decrease")


def _clamp01(x: float) -> float:
    return min(1.0, max(0.0, x))


def build_equity_observation(
    *,
    equity: float,
    buying_power: float,
    cash: float,
    gross_exposure: float,
    drawdown_fraction: float,
    remaining_risk_budget: float,
    min_order_notional: float,
    execution_cost_bps: float,
    spread_bps: float,
    slippage_bps: float,
    concentration: float,
    correlation: float,
) -> Dict[str, float]:
    """Build the equity-conditioned observation (directive §9). No account identifier is included."""
    if equity > 0:
        log_norm = _clamp01((math.log10(equity) - _EQ_LO) / (_EQ_HI - _EQ_LO))
        bp_ratio = buying_power / equity
        cash_ratio = cash / equity
        exposure_ratio = gross_exposure / equity
        min_notional_ratio = min_order_notional / equity
    else:
        log_norm = 0.0
        bp_ratio = cash_ratio = exposure_ratio = min_notional_ratio = 0.0
    return {
        "log_normalized_equity": log_norm,
        "buying_power_ratio": bp_ratio,
        "cash_ratio": cash_ratio,
        "exposure_ratio": exposure_ratio,
        "drawdown_fraction": drawdown_fraction,
        "remaining_risk_budget": remaining_risk_budget,
        "min_order_notional_ratio": min_notional_ratio,
        "execution_cost_bps": execution_cost_bps,
        "spread_bps": spread_bps,
        "slippage_bps": slippage_bps,
        "concentration": concentration,
        "correlation": correlation,
    }


def _is_capital_consuming(name: str) -> bool:
    low = name.lower()
    if low in MANDATORY_EXIT_ACTIONS:
        return False
    if any(h in low for h in _ALWAYS_ALLOWED_HINTS):
        return False
    return any(h in low for h in _CAPITAL_CONSUMING_HINTS)


def feasible_action_mask(
    *,
    action_space: ActionSpace,
    buying_power: float,
    typical_price: float,
    fractionable: bool,
) -> List[bool]:
    """Boolean mask over ``action_space.actions``: ``True`` = feasible/allowed.

    Capital-consuming actions require positive buying power and either fractional capability or
    affordability of at least one whole share. Mandatory exits and exposure-reducing actions are
    always allowed (directive: "dynamic action masking based on account feasibility, broker
    capabilities, and mandatory risk constraints").
    """
    if fractionable:
        affordable = buying_power > 0.0
    elif typical_price > 0.0:
        affordable = buying_power >= typical_price  # at least one whole share
    else:
        affordable = False
    mask: List[bool] = []
    for name in action_space.actions:
        if _is_capital_consuming(name):
            mask.append(bool(affordable))
        else:
            mask.append(True)
    return mask


def log_return_reward(
    *,
    begin_equity: float,
    end_equity: float,
    net_flow: float = 0.0,
    drawdown: float = 0.0,
    drawdown_penalty: float = 1.0,
    turnover: float = 0.0,
    turnover_penalty: float = 0.1,
    execution_cost: float = 0.0,
    cost_penalty: float = 1.0,
    invalid_action: bool = False,
    invalid_penalty: float = 1.0,
    instability: float = 0.0,
    instability_penalty: float = 0.25,
) -> float:
    """Percentage/log-return reward with the directive's penalties; external flows excluded.

    Base reward is ``log((end_equity - net_flow) / begin_equity)`` — scale-invariant, so a large
    dollar portfolio cannot dominate training purely through larger dollar profits. Returns
    ``-inf`` guard avoided: a non-positive base is treated as a large negative via the ratio floor.
    """
    market_end = end_equity - net_flow
    if begin_equity <= 0.0 or market_end <= 0.0:
        base = -1.0  # undefined/catastrophic; bounded negative rather than -inf
    else:
        base = math.log(market_end / begin_equity)
    return (
        base
        - drawdown_penalty * abs(drawdown)
        - turnover_penalty * turnover
        - cost_penalty * execution_cost
        - (invalid_penalty if invalid_action else 0.0)
        - instability_penalty * instability
    )
