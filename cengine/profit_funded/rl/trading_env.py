"""§9 — single-symbol trading RL environment over the persistent simulation kernel.

A Gymnasium-style ``reset``/``step`` interface (no hard gymnasium dependency — duck-typed) that
drives the CANONICAL :class:`SimulationKernel` one bar per step via its shared ``_process_bar``,
so the environment's accounting and execution can NEVER diverge from the certified backtester. The
agent's discrete action maps to a kernel order each bar; the environment never bypasses the native
risk authority (optional ``risk_gate``) and is strictly long-only. Positions carry across steps and
sessions (adaptive holding). Reward is per-step log equity growth.

Engineering scaffolding (§25/§33): smoke-testable with synthetic/genuine bars BEFORE economic
training admission; it does not by itself constitute economically meaningful training.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from cengine.quantity import Quantity

from ..simulation.kernel import SimulationKernel, SubmitRequest

MONEY_SCALE = 10_000
QTY_SCALE = 1_000_000_000

# Discrete long-only action set (the directive's canonical actions; SHORT is never representable).
ACTIONS = ("HOLD", "BUY", "ADD", "TRIM", "LIQUIDATE", "MAINTAIN_CASH")


@dataclass(frozen=True)
class TradingEnvConfig:
    tester_fraction: float = 0.1       # fraction of equity for a BUY tester
    add_fraction: float = 0.1          # fraction of equity added on ADD
    trim_fraction: float = 0.34        # fraction of the held position trimmed on TRIM
    max_hold_steps: int | None = None  # optional truncation (None = run the whole series)


class TradingEnv:
    """One-symbol long-only trading environment over the persistent kernel."""

    def __init__(self, symbol: str, bars, *, starting_equity_dollars: float,
                 risk_gate=None, allow_fractional: bool = True,
                 config: TradingEnvConfig | None = None) -> None:
        self.symbol = symbol
        self.bars = bars
        self.starting_equity_dollars = starting_equity_dollars
        self.risk_gate = risk_gate
        self.allow_fractional = allow_fractional
        self.cfg = config or TradingEnvConfig()
        self._kernel: SimulationKernel | None = None
        self._view = None
        self._t = 0
        self._prev_equity = 0.0
        self._pending = None            # the SubmitRequest the current step will submit
        self._order_seq = 0

    # ------------------------------------------------------------------ gym API
    def reset(self, *, seed: int | None = None):
        self._kernel = SimulationKernel(starting_equity_dollars=self.starting_equity_dollars,
                                        risk_gate=self.risk_gate)
        self._t = 0
        self._prev_equity = self.starting_equity_dollars
        self._order_seq = 0
        # advance bar 0 with no action so observations reflect a live market state
        obs = self._advance(action_idx=ACTIONS.index("HOLD"))
        return obs, {"t": self._t}

    def step(self, action_idx: int):
        if self._kernel is None:
            raise RuntimeError("call reset() before step()")
        obs = self._advance(action_idx=action_idx)
        equity = self._equity()
        reward = math.log(equity / self._prev_equity) if (equity > 0 and self._prev_equity > 0) \
            else -1.0
        self._prev_equity = equity
        terminated = equity <= 0                     # insolvency
        truncated = (self._t >= len(self.bars)) or (
            self.cfg.max_hold_steps is not None and self._t >= self.cfg.max_hold_steps)
        info = {"t": self._t, "equity": equity, "action": ACTIONS[action_idx],
                "position": self._position_shares(), "valid_actions": self.action_mask()}
        return obs, reward, bool(terminated), bool(truncated), info

    # ------------------------------------------------------------------ kernel bridge
    def _advance(self, *, action_idx: int):
        """Translate the action to a kernel order; process one bar via the shared body."""
        from ..simulation.kernel import _RuntimeView
        k = self._kernel
        view = _RuntimeView(k)
        t = self._t
        req = self._action_to_request(ACTIONS[action_idx], view, t)

        def decide(_v, _t, _ctx):
            return [req] if req is not None else []

        if t < len(self.bars):
            k._process_bar(t, {self.symbol: self.bars}, decide, {}, None, view)
        self._t += 1
        return self._observation()

    def _action_to_request(self, action: str, view, t):
        if t >= len(self.bars):
            return None
        held = view.position(self.symbol)
        price = self.bars[t].close_ticks
        equity = max(1, view.equity_ticks) if view.equity_ticks else \
            int(self.starting_equity_dollars * MONEY_SCALE)
        self._order_seq += 1
        oid = f"env-{self.symbol}-{t}-{self._order_seq}"
        if action in ("HOLD", "MAINTAIN_CASH"):
            return None
        if action in ("BUY", "ADD"):
            if action == "BUY" and held.units > 0:
                return None                           # BUY only initiates from flat
            frac = self.cfg.tester_fraction if action == "BUY" else self.cfg.add_fraction
            notional = int(frac * equity)
            if notional <= 0 or price <= 0:
                return None
            units = notional * QTY_SCALE // price
            if not self.allow_fractional:
                units = (units // QTY_SCALE) * QTY_SCALE
            if units <= 0:
                return None
            return SubmitRequest(self.symbol, "buy", Quantity.from_units(units),
                                 order_type="market", client_order_id=oid)
        if action in ("TRIM", "LIQUIDATE"):
            if held.units <= 0:
                return None
            qty = held if action == "LIQUIDATE" else Quantity.from_units(
                int(held.units * self.cfg.trim_fraction))
            if qty.units <= 0:
                return None
            return SubmitRequest(self.symbol, "sell", qty, order_type="market",
                                 client_order_id=oid)
        return None

    # ------------------------------------------------------------------ observation / masks
    def _observation(self):
        """Compact causal observation vector (no future info); normalized/ratio values."""
        k = self._kernel
        lc = k._ledgers.get(self.symbol)
        idx = min(self._t, len(self.bars) - 1)
        bar = self.bars[idx]
        close = bar.close_ticks
        held_nanos = lc.ledger.remaining_quantity.units if lc else 0
        equity = self._equity()
        pos_value = (lc.ledger.market_exposure_ticks(close) / MONEY_SCALE) if lc else 0.0
        unrl = (lc.ledger.unrealized_ticks(close) / MONEY_SCALE) if lc else 0.0
        rng = max(1, bar.high_ticks - bar.low_ticks)
        return {
            "bar_return": (close - bar.open_ticks) / max(1, bar.open_ticks),
            "lower_wick_frac": (min(bar.open_ticks, close) - bar.low_ticks) / rng,
            "upper_wick_frac": (bar.high_ticks - max(bar.open_ticks, close)) / rng,
            "holding": 1.0 if held_nanos > 0 else 0.0,
            "deployed_fraction": (pos_value / equity) if equity > 0 else 0.0,
            "unrealized_return": (unrl / equity) if equity > 0 else 0.0,
            "cash_fraction": (self._cash() / equity) if equity > 0 else 1.0,
            "progress": self._t / max(1, len(self.bars)),
        }

    def action_mask(self):
        """Valid-action mask: BUY/ADD need affordable cash; TRIM/LIQUIDATE need a position."""
        holding = self._position_shares() > 0
        cash = self._cash()
        mask = {}
        for a in ACTIONS:
            if a in ("HOLD", "MAINTAIN_CASH"):
                mask[a] = True
            elif a == "BUY":
                mask[a] = (not holding) and cash > 0
            elif a == "ADD":
                mask[a] = holding and cash > 0
            else:  # TRIM / LIQUIDATE
                mask[a] = holding
        return mask

    # ------------------------------------------------------------------ helpers
    def _equity(self) -> float:
        k = self._kernel
        idx = min(self._t, len(self.bars) - 1)
        return k._equity_ticks({self.symbol: self.bars}, idx) / MONEY_SCALE

    def _cash(self) -> float:
        k = self._kernel
        return (k._settled + sum(a for a, _ in k._unsettled)) / MONEY_SCALE

    def _position_shares(self) -> int:
        lc = self._kernel._ledgers.get(self.symbol)
        return lc.ledger.remaining_quantity.whole_shares_toward_zero() if lc else 0
