"""PF10 — Tier-2 deterministic event-driven episode runner (the Python parity oracle).

Replays bars through the SAME decision and lifecycle interfaces intended for production: it marks
the PositionLifecycle at each bar close, asks the policy for an action, and applies accepted fills
to the authoritative ledger via conservative fills. Deterministic — no wall-clock, no randomness,
so a run replays byte-identically. This is the economic-validation tier; a strategy is never
certified from the vectorized Tier 1.
"""
from __future__ import annotations

from ..counterfactual import ActionType
from ..events import Fill
from ..lifecycle_state import PositionLifecycle
from .contracts import BarEvent, EpisodeResult, PolicyFn, SimConfig
from .fill_model import ConservativeFillModel


def _bps(notional_ticks: int, bps: int) -> int:
    return int(round(notional_ticks * bps / 10_000))


def require_qty(action):
    if action.quantity is None or action.quantity.units <= 0:
        raise ValueError(f"action {action.action.value} requires a positive quantity")
    return action.quantity


def run_episode(bars, policy: PolicyFn, *, symbol: str, initial_cash_ticks: int,
                config: SimConfig,
                fill_model: ConservativeFillModel | None = None) -> EpisodeResult:
    """Run one deterministic Tier-2 episode and return an :class:`EpisodeResult`."""
    fm = fill_model or ConservativeFillModel()
    lc = PositionLifecycle(symbol)
    led = lc.ledger
    cash = int(initial_cash_ticks)
    n_trades = 0
    seq = 0
    curve: list[int] = []
    bars = list(bars)
    n = len(bars)

    for index, bar in enumerate(bars):
        led.mark(bar.close_ticks)
        action = policy(led, bar, cash, index, n)
        if action is not None and action.action is not ActionType.HOLD:
            seq += 1
            cash, traded = self_apply(lc, action, bar, cash, config, fm, seq)
            n_trades += traded
        equity = cash + led.market_exposure_ticks(bar.close_ticks)
        curve.append(equity)

    return EpisodeResult(
        final_equity_ticks=curve[-1] if curve else cash,
        realized_ticks=led.cumulative_net_realized_ticks,
        n_trades=n_trades,
        equity_curve=tuple(curve),
        final_state=lc.state,
    )


def self_apply(lc: PositionLifecycle, action, bar: BarEvent, cash: int, config: SimConfig,
               fm: ConservativeFillModel, seq: int):
    """Apply one accepted action to the authoritative lifecycle; return (cash_after, traded)."""
    led = lc.ledger
    at = action.action
    if at in (ActionType.ADD, ActionType.RELOAD):
        qty = require_qty(action)
        price = fm.market_fill("buy", bar, config.spread_ticks)
        notional = qty.notional_ticks(price)
        fee = _bps(notional, config.entry_cost_bps)
        if cash < notional + fee:
            return cash, 0                      # infeasible: skip (capital constraint)
        lc.apply(Fill(f"sim{seq}", seq, "buy", qty, price, fee))
        return cash - notional - fee, 1
    if at is ActionType.TRIM:
        qty = require_qty(action)
        price = fm.market_fill("sell", bar, config.spread_ticks)
        notional = qty.notional_ticks(price)
        fee = _bps(notional, config.exit_cost_bps)
        lc.apply(Fill(f"sim{seq}", seq, "sell", qty, price, fee))
        return cash + notional - fee, 1
    if at in (ActionType.LIQUIDATE, ActionType.REPLACE):
        qty = led.remaining_quantity
        if qty.units == 0:
            return cash, 0
        price = fm.market_fill("sell", bar, config.spread_ticks)
        notional = qty.notional_ticks(price)
        fee = _bps(notional, config.exit_cost_bps)
        lc.apply(Fill(f"sim{seq}", seq, "sell", qty, price, fee))
        return cash + notional - fee, 1
    return cash, 0
