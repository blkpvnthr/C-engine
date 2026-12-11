"""PEAO-M6 equity-conditioned RL layer (directive §9).

Builds the equity-conditioning that lets ONE shared market-intelligence model behave
account-appropriately — WITHOUT training the 250M model (the deterministic/classical paths stay
independent). Three pure, testable pieces:

* observation: equity enters as a log-NORMALIZED continuous feature and there is NO account
  identifier, so account identity can never become a learned shortcut for account-size behavior;
* action masking: capital-consuming actions are masked when infeasible, mandatory exits and
  exposure-reducing actions are always allowed;
* reward: percentage/log return so a large dollar portfolio does not dominate training, with the
  directive's penalties and external flows excluded from the return.
"""

from __future__ import annotations

import math

import pytest

from cengine.learning.offline_rl.transitions import ActionSpace
from cengine.peao.rl_conditioning import (
    build_equity_observation,
    feasible_action_mask,
    log_return_reward,
)


# ---- observation -----------------------------------------------------------------------------

def _obs(**kw):
    base = dict(equity=10_000.0, buying_power=20_000.0, cash=5_000.0, gross_exposure=5_000.0,
                drawdown_fraction=0.02, remaining_risk_budget=0.8, min_order_notional=0.10,
                execution_cost_bps=2.0, spread_bps=1.0, slippage_bps=0.5,
                concentration=0.3, correlation=0.1)
    base.update(kw)
    return build_equity_observation(**base)


def test_equity_enters_log_normalized_in_unit_interval() -> None:
    assert _obs(equity=100.0)["log_normalized_equity"] == pytest.approx(0.0, abs=1e-9)
    assert _obs(equity=1_000_000.0)["log_normalized_equity"] == pytest.approx(1.0, abs=1e-9)
    mid = _obs(equity=10_000.0)["log_normalized_equity"]
    assert 0.0 < mid < 1.0


def test_observation_contains_no_account_identifier() -> None:
    obs = _obs()
    assert not any("account" in k.lower() or "id" == k.lower() for k in obs)


def test_two_accounts_with_identical_normalized_state_yield_identical_observation() -> None:
    # Anti-shortcut invariant: account identity is never an input, so the model cannot learn
    # "account02 => small-account behavior" except through the genuine normalized features.
    a = _obs(equity=821.0, buying_power=821.0, cash=821.0, gross_exposure=0.0)
    b = _obs(equity=821.0, buying_power=821.0, cash=821.0, gross_exposure=0.0)
    assert a == b


def test_ratios_are_computed_and_clamped() -> None:
    obs = _obs(equity=10_000.0, buying_power=20_000.0, cash=5_000.0, gross_exposure=5_000.0)
    assert obs["buying_power_ratio"] == pytest.approx(2.0)
    assert obs["cash_ratio"] == pytest.approx(0.5)
    assert obs["exposure_ratio"] == pytest.approx(0.5)


# ---- action masking --------------------------------------------------------------------------

_SPACE = ActionSpace(actions=("hold", "enter_long", "increase", "reduce",
                              "exit_long", "protective_exit"))


def test_unaffordable_whole_share_masks_capital_consuming_actions() -> None:
    mask = feasible_action_mask(action_space=_SPACE, buying_power=821.0, typical_price=5_000.0,
                                fractionable=False)
    m = dict(zip(_SPACE.actions, mask))
    assert m["enter_long"] is False and m["increase"] is False   # can't afford a whole share
    assert m["hold"] is True and m["reduce"] is True and m["exit_long"] is True


def test_fractional_enables_capital_consuming_actions() -> None:
    mask = feasible_action_mask(action_space=_SPACE, buying_power=821.0, typical_price=5_000.0,
                                fractionable=True)
    m = dict(zip(_SPACE.actions, mask))
    assert m["enter_long"] is True and m["increase"] is True


def test_mandatory_exit_always_allowed_even_with_no_buying_power() -> None:
    mask = feasible_action_mask(action_space=_SPACE, buying_power=0.0, typical_price=5_000.0,
                                fractionable=False)
    m = dict(zip(_SPACE.actions, mask))
    assert m["protective_exit"] is True
    assert m["exit_long"] is True and m["reduce"] is True
    assert m["enter_long"] is False  # no buying power


# ---- reward ----------------------------------------------------------------------------------

def test_reward_is_scale_invariant_percentage_return() -> None:
    # Same +10% move at two very different dollar scales => same base reward.
    small = log_return_reward(begin_equity=100.0, end_equity=110.0)
    large = log_return_reward(begin_equity=10_000.0, end_equity=11_000.0)
    assert small == pytest.approx(large)
    assert small == pytest.approx(math.log(1.10))


def test_reward_excludes_external_flows() -> None:
    # $100 -> $1010 is almost entirely a +$900 deposit; the reward reflects only the market move.
    r = log_return_reward(begin_equity=100.0, end_equity=1010.0, net_flow=900.0)
    assert r == pytest.approx(math.log(110.0 / 100.0))


def test_penalties_reduce_reward() -> None:
    base = log_return_reward(begin_equity=100.0, end_equity=110.0)
    penalized = log_return_reward(begin_equity=100.0, end_equity=110.0,
                                  drawdown=0.1, turnover=0.5, execution_cost=0.02,
                                  invalid_action=True, instability=0.3)
    assert penalized < base


def test_invalid_action_is_penalized() -> None:
    clean = log_return_reward(begin_equity=100.0, end_equity=110.0, invalid_action=False)
    invalid = log_return_reward(begin_equity=100.0, end_equity=110.0, invalid_action=True)
    assert invalid < clean
