"""PF4-PF7 backbone — Counterfactual Transaction Evaluator (CTE).

Before any ADD / TRIM / RELOAD / LIQUIDATE / REPLACE is recommended, the CTE simulates the action on
a *clone* of the live :class:`PositionLedger` (never mutating real state) and compares the projected
scenario against HOLD across the full economic picture the directive enumerates.

The decision functional is forward-looking and **keys on expected NET outcome, never on the
theoretical-average level** — a lower theoretical average is explicitly not, by itself, an
improvement (the PF4 discipline / the program's central falsification guard). It is a shared,
recommendation-only interface: it submits no orders and never touches the native RiskEngine. PF8
(Bayesian) and PF11 (RL) refine the *inputs* (expected return, tail, uncertainty); the functional
here is a transparent baseline, not a claim of optimality.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass
from decimal import ROUND_HALF_UP
from fractions import Fraction

from cengine.quantity import QUANTITY_SCALE, Quantity

from .events import Fill
from .ledger import PositionLedger, _fraction_to_int


class ActionType(enum.Enum):
    HOLD = "hold"
    ADD = "add"
    TRIM = "trim"
    RELOAD = "reload"
    LIQUIDATE = "liquidate"
    REPLACE = "replace"


@dataclass(frozen=True)
class ProposedAction:
    """A proposed lifecycle action. ``quantity`` is required for ADD/TRIM/RELOAD; LIQUIDATE and
    REPLACE use the full remaining position; HOLD needs none."""

    action: ActionType
    quantity: Quantity | None = None


@dataclass(frozen=True)
class DecisionContext:
    """Market, cost, risk and portfolio inputs for one evaluation. All money is integer money-ticks.

    ``expected_return_per_share_ticks`` is the (signed) expected forward move per held share over
    the decision horizon (from an alpha/Bayesian layer); ``challenger_expected_return_ticks`` is the
    expected forward P&L from redeploying freed capital (REPLACE)."""

    mark_price_ticks: int
    available_cash_ticks: int = 0
    equity_ticks: int = 0
    entry_cost_bps: int = 0
    exit_cost_bps: int = 0
    tail_loss_fraction: float = 0.0
    expected_return_per_share_ticks: int = 0
    opportunity_cost_rate: float = 0.0
    risk_aversion: float = 1.0
    improvement_threshold_ticks: int = 0
    challenger_expected_return_ticks: int = 0
    max_position_weight: float | None = None


@dataclass(frozen=True)
class ScenarioMetrics:
    theoretical_average_ticks: int | None
    executable_break_even_ticks: int | None
    net_unrecovered_capital_ticks: int
    realized_ticks: int
    unrealized_ticks: int
    total_pnl_ticks: int
    remaining_quantity: Quantity
    market_exposure_ticks: int
    tail_loss_ticks: int
    expected_net_pnl_ticks: int
    transaction_cost_ticks: int
    cash_after_ticks: int
    opportunity_cost_ticks: int
    profit_giveback_ticks: int
    within_peao_constraints: bool
    decision_score_ticks: int


@dataclass(frozen=True)
class CounterfactualResult:
    action: ActionType
    hold: ScenarioMetrics
    projected: ScenarioMetrics
    improves: bool
    rationale: str


class CounterfactualEvaluator:
    """Evaluates a proposed action against HOLD on a clone of the ledger (no mutation)."""

    def evaluate(self, ledger: PositionLedger, context: DecisionContext,
                 action: ProposedAction) -> CounterfactualResult:
        hold = self._metrics(ledger, context, transaction_cost=0,
                             cash_after=context.available_cash_ticks, extra_expected_pnl=0)

        if action.action is ActionType.HOLD:
            return CounterfactualResult(action.action, hold, hold, False, "hold baseline")

        clone = ledger.clone()
        txn_cost, cash_after, extra = self._simulate(clone, context, action)
        projected = self._metrics(clone, context, transaction_cost=txn_cost,
                                  cash_after=cash_after, extra_expected_pnl=extra)

        delta = projected.decision_score_ticks - hold.decision_score_ticks
        improves = (delta - txn_cost - context.improvement_threshold_ticks) > 0
        rationale = (f"{action.action.value}: Δscore={delta} cost={txn_cost} "
                     f"improves={improves} (not driven by theoretical-average level)")
        return CounterfactualResult(action.action, hold, projected, improves, rationale)

    # ------------------------------------------------- simulate on the clone
    def _simulate(self, clone: PositionLedger, ctx: DecisionContext, action: ProposedAction):
        """Apply the synthetic fill to the clone. Returns (transaction_cost, cash_after, extra)."""
        mark = ctx.mark_price_ticks
        seq = (clone._last_sequence or 0) + 1
        at = action.action
        if at in (ActionType.ADD, ActionType.RELOAD):
            qty = self._require_qty(action)
            notional = qty.notional_ticks(mark, rounding=ROUND_HALF_UP)
            fee = _bps(notional, ctx.entry_cost_bps)
            clone.apply(Fill(f"__cf__{seq}", seq, "buy", qty, mark, fee))
            return fee, ctx.available_cash_ticks - notional - fee, 0
        if at is ActionType.TRIM:
            qty = self._require_qty(action)
            notional = qty.notional_ticks(mark, rounding=ROUND_HALF_UP)
            fee = _bps(notional, ctx.exit_cost_bps)
            clone.apply(Fill(f"__cf__{seq}", seq, "sell", qty, mark, fee))
            return fee, ctx.available_cash_ticks + notional - fee, 0
        if at in (ActionType.LIQUIDATE, ActionType.REPLACE):
            qty = clone.remaining_quantity
            if qty.units == 0:
                return 0, ctx.available_cash_ticks, 0
            notional = qty.notional_ticks(mark, rounding=ROUND_HALF_UP)
            fee = _bps(notional, ctx.exit_cost_bps)
            clone.apply(Fill(f"__cf__{seq}", seq, "sell", qty, mark, fee))
            extra = ctx.challenger_expected_return_ticks if at is ActionType.REPLACE else 0
            return fee, ctx.available_cash_ticks + notional - fee, extra
        raise ValueError(f"unsupported action {at}")

    @staticmethod
    def _require_qty(action: ProposedAction) -> Quantity:
        if action.quantity is None or action.quantity.units <= 0:
            raise ValueError(f"action {action.action.value} requires a positive quantity")
        return action.quantity

    # ------------------------------------------------------------- metrics
    def _metrics(self, led: PositionLedger, ctx: DecisionContext, *, transaction_cost: int,
                 cash_after: int, extra_expected_pnl: int) -> ScenarioMetrics:
        mark = ctx.mark_price_ticks
        qty = led.remaining_quantity
        exposure = led.market_exposure_ticks(mark)
        b = led.theoretical_average
        exec_be = None
        if b is not None:
            exit_rate = Fraction(ctx.exit_cost_bps, 10_000)
            if exit_rate != 1:
                exec_be = _fraction_to_int(b / (1 - exit_rate), ROUND_HALF_UP)

        tail = round(exposure * ctx.tail_loss_fraction)
        qty_shares = Fraction(qty.units, QUANTITY_SCALE)
        expected_fwd = int(ctx.expected_return_per_share_ticks * qty_shares) + extra_expected_pnl
        opportunity = round(exposure * ctx.opportunity_cost_rate)
        score = expected_fwd - round(ctx.risk_aversion * tail) - opportunity
        within = True
        if ctx.max_position_weight is not None and ctx.equity_ticks > 0:
            within = exposure <= ctx.max_position_weight * ctx.equity_ticks

        return ScenarioMetrics(
            theoretical_average_ticks=led.theoretical_average_ticks(),
            executable_break_even_ticks=exec_be,
            net_unrecovered_capital_ticks=led.net_unrecovered_capital_ticks,
            realized_ticks=led.cumulative_net_realized_ticks,
            unrealized_ticks=led.unrealized_ticks(mark),
            total_pnl_ticks=led.total_pnl_ticks(mark),
            remaining_quantity=qty,
            market_exposure_ticks=exposure,
            tail_loss_ticks=tail,
            expected_net_pnl_ticks=expected_fwd,
            transaction_cost_ticks=transaction_cost,
            cash_after_ticks=cash_after,
            opportunity_cost_ticks=opportunity,
            profit_giveback_ticks=led.profit_giveback_ticks,
            within_peao_constraints=within,
            decision_score_ticks=score,
        )


def _bps(notional_ticks: int, bps: int) -> int:
    """Transaction cost = notional × bps / 10_000, rounded to a money-tick."""
    return int(round(notional_ticks * bps / 10_000))
