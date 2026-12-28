"""Equity-conditioned strategy policy (PEAO-M2, directive §5).

A per-account, independently-versioned policy that maps a *continuous* function of portfolio
equity (and, later, the rest of the conditioning vector) onto bounded trading parameters —
explicitly NOT hardcoded account-size tiers. The directive requires

    policy = f(portfolio_equity, buying_power, portfolio_state, market_regime,
               execution_constraints, execution_quality, strategy_performance, risk_budget)

M2 establishes the abstraction and a smooth, safe-default mapping over the equity axis; later
milestones widen the domain and **optimize the coefficients out-of-sample** (M4) — the defaults
here make no performance claim. Every resolved parameter is hard-clamped to the engine's
existing mandatory risk constraints: a tighter mandatory limit always wins over the mapping.

The one economically-grounded shape is inherited from the verified M1 result: small accounts
are forced to concentrate (fewer feasible whole-share names), so the per-position weight cap is
non-increasing and the concurrent-position count non-decreasing in equity, and fractional
execution is recommended exactly where whole-share drag is material.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from cengine.peao.constraint_impact import quantize_allocation

# Log-equity reference anchors for the continuous mapping ($100 .. $100,000).
_X_LO = 2.0  # log10(100)
_X_HI = 5.0  # log10(100_000)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


@dataclass(frozen=True)
class MandatoryConstraints:
    """The engine's existing hard limits (``cengine/portfolio_constraints.py`` defaults).

    A policy may never resolve a parameter outside these; they are not tunable by PEAO.
    """

    max_position_weight: float = 0.20
    max_gross_exposure: float = 1.0
    max_drawdown: float = 0.20
    min_notional: float = 0.10  # min_trade_notional_ticks 1000 / price_scale 10000


@dataclass(frozen=True)
class PolicyCoefficients:
    """Endpoints of the smooth equity mapping (optimized out-of-sample in M4; safe defaults)."""

    positions_small: float = 1.0
    positions_large: float = 10.0
    weight_small: float = 0.20
    weight_large: float = 0.05
    cash_reserve_small: float = 0.0
    cash_reserve_large: float = 0.0
    confidence_small: float = 0.5
    confidence_large: float = 0.5
    fractional_drag_threshold: float = 0.02


@dataclass(frozen=True)
class ResolvedPolicy:
    """Concrete, mandatory-constraint-clamped parameters at one equity level."""

    equity: float
    max_concurrent_positions: int
    max_position_weight: float
    cash_reserve_fraction: float
    target_capital_utilization: float
    signal_confidence_threshold: float


@dataclass(frozen=True)
class EquityConditionedPolicy:
    """A versioned, account-scoped, continuous equity->parameter policy."""

    account_id: str
    version: int
    created_ns: int
    coefficients: PolicyCoefficients
    constraints: MandatoryConstraints

    def _t(self, equity: float) -> float:
        if equity <= 0:
            return 0.0
        x = math.log10(equity)
        return min(1.0, max(0.0, (x - _X_LO) / (_X_HI - _X_LO)))

    def resolve(self, equity: float) -> ResolvedPolicy:
        c = self.coefficients
        m = self.constraints
        t = self._t(equity)

        positions = max(1, round(_lerp(c.positions_small, c.positions_large, t)))

        weight = _lerp(c.weight_small, c.weight_large, t)
        weight = min(weight, m.max_position_weight)

        cash_reserve = max(0.0, _lerp(c.cash_reserve_small, c.cash_reserve_large, t))
        utilization = min(1.0 - cash_reserve, m.max_gross_exposure)

        confidence = _lerp(c.confidence_small, c.confidence_large, t)

        return ResolvedPolicy(
            equity=equity,
            max_concurrent_positions=positions,
            max_position_weight=weight,
            cash_reserve_fraction=cash_reserve,
            target_capital_utilization=utilization,
            signal_confidence_threshold=confidence,
        )

    def recommends_fractional(self, equity: float, typical_price: float) -> bool:
        """True when whole-share execution at this equity would materially tax the allocation.

        Grounded in the verified M1 mechanism: resolve the per-position weight at ``equity`` and
        check the whole-share cash drag / exclusion on a name priced at ``typical_price``.
        """
        weight = self.resolve(equity).max_position_weight
        q = quantize_allocation(
            equity=equity,
            price=typical_price,
            target_weight=weight,
            min_notional=self.constraints.min_notional,
            fractionable=False,
        )
        return q.excluded or q.cash_drag > self.coefficients.fractional_drag_threshold
