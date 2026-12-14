"""§1/§2/§4 — the unified adaptive profit-funded lifecycle policy.

A single, recommendation-only decision function that ORCHESTRATES the existing profit-funded
components into the complete lifecycle the directive enumerates:

    discover → tester entry → confirm/scale → harvest → retain core → monitor pullback →
    reload → recover capital → reduce → protect profit → liquidate → replace → retain cash

It reuses — and never reconstructs — :class:`TesterSizer` (PF3), :class:`CounterfactualEvaluator`
(CTE), :class:`ScalingPolicy` (PF4), :class:`HarvestingPolicy` (PF5), :class:`ReloadingPolicy`
(PF6) and :class:`ProfitProtectionPolicy` (PF7). Every discretionary action is CTE-gated on expected
NET outcome (never on the theoretical-average level); a mandatory risk exit is evaluated FIRST and
can never be vetoed by the CTE (§4 invariant). The policy submits no orders and never touches the
native C++ RiskEngine — it returns a :class:`LifecycleDecision` that the simulation / paper / live
layers put through the authoritative risk gate and ledger. The same intelligence is intended for
eventual paper and live operation; this is not a backtesting-only substitute.

Holding/exit timing is driven by the supplied statistical signals (momentum persistence, forecast
persistence, extension/exhaustion, retracement, structural deterioration, opportunity cost) — never
by an arbitrary end-of-day rule, and actions are never forced merely to demonstrate they occur.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field

from cengine.quantity import Quantity

from .counterfactual import (
    ActionType,
    CounterfactualEvaluator,
    CounterfactualResult,
    DecisionContext,
    ProposedAction,
)
from .lifecycle_state import PositionLifecycle
from .management import (
    HarvestingPolicy,
    ManagementRecommendation,
    ProfitProtectionPolicy,
    ReloadingPolicy,
    ScalingPolicy,
)
from .sizing import TesterSizer


@dataclass(frozen=True)
class MarketInputs:
    """Per-(symbol, bar) statistical intelligence (§7). All money is integer money-ticks. Defaults
    are deliberately inert so a quiet bar triggers nothing."""

    mark_price_ticks: int
    peak_price_ticks: int = 0
    atr_ticks: int = 0
    confidence: float = 0.0                       # entry/opportunity score in [0, 1]
    # scaling evidence (PF4)
    momentum_persistence: float = 0.0
    posterior_improved: bool = False
    forecast_uncertainty: float = 0.0
    # harvesting evidence (PF5)
    price_extension: float = 0.0
    momentum_exhaustion: float = 0.0
    pullback_probability: float = 0.0
    # reloading evidence (PF6)
    retracement_depth: float = 0.0
    structural_deterioration: bool = False
    reload_ready: bool = False                    # a temporary retracement worth reloading
    # economics / risk
    expected_return_per_share_ticks: int = 0
    tail_loss_fraction: float = 0.0
    opportunity_cost_rate: float = 0.0
    # mandatory risk directive from the risk layer (never CTE-vetoable)
    mandatory_exit_reason: str | None = None
    asset_class: str = "large_cap"


@dataclass(frozen=True)
class ReplacementOpportunity:
    """A superior candidate to rotate into (§2 'replace'). ``expected_return_ticks`` is the expected
    forward P&L from redeploying the freed capital into this challenger."""

    symbol: str
    price_ticks: int
    quantity: Quantity
    expected_return_ticks: int
    is_superior: bool = False


@dataclass(frozen=True)
class AccountInputs:
    """Account-level cash/equity/cost inputs. PEAO (§5) conditions the policy config on equity; this
    carries the per-decision economic state."""

    available_cash_ticks: int
    equity_ticks: int
    entry_cost_bps: int = 0
    exit_cost_bps: int = 0
    spread_ticks: int = 0
    fixed_cost_ticks: int = 0
    risk_aversion: float = 1.0
    improvement_threshold_ticks: int = 0
    max_position_weight: float | None = None


@dataclass(frozen=True)
class LifecyclePolicyConfig:
    """Tunable lifecycle shape. Equity-agnostic defaults (no performance claim); PEAO conditions
    these on portfolio equity (§5) and PF8.1/PF11 refine the signal inputs."""

    min_entry_confidence: float = 0.5
    tester_confidence_scale: float = 1.0
    scale_add_fraction: float = 0.5               # add this fraction of current qty on confirmation
    harvest_fraction: float = 0.5                 # harvest this fraction (capped by PF5 core floor)
    reload_fraction: float = 0.5                  # reload this fraction of current qty


class ActionAvailability(enum.Enum):
    """§3 taxonomy for WHY a discretionary action was or was not taken on a holding bar."""

    AVAILABLE = "available"
    NO_OPPORTUNITY = "no_opportunity_detected"
    STATISTICALLY_UNSUPPORTED = "opportunity_statistically_unsupported"
    REJECTED_LIFECYCLE = "rejected_by_lifecycle_constraints"
    REJECTED_PEAO = "rejected_by_peao"
    REJECTED_CTE = "rejected_by_cte"
    REJECTED_NATIVE_RISK = "rejected_by_native_risk"
    UNAVAILABLE_EXECUTION = "unavailable_execution_constraints"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class StageDiagnostic:
    """One stage's availability classification with the underlying policy reason."""

    stage: str
    availability: ActionAvailability
    reason: str
    requested_units: int = 0


@dataclass(frozen=True)
class LifecycleDecision:
    """One recommendation. ``stage`` names the lifecycle step that fired. ``signals`` are optional
    lifecycle-state annotations (``reload_arm`` etc.) the caller may apply alongside the fill."""

    action: ActionType
    stage: str
    quantity: Quantity | None = None
    recommendation: ManagementRecommendation | None = None
    counterfactual: CounterfactualResult | None = None
    rationale: str = ""
    mandatory: bool = False
    replacement: ReplacementOpportunity | None = None
    signals: tuple[str, ...] = field(default_factory=tuple)


class UnifiedLifecyclePolicy:
    """Composes the existing profit-funded policies into the complete lifecycle decision."""

    def __init__(self, *, sizer: TesterSizer | None = None,
                 cte: CounterfactualEvaluator | None = None,
                 scaling: ScalingPolicy | None = None,
                 harvesting: HarvestingPolicy | None = None,
                 reloading: ReloadingPolicy | None = None,
                 protection: ProfitProtectionPolicy | None = None,
                 config: LifecyclePolicyConfig | None = None,
                 peao_policy=None, enabled_stages=None) -> None:
        # §17: which discretionary stages are active. None = all (full profit-funded, B7). A subset
        # yields the B4-B6 ladder from the SAME engine so entry logic is identical across baselines.
        # mandatory risk exit and tester entry are ALWAYS active regardless of the mask.
        self.enabled_stages = (frozenset(enabled_stages) if enabled_stages is not None else None)
        self.cte = cte or CounterfactualEvaluator()
        # §2: PEAO conditions the whole lifecycle via the EXISTING EquityConditionedPolicy — the
        # SAME policy threads into the tester sizer, so sizing/thresholds share one equity mapping.
        self.peao_policy = peao_policy
        self.sizer = sizer or TesterSizer(policy=peao_policy)
        self.scaling = scaling or ScalingPolicy(self.cte)
        self.harvesting = harvesting or HarvestingPolicy(self.cte)
        self.reloading = reloading or ReloadingPolicy(self.cte)
        self.protection = protection or ProfitProtectionPolicy(self.cte)
        self.config = config or LifecyclePolicyConfig()

    def _stage_on(self, stage: str) -> bool:
        return self.enabled_stages is None or stage in self.enabled_stages

    def _resolved(self, account: AccountInputs):
        """Resolve the PEAO policy at this account's equity, or None when PEAO is not wired."""
        if self.peao_policy is None:
            return None
        return self.peao_policy.resolve(account.equity_ticks / 10_000)

    def _entry_confidence_threshold(self, resolved) -> float:
        return (resolved.signal_confidence_threshold if resolved is not None
                else self.config.min_entry_confidence)

    def _peao_exposure_cap_ticks(self, resolved, account: AccountInputs) -> int | None:
        if resolved is None:
            return None
        return int(resolved.max_position_weight * account.equity_ticks)

    def _context(self, market: MarketInputs, account: AccountInputs,
                 resolved=None) -> DecisionContext:
        # §2: an equity-conditioned PEAO weight overrides the static account cap when wired.
        max_weight = (resolved.max_position_weight if resolved is not None
                      else account.max_position_weight)
        return DecisionContext(
            mark_price_ticks=market.mark_price_ticks,
            available_cash_ticks=account.available_cash_ticks,
            equity_ticks=account.equity_ticks,
            entry_cost_bps=account.entry_cost_bps,
            exit_cost_bps=account.exit_cost_bps,
            fixed_cost_ticks=account.fixed_cost_ticks,
            spread_ticks=account.spread_ticks,
            tail_loss_fraction=market.tail_loss_fraction,
            expected_return_per_share_ticks=market.expected_return_per_share_ticks,
            opportunity_cost_rate=market.opportunity_cost_rate,
            risk_aversion=account.risk_aversion,
            improvement_threshold_ticks=account.improvement_threshold_ticks,
            max_position_weight=max_weight,
        )

    def decide(self, *, lifecycle: PositionLifecycle, market: MarketInputs,
               account: AccountInputs, fractionable: bool | None = None,
               opportunity: ReplacementOpportunity | None = None) -> LifecycleDecision:
        led = lifecycle.ledger
        resolved = self._resolved(account)
        ctx = self._context(market, account, resolved)

        # ---- flat: discover + construct a viable tester, else retain cash --------------------
        if led.remaining_quantity.units == 0:
            return self._entry(lifecycle, market, account, fractionable, resolved)

        # ---- holding: MANDATORY risk exit first — never CTE-vetoable (§4) --------------------
        if market.mandatory_exit_reason:
            rec = self.protection.mandatory_protective_exit(
                led, ctx, reason=market.mandatory_exit_reason)
            return LifecycleDecision(
                ActionType.LIQUIDATE, "mandatory_exit", led.remaining_quantity, rec,
                rec.counterfactual, f"mandatory: {market.mandatory_exit_reason}", mandatory=True)

        # ---- discretionary, priority order; each delegates to the real CTE-gated policy ------
        if self._stage_on("protect"):
            prot = self.protection.evaluate(
                led, ctx, peak_price_ticks=market.peak_price_ticks or market.mark_price_ticks,
                atr_ticks=max(1, market.atr_ticks), asset_class=market.asset_class)
            if prot.accept:
                return self._from_rec("protect", prot)

        if self._stage_on("harvest"):
            harv = self.harvesting.evaluate(
                led, ctx, price_extension=market.price_extension,
                momentum_exhaustion=market.momentum_exhaustion,
                pullback_probability=market.pullback_probability,
                harvest_fraction=self.config.harvest_fraction)
            if harv.accept:
                return self._from_rec("harvest", harv)

        if self._stage_on("scale"):
            add_qty = self._fraction_qty(led.remaining_quantity, self.config.scale_add_fraction)
            cap_ticks = self._peao_exposure_cap_ticks(resolved, account)
            if add_qty.units > 0 and self._peao_allows_add(led, ctx, add_qty, cap_ticks):
                scale = self.scaling.evaluate(
                    led, ctx, add_quantity=add_qty,
                    momentum_persistence=market.momentum_persistence,
                    posterior_improved=market.posterior_improved,
                    forecast_uncertainty=market.forecast_uncertainty)
                if scale.accept:
                    return self._from_rec("scale", scale)

        if self._stage_on("reload") and market.reload_ready:
            reload_qty = self._fraction_qty(led.remaining_quantity, self.config.reload_fraction)
            if reload_qty.units > 0:
                rl = self.reloading.evaluate(
                    led, ctx, reload_quantity=reload_qty,
                    retracement_depth=market.retracement_depth,
                    structural_deterioration=market.structural_deterioration)
                if rl.accept:
                    return self._from_rec("reload", rl, signals=("reload_arm",))

        if self._stage_on("replace") and opportunity is not None and opportunity.is_superior:
            rep = self._replace(led, ctx, opportunity)
            if rep is not None:
                return rep

        return LifecycleDecision(ActionType.HOLD, "hold", None, None, None,
                                 "no triggered action — retain core exposure")

    # ------------------------------------------------------------------ helpers
    def _entry(self, lifecycle, market, account, fractionable, resolved=None) -> LifecycleDecision:
        threshold = self._entry_confidence_threshold(resolved)
        if market.confidence < threshold:
            return LifecycleDecision(ActionType.HOLD, "retain_cash", None, None, None,
                                     f"confidence {market.confidence:.2f} below entry "
                                     f"threshold {threshold:.2f}")
        plan = self.sizer.plan(
            lifecycle.symbol, equity_ticks=account.equity_ticks,
            available_cash_ticks=account.available_cash_ticks,
            price_ticks=market.mark_price_ticks,
            confidence=market.confidence * self.config.tester_confidence_scale,
            forecast_uncertainty=market.forecast_uncertainty,
            fractionable=fractionable)
        if not (plan.viable and plan.quantity.units > 0):
            return LifecycleDecision(ActionType.HOLD, "not_viable", None, None, None,
                                     plan.reason or "tester plan non-viable")
        return LifecycleDecision(ActionType.ADD, "tester", plan.quantity, None, None,
                                 f"tester entry {plan.quantity} @ {market.mark_price_ticks}")

    def _replace(self, led, ctx, opp: ReplacementOpportunity) -> LifecycleDecision | None:
        rctx = DecisionContext(
            mark_price_ticks=ctx.mark_price_ticks, available_cash_ticks=ctx.available_cash_ticks,
            equity_ticks=ctx.equity_ticks, entry_cost_bps=ctx.entry_cost_bps,
            exit_cost_bps=ctx.exit_cost_bps, fixed_cost_ticks=ctx.fixed_cost_ticks,
            spread_ticks=ctx.spread_ticks, tail_loss_fraction=ctx.tail_loss_fraction,
            expected_return_per_share_ticks=ctx.expected_return_per_share_ticks,
            opportunity_cost_rate=ctx.opportunity_cost_rate, risk_aversion=ctx.risk_aversion,
            improvement_threshold_ticks=ctx.improvement_threshold_ticks,
            challenger_expected_return_ticks=opp.expected_return_ticks,
            challenger_price_ticks=opp.price_ticks, challenger_quantity=opp.quantity,
            max_position_weight=ctx.max_position_weight)
        cf = self.cte.evaluate(led, rctx, ProposedAction(ActionType.REPLACE))
        if cf.improves:
            return LifecycleDecision(ActionType.REPLACE, "replace", led.remaining_quantity, None,
                                     cf, f"rotate into {opp.symbol}: {cf.rationale}",
                                     replacement=opp)
        return None

    # ------------------------------------------------------------------ §3 diagnostics
    def diagnose_actions(self, *, lifecycle: PositionLifecycle, market: MarketInputs,
                         account: AccountInputs) -> dict:
        """Classify, for a holding position, WHY the scale and reload actions are or are not
        available — using the existing policies' own gating/CTE outputs (no logic reconstructed).
        Native-risk rejection is observed at the execution gate (episode runner), not here."""
        led = lifecycle.ledger
        if led.remaining_quantity.units == 0:
            na = StageDiagnostic("", ActionAvailability.NOT_APPLICABLE, "flat position")
            return {"scale": StageDiagnostic("scale", ActionAvailability.NOT_APPLICABLE, "flat"),
                    "reload": StageDiagnostic("reload", ActionAvailability.NOT_APPLICABLE, "flat"),
                    "_": na}
        resolved = self._resolved(account)
        ctx = self._context(market, account, resolved)
        cap_ticks = self._peao_exposure_cap_ticks(resolved, account)
        return {"scale": self._diag_scale(led, ctx, market, cap_ticks),
                "reload": self._diag_reload(led, ctx, market)}

    def _diag_scale(self, led, ctx, market: MarketInputs,
                    cap_ticks: int | None = None) -> StageDiagnostic:
        add_qty = self._fraction_qty(led.remaining_quantity, self.config.scale_add_fraction)
        if add_qty.units <= 0:
            return StageDiagnostic("scale", ActionAvailability.REJECTED_LIFECYCLE,
                                   "no add capacity (position too small to scale)")
        if not self._peao_allows_add(led, ctx, add_qty, cap_ticks):
            return StageDiagnostic("scale", ActionAvailability.REJECTED_PEAO,
                                   "post-add exposure exceeds equity-conditioned weight cap",
                                   add_qty.units)
        if market.momentum_persistence <= 0.0:
            return StageDiagnostic("scale", ActionAvailability.NO_OPPORTUNITY,
                                   "no momentum signal", add_qty.units)
        rec = self.scaling.evaluate(
            led, ctx, add_quantity=add_qty, momentum_persistence=market.momentum_persistence,
            posterior_improved=market.posterior_improved,
            forecast_uncertainty=market.forecast_uncertainty)
        if rec.accept:
            return StageDiagnostic("scale", ActionAvailability.AVAILABLE,
                                   " / ".join(rec.reasons), add_qty.units)
        evidence_gates = {"momentum_persistence_below_threshold", "posterior_not_improved",
                          "forecast_uncertainty_too_high"}
        if evidence_gates & set(rec.reasons):
            return StageDiagnostic("scale", ActionAvailability.STATISTICALLY_UNSUPPORTED,
                                   " / ".join(rec.reasons), add_qty.units)
        if rec.counterfactual is not None and not rec.counterfactual.projected.feasible:
            return StageDiagnostic("scale", ActionAvailability.UNAVAILABLE_EXECUTION,
                                   "add not fundable from available cash", add_qty.units)
        return StageDiagnostic("scale", ActionAvailability.REJECTED_CTE,
                               " / ".join(rec.reasons), add_qty.units)

    def _diag_reload(self, led, ctx, market: MarketInputs) -> StageDiagnostic:
        if not market.reload_ready:
            return StageDiagnostic("reload", ActionAvailability.NO_OPPORTUNITY,
                                   "no reload-ready retracement detected")
        reload_qty = self._fraction_qty(led.remaining_quantity, self.config.reload_fraction)
        if reload_qty.units <= 0:
            return StageDiagnostic("reload", ActionAvailability.REJECTED_LIFECYCLE,
                                   "no reload capacity")
        rec = self.reloading.evaluate(
            led, ctx, reload_quantity=reload_qty, retracement_depth=market.retracement_depth,
            structural_deterioration=market.structural_deterioration)
        if rec.accept:
            return StageDiagnostic("reload", ActionAvailability.AVAILABLE,
                                   " / ".join(rec.reasons), reload_qty.units)
        if "structural_deterioration_not_a_reload" in rec.reasons:
            return StageDiagnostic("reload", ActionAvailability.REJECTED_LIFECYCLE,
                                   " / ".join(rec.reasons), reload_qty.units)
        if rec.counterfactual is not None and not rec.counterfactual.projected.feasible:
            return StageDiagnostic("reload", ActionAvailability.UNAVAILABLE_EXECUTION,
                                   "reload not fundable from available cash", reload_qty.units)
        return StageDiagnostic("reload", ActionAvailability.REJECTED_CTE,
                               " / ".join(rec.reasons), reload_qty.units)

    def _peao_allows_add(self, led, ctx, add_qty: Quantity, cap_ticks: int | None) -> bool:
        """§2: an ADD is blocked when the post-add market exposure would breach the equity-
        conditioned PEAO weight cap. No cap wired -> always allowed (the CTE still governs edge)."""
        if cap_ticks is None:
            return True
        post = led.market_exposure_ticks(ctx.mark_price_ticks) + add_qty.notional_ticks(
            ctx.mark_price_ticks)
        return post <= cap_ticks

    @staticmethod
    def _fraction_qty(remaining: Quantity, fraction: float) -> Quantity:
        units = int(remaining.units * fraction)
        return Quantity.from_units(units) if units > 0 else Quantity.zero()

    @staticmethod
    def _from_rec(stage: str, rec: ManagementRecommendation,
                  signals: tuple[str, ...] = ()) -> LifecycleDecision:
        return LifecycleDecision(rec.action, stage, rec.quantity, rec, rec.counterfactual,
                                 " / ".join(rec.reasons), signals=signals)
