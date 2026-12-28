"""§13 — deterministic-teacher demonstration pipeline for behavioral cloning.

Rolls a DETERMINISTIC teacher policy through the canonical :class:`TradingEnv` and records the
(observation, action-mask, chosen-action, reward, info) tuples BC will imitate. The teacher is a
transparent profit-funded-lifecycle-flavored rule over the env's causal observation — it is an
initialization teacher, NOT an oracle. Demonstrations include winning, losing and abstention
decisions (not only profitable ones).

Engineering verification (§13): synthetic/uncertified demonstrations are permitted now; genuine
historical demonstrations are admitted for ECONOMIC training only once the admission gates pass.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .trading_env import ACTIONS, TradingEnv

# stable feature order for the observation vector consumed by learners
OBS_KEYS = ("bar_return", "lower_wick_frac", "upper_wick_frac", "holding",
            "deployed_fraction", "unrealized_return", "cash_fraction", "progress")


def obs_vector(obs: dict) -> list[float]:
    return [float(obs.get(k, 0.0)) for k in OBS_KEYS]


@dataclass
class Demonstration:
    observation: list[float]
    mask: list[bool]                 # per-ACTIONS validity
    action: int                      # teacher's chosen action index
    reward: float = 0.0
    info: dict = field(default_factory=dict)


def pbm_like_teacher(obs: dict, mask: dict) -> int:
    """Deterministic profit-funded-flavored teacher over env observations.

    Flat: enter (BUY) on an up-bar with a long lower wick (pin-like rejection); else keep cash.
    Holding: protect (LIQUIDATE) on a material unrealized loss; add on continuation when lightly
    deployed; else hold. Strictly long-only — never proposes a short."""
    def idx(a):
        return ACTIONS.index(a)
    holding = obs.get("holding", 0.0) > 0.5
    if not holding:
        if mask.get("BUY") and obs.get("bar_return", 0) > 0 and obs.get("lower_wick_frac", 0) > 0.4:
            return idx("BUY")
        return idx("MAINTAIN_CASH")
    # holding
    if mask.get("LIQUIDATE") and obs.get("unrealized_return", 0) < -0.02:
        return idx("LIQUIDATE")
    if mask.get("ADD") and obs.get("bar_return", 0) > 0 and obs.get("deployed_fraction", 1) < 0.3:
        return idx("ADD")
    return idx("HOLD")


def generate_demonstrations(symbol: str, bars, *, starting_equity_dollars: float, teacher=None,
                            risk_gate=None, max_steps: int | None = None) -> list[Demonstration]:
    """Roll the teacher through a fresh TradingEnv and collect demonstrations."""
    teacher = teacher or pbm_like_teacher
    env = TradingEnv(symbol, bars, starting_equity_dollars=starting_equity_dollars,
                     risk_gate=risk_gate)
    obs, info = env.reset(seed=0)
    demos: list[Demonstration] = []
    steps = 0
    while True:
        mask = env.action_mask()
        action = teacher(obs, mask)
        nobs, reward, terminated, truncated, info = env.step(action)
        demos.append(Demonstration(
            observation=obs_vector(obs), mask=[bool(mask[a]) for a in ACTIONS],
            action=action, reward=reward,
            info={"position": info.get("position", 0), "equity": info.get("equity", 0.0)}))
        obs = nobs
        steps += 1
        if terminated or truncated or (max_steps is not None and steps >= max_steps):
            break
    return demos
