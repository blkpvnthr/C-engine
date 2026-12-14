"""§17 — B0–B7 comparative position-management baselines.

All baselines expose the same ``decide(lifecycle, market, account, ...) -> LifecycleDecision``
contract as :class:`UnifiedLifecyclePolicy`, so the ONE episode runner drives every baseline over
identical bars and identical tester entries — isolating the *management* effect from selection.

- B4-B7 are stage-masked configurations of the SAME UnifiedLifecyclePolicy (identical entry).
- B0-B3 are conventional managers that share the tester entry but apply conventional exits.

B8 (Bayesian) and B9 (RL) are intentionally not constructed here — they are pending PF8.1 forecast
admission and RL training/admission respectively, and ``make_baseline`` raises for them so a
comparative run can never silently substitute an unadmitted model.
"""
from __future__ import annotations

from .counterfactual import ActionType
from .lifecycle_policy import (
    AccountInputs,
    LifecycleDecision,
    MarketInputs,
    UnifiedLifecyclePolicy,
)
from .lifecycle_state import PositionLifecycle
from .sizing import TesterSizer

# B4-B7 stage masks over the full engine (mandatory-exit + tester entry are always on).
_STAGE_MASKS = {
    "B4": frozenset({"scale"}),                                  # confirmation scaling
    "B5": frozenset({"harvest", "protect"}),                     # partial harvesting
    "B6": frozenset({"harvest", "reload", "protect"}),           # harvest + selective reload
    "B7": None,                                                  # full profit-funded (all stages)
}


class _EntryMixin:
    """Shared tester entry so B0-B3 enter identically to the profit-funded engine."""

    def __init__(self, *, min_entry_confidence: float = 0.5,
                 sizer: TesterSizer | None = None) -> None:
        self.min_entry_confidence = min_entry_confidence
        self.sizer = sizer or TesterSizer()

    def _enter(self, lifecycle, market, account, fractionable):
        if market.confidence < self.min_entry_confidence:
            return LifecycleDecision(ActionType.HOLD, "retain_cash", None, None, None,
                                     "confidence below entry threshold")
        plan = self.sizer.plan(lifecycle.symbol, equity_ticks=account.equity_ticks,
                               available_cash_ticks=account.available_cash_ticks,
                               price_ticks=market.mark_price_ticks, confidence=market.confidence,
                               fractionable=fractionable)
        if not (plan.viable and plan.quantity.units > 0):
            return LifecycleDecision(ActionType.HOLD, "not_viable", None, None, None,
                                     plan.reason or "tester plan non-viable")
        return LifecycleDecision(ActionType.ADD, "tester", plan.quantity, None, None,
                                 f"tester entry {plan.quantity}")


class BuyAndHold(_EntryMixin):
    """B0 — enter once, hold to the end (no discretionary exits; mandatory risk still applies)."""

    def decide(self, *, lifecycle: PositionLifecycle, market: MarketInputs,
               account: AccountInputs, fractionable=None, opportunity=None) -> LifecycleDecision:
        if lifecycle.ledger.remaining_quantity.units == 0:
            return self._enter(lifecycle, market, account, fractionable)
        if market.mandatory_exit_reason:
            return LifecycleDecision(ActionType.LIQUIDATE, "mandatory_exit",
                                     lifecycle.ledger.remaining_quantity, None, None,
                                     market.mandatory_exit_reason, mandatory=True)
        return LifecycleDecision(ActionType.HOLD, "hold", None, None, None, "buy & hold")


class FixedSizeHold(BuyAndHold):
    """B1 — fixed-size entry then hold (same as B0 here; the fixed size is the tester plan, no
    scaling/harvesting). Separated as a named baseline for the comparative matrix."""


class FixedStopTake(_EntryMixin):
    """B2 — fixed percentage stop-loss / take-profit on the ordinary average cost."""

    def __init__(self, *, stop_loss_pct: float = 0.1, take_profit_pct: float = 0.2, **kw) -> None:
        super().__init__(**kw)
        self.stop_loss_pct = stop_loss_pct
        self.take_profit_pct = take_profit_pct

    def decide(self, *, lifecycle, market, account, fractionable=None,
               opportunity=None) -> LifecycleDecision:
        led = lifecycle.ledger
        if led.remaining_quantity.units == 0:
            return self._enter(lifecycle, market, account, fractionable)
        if market.mandatory_exit_reason:
            return LifecycleDecision(ActionType.LIQUIDATE, "mandatory_exit",
                                     led.remaining_quantity, None, None,
                                     market.mandatory_exit_reason, mandatory=True)
        avg = led.ordinary_average_cost_ticks
        if avg is not None and avg > 0:
            mark = market.mark_price_ticks
            if mark <= avg * (1 - self.stop_loss_pct):
                return LifecycleDecision(ActionType.LIQUIDATE, "stop_loss",
                                         led.remaining_quantity, None, None, "fixed stop-loss hit")
            if mark >= avg * (1 + self.take_profit_pct):
                return LifecycleDecision(ActionType.LIQUIDATE, "take_profit",
                                         led.remaining_quantity, None, None,
                                         "fixed take-profit hit")
        return LifecycleDecision(ActionType.HOLD, "hold", None, None, None, "within SL/TP band")


class ATRStop(_EntryMixin):
    """B3 — ATR trailing-stop management (reuses the existing adaptive-exit stop model)."""

    def __init__(self, *, atr_multiplier: float = 1.5, **kw) -> None:
        super().__init__(**kw)
        self.atr_multiplier = atr_multiplier

    def decide(self, *, lifecycle, market, account, fractionable=None,
               opportunity=None) -> LifecycleDecision:
        from cengine.optimization.exits.adaptive import volatility_adjusted_stop
        led = lifecycle.ledger
        if led.remaining_quantity.units == 0:
            return self._enter(lifecycle, market, account, fractionable)
        if market.mandatory_exit_reason:
            return LifecycleDecision(ActionType.LIQUIDATE, "mandatory_exit",
                                     led.remaining_quantity, None, None,
                                     market.mandatory_exit_reason, mandatory=True)
        peak = market.peak_price_ticks or market.mark_price_ticks
        dist = volatility_adjusted_stop(float(max(1, market.atr_ticks)), float(peak),
                                        asset_class=market.asset_class,
                                        atr_multiplier=self.atr_multiplier)
        if market.mark_price_ticks <= peak * (1.0 - dist):
            return LifecycleDecision(ActionType.LIQUIDATE, "atr_stop", led.remaining_quantity,
                                     None, None, "ATR trailing-stop breach")
        return LifecycleDecision(ActionType.HOLD, "hold", None, None, None, "trend intact")


def make_baseline(name: str, **kwargs):
    """Construct a baseline by name. B4-B7 are stage-masked UnifiedLifecyclePolicy; B0-B3 are
    conventional managers. B8/B9 raise (pending admission / training)."""
    name = name.upper()
    if name in _STAGE_MASKS:
        return UnifiedLifecyclePolicy(enabled_stages=_STAGE_MASKS[name], **kwargs)
    if name == "B0":
        return BuyAndHold(**kwargs)
    if name == "B1":
        return FixedSizeHold(**kwargs)
    if name == "B2":
        return FixedStopTake(**kwargs)
    if name == "B3":
        return ATRStop(**kwargs)
    if name in ("B8", "B9"):
        raise NotImplementedError(
            f"{name} is pending admission (B8 PF8.1 forecast admission; B9 RL training) — a "
            "comparative run must not substitute an unadmitted model")
    raise ValueError(f"unknown baseline {name!r}")


ALL_READY_BASELINES = ("B0", "B1", "B2", "B3", "B4", "B5", "B6", "B7")
