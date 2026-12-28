"""PF3 — equity-aware tester sizing (recommendation-only).

A *tester* is a deliberately partial initial entry (the directive: never allocate the full intended
size on first entry). :class:`TesterSizer` recommends a tester :class:`Quantity` as a configurable
fraction of the equity-aware full target position, scaled up by signal confidence and down by
forecast uncertainty and volatility, reduced by existing concentration / correlated exposure, capped
by available cash, and quantized to whole or fractional shares.

Reuse: the equity→weight mapping and the whole-share-vs-fractional recommendation come from the
existing PEAO :class:`~cengine.peao.policy.EquityConditionedPolicy` (no new sizing policy invented).
Share quantization is done here in exact ``Decimal``/``Quantity`` so the PF layer stays exact. This
module produces RECOMMENDATIONS only — it submits no orders and never touches the RiskEngine.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from cengine.peao.policy import (
    EquityConditionedPolicy,
    MandatoryConstraints,
    PolicyCoefficients,
)
from cengine.quantity import Quantity

from .events import MONEY_SCALE

_NANO = Decimal(1).scaleb(-9)  # 1e-9, the Quantity precision grid


def _default_policy() -> EquityConditionedPolicy:
    """A safe-default equity-conditioned policy (PEAO M2 defaults; no performance claim). Callers
    with an account-specific, out-of-sample-optimized policy should inject it instead."""
    return EquityConditionedPolicy(
        account_id="pf3_default",
        version=0,
        created_ns=0,
        coefficients=PolicyCoefficients(),
        constraints=MandatoryConstraints(),
    )


@dataclass(frozen=True)
class TesterSizingConfig:
    """Tunable, equity-agnostic tester-sizing shape. No performance claim; optimized out-of-sample
    later. ``min_viable_notional_ticks`` is a configurable economic floor (0 = rely on whole-share
    exclusion only)."""

    base_fraction: float = 0.33
    max_fraction: float = 0.5
    min_viable_notional_ticks: int = 0


@dataclass(frozen=True)
class TesterPlan:
    """A tester-sizing recommendation. All monetary fields are integer money-ticks."""

    symbol: str
    equity_ticks: int
    available_cash_ticks: int
    price_ticks: int
    full_target_weight: float
    tester_fraction: float
    intended_notional_ticks: int
    quantity: Quantity
    deployed_notional_ticks: int
    cash_drag_fraction: float
    fractional: bool
    viable: bool
    reason: str | None


class TesterSizer:
    """Recommends partial tester entries, equity-aware, reusing the PEAO policy."""

    def __init__(self, policy: EquityConditionedPolicy | None = None,
                 config: TesterSizingConfig | None = None) -> None:
        self.policy = policy or _default_policy()
        self.config = config or TesterSizingConfig()

    def plan(
        self,
        symbol: str,
        *,
        equity_ticks: int,
        available_cash_ticks: int,
        price_ticks: int,
        confidence: float = 1.0,
        forecast_uncertainty: float = 0.0,
        volatility: float = 0.0,
        concentration_used_weight: float = 0.0,
        correlated_exposure_weight: float = 0.0,
        fractionable: bool | None = None,
    ) -> TesterPlan:
        equity_dollars = equity_ticks / MONEY_SCALE
        price_dollars = price_ticks / MONEY_SCALE
        resolved = self.policy.resolve(equity_dollars)

        # Full equity-aware target weight, reduced by what concentration / correlation already use.
        cap = resolved.max_position_weight
        full_target_weight = max(0.0, cap - concentration_used_weight - correlated_exposure_weight)

        # Tester fraction: up with confidence, down with uncertainty and volatility, clamped.
        raw = self.config.base_fraction * confidence / (1.0 + forecast_uncertainty + volatility)
        tester_fraction = max(0.0, min(self.config.max_fraction, raw))

        intended_weight = full_target_weight * tester_fraction
        intended_notional_ticks = int(round(equity_ticks * intended_weight))
        budget_ticks = min(intended_notional_ticks, max(0, available_cash_ticks))

        if fractionable is None:
            fractionable = self.policy.recommends_fractional(equity_dollars, price_dollars)

        quantity, deployed_ticks = self._quantize(budget_ticks, price_ticks, fractionable)
        cash_drag = (
            (intended_notional_ticks - deployed_ticks) / intended_notional_ticks
            if intended_notional_ticks > 0 else 0.0)
        viable, reason = self._viability(quantity, deployed_ticks)
        return TesterPlan(
            symbol=symbol,
            equity_ticks=equity_ticks,
            available_cash_ticks=available_cash_ticks,
            price_ticks=price_ticks,
            full_target_weight=full_target_weight,
            tester_fraction=tester_fraction,
            intended_notional_ticks=intended_notional_ticks,
            quantity=quantity,
            deployed_notional_ticks=deployed_ticks,
            cash_drag_fraction=cash_drag,
            fractional=bool(fractionable),
            viable=viable,
            reason=reason,
        )

    def _quantize(self, budget_ticks: int, price_ticks: int, fractionable: bool):
        if price_ticks <= 0 or budget_ticks <= 0:
            return Quantity.zero(), 0
        shares = Decimal(budget_ticks) / Decimal(price_ticks)
        if fractionable:
            qty = Quantity.parse(shares.quantize(_NANO, rounding=ROUND_DOWN))
        else:
            qty = Quantity.from_shares(int(shares.to_integral_value(rounding=ROUND_DOWN)))
        deployed = qty.notional_ticks(price_ticks) if qty.units > 0 else 0
        return qty, deployed

    def _viability(self, quantity: Quantity, deployed_ticks: int):
        if quantity.units <= 0:
            return False, "rounds_to_zero_shares"
        if deployed_ticks < self.config.min_viable_notional_ticks:
            return False, "below_min_viable_notional"
        return True, None
