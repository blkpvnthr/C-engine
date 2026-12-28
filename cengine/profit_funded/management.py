"""PF4-PF7 — the cohesive profit-funded position-management cycle.

Four recommendation-only policies that share the Counterfactual Transaction Evaluator (CTE) as their
decision interface. Each GATES on its own evidence, then requires the CTE to confirm the action
beats HOLD on expected NET outcome — never on the theoretical-average level. None submits orders or
touches the native C++ RiskEngine; mandatory risk exits remain the RiskEngine's authority.

- PF4 ScalingPolicy          : add only on fresh evidence AND positive expected net edge.
- PF5 HarvestingPolicy       : partial profit-taking on extension/exhaustion/pullback, keeping core.
- PF6 ReloadingPolicy        : reload a temporary retracement; blocked by structural deterioration.
- PF7 ProfitProtectionPolicy : ATR-trailing + giveback protection; negative B never suppresses it.
"""
from __future__ import annotations

from dataclasses import dataclass

from cengine.optimization.exits.adaptive import volatility_adjusted_stop
from cengine.quantity import Quantity

from .counterfactual import (
    ActionType,
    CounterfactualEvaluator,
    CounterfactualResult,
    DecisionContext,
    ProposedAction,
)
from .ledger import PositionLedger


@dataclass(frozen=True)
class ManagementRecommendation:
    action: ActionType
    quantity: Quantity | None
    counterfactual: CounterfactualResult | None
    accept: bool
    reasons: tuple[str, ...]


def _abstain(reasons: tuple[str, ...]) -> ManagementRecommendation:
    return ManagementRecommendation(ActionType.HOLD, None, None, False, reasons)


# --------------------------------------------------------------------- PF4
@dataclass(frozen=True)
class ScalingConfig:
    min_momentum_persistence: float = 0.5
    max_forecast_uncertainty: float = 2.0
    require_posterior_improved: bool = True


class ScalingPolicy:
    """PF4 — confirmation-based scaling. Requires fresh evidence AND positive expected net edge."""

    def __init__(self, cte: CounterfactualEvaluator, config: ScalingConfig | None = None) -> None:
        self.cte = cte
        self.config = config or ScalingConfig()

    def evaluate(self, ledger: PositionLedger, context: DecisionContext, *,
                 add_quantity: Quantity, momentum_persistence: float, posterior_improved: bool,
                 forecast_uncertainty: float) -> ManagementRecommendation:
        c = self.config
        gates: list[str] = []
        if momentum_persistence < c.min_momentum_persistence:
            gates.append("momentum_persistence_below_threshold")
        if c.require_posterior_improved and not posterior_improved:
            gates.append("posterior_not_improved")
        if forecast_uncertainty > c.max_forecast_uncertainty:
            gates.append("forecast_uncertainty_too_high")
        if gates:
            return _abstain(tuple(gates))

        cf = self.cte.evaluate(ledger, context, ProposedAction(ActionType.ADD, add_quantity))
        if cf.improves:
            return ManagementRecommendation(ActionType.ADD, add_quantity, cf, True,
                                            ("evidence_ok", "cte_improves"))
        return ManagementRecommendation(ActionType.HOLD, None, cf, False,
                                        ("evidence_ok", "no_expected_net_edge"))


# --------------------------------------------------------------------- PF5
@dataclass(frozen=True)
class HarvestingConfig:
    core_fraction: float = 0.5          # retain at least this fraction of the current position
    min_price_extension: float = 1.5
    min_momentum_exhaustion: float = 0.5
    min_pullback_probability: float = 0.5


class HarvestingPolicy:
    """PF5 — adaptive partial profit harvesting that preserves justified core exposure."""

    def __init__(self, cte: CounterfactualEvaluator,
                 config: HarvestingConfig | None = None) -> None:
        self.cte = cte
        self.config = config or HarvestingConfig()

    def evaluate(self, ledger: PositionLedger, context: DecisionContext, *,
                 price_extension: float, momentum_exhaustion: float, pullback_probability: float,
                 harvest_fraction: float) -> ManagementRecommendation:
        c = self.config
        triggered = (price_extension >= c.min_price_extension
                     or momentum_exhaustion >= c.min_momentum_exhaustion
                     or pullback_probability >= c.min_pullback_probability)
        if not triggered:
            return _abstain(("no_harvest_trigger",))

        qty_units = ledger.remaining_quantity.units
        max_harvestable = int(qty_units * (1.0 - c.core_fraction))
        harvest_units = min(int(qty_units * harvest_fraction), max_harvestable)
        if harvest_units <= 0:
            return _abstain(("core_floor_reached",))

        qty = Quantity.from_units(harvest_units)
        cf = self.cte.evaluate(ledger, context, ProposedAction(ActionType.TRIM, qty))
        if cf.improves:
            return ManagementRecommendation(ActionType.TRIM, qty, cf, True,
                                            ("harvest_triggered", "cte_improves"))
        return ManagementRecommendation(ActionType.HOLD, None, cf, False,
                                        ("harvest_triggered", "hold_beats_harvest"))


# --------------------------------------------------------------------- PF6
@dataclass(frozen=True)
class ReloadingConfig:
    pass


class ReloadingPolicy:
    """PF6 — statistical pullback reloading. Blocked by structural deterioration; else CTE-gated."""

    def __init__(self, cte: CounterfactualEvaluator, config: ReloadingConfig | None = None) -> None:
        self.cte = cte
        self.config = config or ReloadingConfig()

    def evaluate(self, ledger: PositionLedger, context: DecisionContext, *,
                 reload_quantity: Quantity, retracement_depth: float,
                 structural_deterioration: bool) -> ManagementRecommendation:
        if structural_deterioration:
            return _abstain(("structural_deterioration_not_a_reload",))

        cf = self.cte.evaluate(ledger, context, ProposedAction(ActionType.RELOAD, reload_quantity))
        if cf.improves:
            return ManagementRecommendation(ActionType.RELOAD, reload_quantity, cf, True,
                                            ("temporary_retracement", "cte_improves"))
        return ManagementRecommendation(ActionType.HOLD, None, cf, False,
                                        ("temporary_retracement", "reload_not_justified"))


# --------------------------------------------------------------------- PF7
@dataclass(frozen=True)
class ProtectionConfig:
    atr_multiplier: float = 1.5
    max_giveback_fraction: float = 0.4
    protect_fraction: float = 1.0       # 1.0 -> LIQUIDATE; <1.0 -> TRIM that fraction


class ProfitProtectionPolicy:
    """PF7 — ATR-trailing + profit-giveback protection, integrated with the existing adaptive-exit
    infrastructure. A negative theoretical average NEVER makes the position look risk-free: triggers
    use market price, ATR and profit giveback, not break-even."""

    def __init__(self, cte: CounterfactualEvaluator,
                 config: ProtectionConfig | None = None) -> None:
        self.cte = cte
        self.config = config or ProtectionConfig()

    def evaluate(self, ledger: PositionLedger, context: DecisionContext, *,
                 peak_price_ticks: int, atr_ticks: int,
                 asset_class: str = "large_cap") -> ManagementRecommendation:
        c = self.config
        mark = context.mark_price_ticks
        reasons: list[str] = []

        # ATR trailing stop (reuse the existing adaptive-exit stop-distance model; units cancel).
        stop_distance = volatility_adjusted_stop(
            float(atr_ticks), float(peak_price_ticks),
            asset_class=asset_class, atr_multiplier=c.atr_multiplier)
        trailing_stop_price = peak_price_ticks * (1.0 - stop_distance)
        if mark <= trailing_stop_price:
            reasons.append("atr_trailing_stop_hit")

        # Profit-giveback limit.
        mfe = ledger.campaign_mfe_ticks
        if mfe > 0 and ledger.profit_giveback_ticks > c.max_giveback_fraction * mfe:
            reasons.append("profit_giveback_limit")

        if not reasons:
            return _abstain(("trend_intact",))

        if c.protect_fraction >= 1.0:
            action = ProposedAction(ActionType.LIQUIDATE)
            qty = ledger.remaining_quantity
        else:
            qty = Quantity.from_units(int(ledger.remaining_quantity.units * c.protect_fraction))
            action = ProposedAction(ActionType.TRIM, qty)

        cf = self.cte.evaluate(ledger, context, action)
        if cf.improves:
            return ManagementRecommendation(action.action, qty, cf, True, tuple(reasons))
        return ManagementRecommendation(ActionType.HOLD, None, cf, False,
                                        (*reasons, "hold_beats_protection"))

    def mandatory_protective_exit(self, ledger: PositionLedger, context: DecisionContext,
                                  *, reason: str) -> ManagementRecommendation:
        """A MANDATORY risk-driven liquidation. The CTE is run for reporting only — its
        expected-return estimate can NEVER veto a mandatory reduction (§2 invariant 1). It mirrors,
        at the recommendation layer, the native C++ RiskEngine's final authority."""
        cf = self.cte.evaluate(ledger, context, ProposedAction(ActionType.LIQUIDATE))
        return ManagementRecommendation(ActionType.LIQUIDATE, ledger.remaining_quantity, cf, True,
                                        ("mandatory_risk_exit", reason))
