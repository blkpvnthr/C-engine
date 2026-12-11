# PEAO-M6 — Equity-Conditioned Reinforcement Learning

**Status: IMPLEMENTATION COMPLETE (conditioning layer). No model is trained — by design.**

Module: `cengine/peao/rl_conditioning.py`. Tests: `tests/test_peao_rl_conditioning.py` — **11
passing**. Closes gap **G9** (equity-conditioned observation/reward/action-masking).

Per the directive, PEAO must *not* depend on training the 250M model, and the deterministic and
classical optimization paths (M1–M4, M7) must operate independently — they do. M6 supplies the
equity-conditioning layer that lets **one** shared market-intelligence model behave
account-appropriately, plugging into the existing `cengine.learning.offline_rl` abstractions
(`ActionSpace`, `MANDATORY_EXIT_ACTIONS`) on `main`.

## 1. Observation (`build_equity_observation`)

Produces the directive's observation vector: `log_normalized_equity` (log10 equity scaled to
[0,1] over \$100–\$1M), `buying_power_ratio`, `cash_ratio`, `exposure_ratio`, `drawdown_fraction`,
`remaining_risk_budget`, `min_order_notional_ratio`, `execution_cost_bps`, `spread_bps`,
`slippage_bps`, `concentration`, `correlation`.

**Anti-shortcut invariant (tested):** the observation contains **no account identifier**, and two
accounts with identical normalized state produce identical observations. Account identity can
therefore never become a learned shortcut for account-size behavior — equity enters only as a
genuine normalized feature.

## 2. Action masking (`feasible_action_mask`)

Dynamic feasibility mask over an `ActionSpace`: capital-consuming actions (enter/increase/buy)
are masked when infeasible — no buying power, or an unaffordable whole share without fractional
capability — while **mandatory exits** (`MANDATORY_EXIT_ACTIONS`) and exposure-reducing actions
(reduce/exit/sell/hold) are **always allowed**. This is the RL-side expression of the verified
M1 mechanism: a small whole-share account simply cannot take certain entries, and the mask says
so rather than letting the policy propose infeasible actions.

## 3. Reward (`log_return_reward`)

Percentage/log-return base reward (`log((end_equity − net_flow) / begin_equity)`), so a large
dollar portfolio cannot dominate training through larger dollar profits (tested: +10% at \$100 and
at \$10,000 give identical reward). External flows are excluded from the return. Penalties for
drawdown, turnover, execution cost, invalid actions, and policy instability (directive §9).

## 4. Boundary

M6 is the conditioning *interface*, training-free. It composes with the existing offline-RL
framework (BC/CQL/IQL/FQE, `ReplayEnvironment`, champion/challenger) when genuine execution
lifecycles exist; until then those tasks remain `INSUFFICIENT_DATA` and PEAO's value is delivered
by the deterministic paths. The separate 250M CDIA effort lives on the `rl` worktree; M6 does not
depend on it and does not import it.
