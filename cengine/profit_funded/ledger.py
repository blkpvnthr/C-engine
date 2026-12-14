"""PF1 — :class:`PositionLedger`: deterministic, event-driven per-lifecycle accounting.

A pure fold over an ordered stream of executed events (fills, splits, dividends, corporate
actions). Submits no orders and never touches the native RiskEngine or any live order path. See
``docs/profit_funded/PF1_ACCOUNTING_DESIGN.md`` for units, rounding rules and invariants.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, fields
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

from cengine.quantity import QUANTITY_SCALE, Quantity

from .events import (
    COUNTERFACTUAL_ID_PREFIX,
    Dividend,
    Fill,
    ResolveQuarantine,
    Split,
    UnsupportedCorporateAction,
)


class PositionLedger:
    """Exact-integer theoretical-average accounting for one position lifecycle.

    Money is in integer money-ticks (see ``cengine.profit_funded.events.MONEY_SCALE``); share
    quantities are :class:`Quantity`. The theoretical average is exposed as an exact
    :class:`fractions.Fraction` (money-ticks per share) and only rounded to an integer tick at
    presentation.
    """

    def __init__(self, symbol: str, *, adjusted_data: bool = False) -> None:
        self.symbol = symbol
        # An authoritative ledger represents real portfolio state and refuses hypothetical
        # (counterfactual) fills. clone() produces non-authoritative copies for simulation.
        self._authoritative = True
        # Historical-simulation guard: True means the caller feeds split/dividend-ADJUSTED bars and
        # must not also apply raw corporate-action events (double counting). Enforced in PF10.
        self.adjusted_data = bool(adjusted_data)

        self._qty_units: int = 0
        self._cost_basis_ticks: int = 0
        self._net_realized_ticks: int = 0
        self._gross_realized_ticks: int = 0
        self._purchase_expenditure_ticks: int = 0
        self._net_sale_proceeds_ticks: int = 0

        self._closed: bool = False
        self._closed_net_realized_ticks: int | None = None
        self._first_entry_units: int = 0

        # Campaign MFE/MAE in total-P&L terms, updated via mark().
        self._peak_total_ticks: int = 0
        self._trough_total_ticks: int = 0
        self._last_total_ticks: int = 0

        # Dividends (separate from trading cash flows).
        self._dividends_receivable_ticks: int = 0
        self._dividends_paid_ticks: int = 0
        self._dividend_receivable_by_id: dict[str, int] = {}

        # Corporate-action quarantine.
        self._quarantined: bool = False
        self._quarantine_reason: str | None = None

        self._applied: dict[str, tuple] = {}
        self._last_sequence: int | None = None

    # ------------------------------------------------------------------ fold
    @classmethod
    def from_events(cls, symbol: str, events, *, adjusted_data: bool = False) -> "PositionLedger":
        """Reconstruct a ledger by folding ``events`` in strictly-increasing ``sequence`` order."""
        led = cls(symbol, adjusted_data=adjusted_data)
        for ev in events:
            led.apply(ev)
        return led

    def apply(self, event) -> None:
        """Apply one executed event. Idempotent on ``event_id``; enforces sequence order."""
        if self._authoritative and str(event.event_id).startswith(COUNTERFACTUAL_ID_PREFIX):
            raise CounterfactualOnAuthoritativeLedger(
                f"hypothetical event {event.event_id!r} cannot be applied to a live ledger")
        fingerprint = self._fingerprint(event)
        prior = self._applied.get(event.event_id)
        if prior is not None:
            if prior == fingerprint:
                return  # exact duplicate — no-op
            raise ConflictingDuplicateEvent(
                f"event_id {event.event_id!r} reapplied with different content")

        if self._last_sequence is not None and event.sequence <= self._last_sequence:
            raise NonMonotonicSequence(
                f"event sequence {event.sequence} <= last applied {self._last_sequence}")

        if isinstance(event, Fill):
            self._apply_fill(event)
        elif isinstance(event, Split):
            self._apply_split(event)
        elif isinstance(event, Dividend):
            self._apply_dividend(event)
        elif isinstance(event, UnsupportedCorporateAction):
            self._quarantined = True
            self._quarantine_reason = event.reason
        elif isinstance(event, ResolveQuarantine):
            self._quarantined = False
        else:
            raise TypeError(f"unsupported event type {type(event).__name__}")

        self._applied[event.event_id] = fingerprint
        self._last_sequence = event.sequence
        self._check_invariants()

    @staticmethod
    def _fingerprint(event) -> tuple:
        content = {f.name: getattr(event, f.name) for f in fields(event)}
        return (type(event).__name__, tuple(sorted(content.items())))

    # --------------------------------------------------------------- fills
    def _apply_fill(self, fill: Fill) -> None:
        if self._closed:
            raise LifecycleClosed("lifecycle is closed; open a new ledger for a new lifecycle")
        if fill.side == "buy":
            if self._quarantined:
                raise QuarantinedLedger(
                    f"exposure increase blocked while quarantined: {self._quarantine_reason}")
            notional = fill.quantity.notional_ticks(fill.price_ticks, rounding=ROUND_HALF_UP)
            # Entry commission is part of the all-in cost basis (true cost per share) — this is also
            # what keeps the accounting/cash-flow conservation identity exact.
            self._cost_basis_ticks += notional + fill.fee_ticks
            self._purchase_expenditure_ticks += notional + fill.fee_ticks
            if self._qty_units == 0:
                self._first_entry_units = fill.quantity.units
            self._qty_units += fill.quantity.units
        else:  # sell — realize at average cost, long-only, no double count
            sell_units = fill.quantity.units
            if sell_units > self._qty_units:
                raise OversellError(
                    f"sell of {fill.quantity.to_string()} exceeds remaining "
                    f"{Quantity.from_units(self._qty_units).to_string()} (long-only)")
            gross_proceeds = fill.quantity.notional_ticks(fill.price_ticks, rounding=ROUND_HALF_UP)
            net_proceeds = gross_proceeds - fill.fee_ticks
            # Cost basis removed = round-half-up of the exact rational; remainder stays in basis.
            # ΣD cancels in the conservation identity, so this choice never affects B, total P&L or
            # reconciliation — only the realized-vs-remaining presentation split.
            basis_removed = _fraction_to_int(
                Fraction(self._cost_basis_ticks * sell_units, self._qty_units), ROUND_HALF_UP)
            self._cost_basis_ticks -= basis_removed
            self._qty_units -= sell_units
            self._gross_realized_ticks += gross_proceeds - basis_removed
            self._net_realized_ticks += net_proceeds - basis_removed
            self._net_sale_proceeds_ticks += net_proceeds
            if self._qty_units == 0:
                self._finalize()

    # --------------------------------------------------------------- splits
    def _apply_split(self, split: Split) -> None:
        if self._qty_units == 0:
            return  # nothing to split
        target = Fraction(self._qty_units * split.numerator, split.denominator)
        if target.denominator == 1:
            # Exact nano-share result: aggregate basis preserved, only quantity rescales.
            self._qty_units = int(target)
            return
        # Fractional result — requires cash-in-lieu; retain whole shares, cash out the remainder.
        if split.cash_in_lieu_price_ticks is None:
            raise CorporateActionError(
                f"split {split.numerator}:{split.denominator} yields fractional shares; "
                "cash_in_lieu_price_ticks required")
        whole_shares = int(target // QUANTITY_SCALE)
        new_units = whole_shares * QUANTITY_SCALE
        residual_units = target - new_units  # Fraction
        cil_cash = _fraction_to_int(
            residual_units * split.cash_in_lieu_price_ticks / QUANTITY_SCALE, ROUND_HALF_UP)
        basis_before = self._cost_basis_ticks
        basis_retained = _fraction_to_int(
            Fraction(basis_before) * new_units / target, ROUND_HALF_UP)
        basis_removed = basis_before - basis_retained  # exact: no rounding gap vs aggregate
        self._cost_basis_ticks = basis_retained
        self._qty_units = new_units
        self._gross_realized_ticks += cil_cash - basis_removed
        self._net_realized_ticks += cil_cash - basis_removed
        self._net_sale_proceeds_ticks += cil_cash
        if self._qty_units == 0:
            self._finalize()

    # ------------------------------------------------------------ dividends
    def _apply_dividend(self, div: Dividend) -> None:
        if div.action == "accrue":
            amount = 0 if self._qty_units == 0 else self.remaining_quantity.notional_ticks(
                div.per_share_ticks, rounding=ROUND_HALF_UP)
            self._dividend_receivable_by_id[div.dividend_id] = (
                self._dividend_receivable_by_id.get(div.dividend_id, 0) + amount)
            self._dividends_receivable_ticks += amount
        else:  # pay — move the previously accrued entitlement to paid cash
            amount = self._dividend_receivable_by_id.get(div.dividend_id, 0)
            self._dividends_receivable_ticks -= amount
            self._dividends_paid_ticks += amount
            self._dividend_receivable_by_id[div.dividend_id] = 0

    def _finalize(self) -> None:
        self._closed = True
        self._closed_net_realized_ticks = self._net_realized_ticks
        self._cost_basis_ticks = 0

    # ---------------------------------------------------------- invariants
    def _check_invariants(self) -> None:
        # Exact integer conservation: cost-basis-derived and cash-flow-derived break-even numerators
        # are identically equal. A violation is an accounting bug, not a tolerance issue.
        acct = self._cost_basis_ticks - self._net_realized_ticks
        cash = self._purchase_expenditure_ticks - self._net_sale_proceeds_ticks
        if not self._closed and acct != cash:
            raise AccountingInvariantViolation(
                f"theoretical-average numerators diverged: accounting={acct} cash={cash}")

    # ---------------------------------------------------------- properties
    @property
    def remaining_quantity(self) -> Quantity:
        return Quantity.from_units(self._qty_units)

    @property
    def remaining_cost_basis_ticks(self) -> int:
        return self._cost_basis_ticks

    @property
    def cumulative_net_realized_ticks(self) -> int:
        return self._net_realized_ticks

    @property
    def cumulative_gross_realized_ticks(self) -> int:
        return self._gross_realized_ticks

    @property
    def total_purchase_expenditure_ticks(self) -> int:
        return self._purchase_expenditure_ticks

    @property
    def total_net_sale_proceeds_ticks(self) -> int:
        return self._net_sale_proceeds_ticks

    @property
    def is_closed(self) -> bool:
        return self._closed

    @property
    def closed_net_realized_ticks(self) -> int | None:
        return self._closed_net_realized_ticks

    @property
    def net_unrecovered_capital_ticks(self) -> int:
        """Trading capital still committed = purchase expenditure − net sale proceeds. May go
        negative once realized proceeds exceed outlay (capital over-recovered)."""
        return self._purchase_expenditure_ticks - self._net_sale_proceeds_ticks

    @property
    def capital_recovery_fraction(self) -> Fraction:
        if self._purchase_expenditure_ticks == 0:
            return Fraction(0)
        return Fraction(self._net_sale_proceeds_ticks, self._purchase_expenditure_ticks)

    @property
    def ordinary_average_cost_ticks(self) -> Fraction | None:
        """Ordinary weighted-average inventory cost (money-ticks/share) — the brokerage-comparable
        figure, distinct from the profit-funded :attr:`theoretical_average`. None when closed."""
        if self._qty_units == 0:
            return None
        return Fraction(self._cost_basis_ticks * QUANTITY_SCALE, self._qty_units)

    @property
    def theoretical_average(self) -> Fraction | None:
        """Exact theoretical average B (money-ticks/share); None when the lifecycle is closed."""
        if self._qty_units == 0:
            return None
        return Fraction(
            (self._cost_basis_ticks - self._net_realized_ticks) * QUANTITY_SCALE, self._qty_units)

    def theoretical_average_ticks(self, rounding: str = ROUND_HALF_UP) -> int | None:
        b = self.theoretical_average
        if b is None:
            return None
        return _fraction_to_int(b, rounding)

    # -------------------------------------------------------------- dividends
    @property
    def dividends_receivable_ticks(self) -> int:
        """Entitled but unpaid dividend cash. NOT buying power."""
        return self._dividends_receivable_ticks

    @property
    def dividends_paid_ticks(self) -> int:
        """Dividend cash actually received."""
        return self._dividends_paid_ticks

    @property
    def entitled_dividends_ticks(self) -> int:
        """Total entitled dividend income = receivable + paid."""
        return self._dividends_receivable_ticks + self._dividends_paid_ticks

    @property
    def dividend_cash_available_ticks(self) -> int:
        """Dividend cash eligible as buying power = paid only (never receivable)."""
        return self._dividends_paid_ticks

    @property
    def economic_break_even(self) -> Fraction | None:
        """Theoretical average reduced by entitled dividend income per share. None when closed."""
        b = self.theoretical_average
        if b is None:
            return None
        return b - Fraction(self.entitled_dividends_ticks * QUANTITY_SCALE, self._qty_units)

    # ------------------------------------------------------------ quarantine
    @property
    def quarantined(self) -> bool:
        return self._quarantined

    @property
    def quarantine_reason(self) -> str | None:
        return self._quarantine_reason

    # ---------------------------------------------------- mark-dependent risk
    def market_exposure_ticks(self, price_ticks: int) -> int:
        """Current market exposure = remaining shares × mark. This is the position's downside at
        risk, independent of break-even; a negative theoretical average never zeroes it."""
        if self._qty_units == 0:
            return 0
        return self.remaining_quantity.notional_ticks(price_ticks, rounding=ROUND_HALF_UP)

    def unrealized_ticks(self, price_ticks: int) -> int:
        """Unrealized P&L on the remaining shares = market exposure − remaining cost basis."""
        if self._qty_units == 0:
            return 0
        return self.market_exposure_ticks(price_ticks) - self._cost_basis_ticks

    def total_pnl_ticks(self, price_ticks: int) -> int:
        """Total P&L if the remainder is marked at ``price_ticks`` = realized + unrealized."""
        return self._net_realized_ticks + self.unrealized_ticks(price_ticks)

    def mark(self, price_ticks: int) -> int:
        """Update campaign MFE/MAE from a price mark and return the total P&L at that mark."""
        total = self.total_pnl_ticks(price_ticks)
        self._last_total_ticks = total
        self._peak_total_ticks = max(self._peak_total_ticks, total)
        self._trough_total_ticks = min(self._trough_total_ticks, total)
        return total

    @property
    def campaign_mfe_ticks(self) -> int:
        return self._peak_total_ticks

    @property
    def campaign_mae_ticks(self) -> int:
        return self._trough_total_ticks

    @property
    def profit_giveback_ticks(self) -> int:
        """Peak total P&L reached minus the most recent marked total P&L (>= 0)."""
        return self._peak_total_ticks - self._last_total_ticks

    def clone(self) -> "PositionLedger":
        """A fully independent deep copy — the reference ORACLE for counterfactual simulation.
        Mutating the clone never affects the original. The clone is NON-authoritative, so it accepts
        hypothetical (counterfactual) fills that the authoritative original refuses. OPT1's
        :meth:`economic_snapshot` is the fast path; this deepcopy is retained for parity testing."""
        c = copy.deepcopy(self)
        c._authoritative = False
        return c

    def economic_snapshot(self):
        """OPT1 fast counterfactual substrate: a compact immutable snapshot of the economic scalars
        only (no history, no dicts). See :class:`cengine.profit_funded.snapshot.LedgerSnapshot`."""
        from .snapshot import LedgerSnapshot
        return LedgerSnapshot.from_ledger(self)

    # ------------------------------------------------------- restart/replay
    def state_snapshot(self) -> dict:
        """Complete exact-integer state. Two ledgers fed identical event streams produce identical
        snapshots (replay determinism); also the durable restart-recovery form."""
        return {
            "symbol": self.symbol,
            "qty_units": self._qty_units,
            "cost_basis_ticks": self._cost_basis_ticks,
            "net_realized_ticks": self._net_realized_ticks,
            "gross_realized_ticks": self._gross_realized_ticks,
            "purchase_expenditure_ticks": self._purchase_expenditure_ticks,
            "net_sale_proceeds_ticks": self._net_sale_proceeds_ticks,
            "closed": self._closed,
            "closed_net_realized_ticks": self._closed_net_realized_ticks,
            "first_entry_units": self._first_entry_units,
            "peak_total_ticks": self._peak_total_ticks,
            "trough_total_ticks": self._trough_total_ticks,
            "last_total_ticks": self._last_total_ticks,
            "last_sequence": self._last_sequence,
            "dividends_receivable_ticks": self._dividends_receivable_ticks,
            "dividends_paid_ticks": self._dividends_paid_ticks,
            "quarantined": self._quarantined,
            "quarantine_reason": self._quarantine_reason,
        }

    # ------------------------------------------------------ reconciliation
    def reconcile_against_broker(
        self,
        broker_quantity: Quantity,
        broker_avg_entry_price_ticks: int,
        price_tolerance_ticks: int = 0,
    ) -> "ReconciliationResult":
        """Compare internal economic state against a brokerage snapshot. Quantity must match
        exactly; the ordinary average cost may differ within ``price_tolerance_ticks`` (lot method,
        fees, rounding). Divergences are REPORTED, never written back over lifecycle history."""
        if not isinstance(broker_quantity, Quantity):
            raise TypeError("broker_quantity must be a Quantity")
        qty_matches = broker_quantity.units == self._qty_units
        internal_avg = self.ordinary_average_cost_ticks
        if internal_avg is None:
            price_ok = broker_avg_entry_price_ticks == 0
            diff = Fraction(broker_avg_entry_price_ticks)
        else:
            diff = internal_avg - broker_avg_entry_price_ticks
            price_ok = abs(diff) <= price_tolerance_ticks
        return ReconciliationResult(
            reconciled=qty_matches and price_ok,
            quantity_matches=qty_matches,
            price_within_tolerance=price_ok,
            internal_quantity=self.remaining_quantity,
            broker_quantity=broker_quantity,
            internal_avg_cost_ticks=internal_avg,
            broker_avg_entry_price_ticks=broker_avg_entry_price_ticks,
            price_difference_ticks=_fraction_to_int(diff, ROUND_HALF_UP),
        )


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    """Outcome of comparing a ledger against a brokerage snapshot. Purely informational — the ledger
    is never mutated to force agreement."""

    reconciled: bool
    quantity_matches: bool
    price_within_tolerance: bool
    internal_quantity: Quantity
    broker_quantity: Quantity
    internal_avg_cost_ticks: Fraction | None
    broker_avg_entry_price_ticks: int
    price_difference_ticks: int


def _fraction_to_int(value: Fraction, rounding: str) -> int:
    """Round an exact Fraction to the nearest integer using a Decimal rounding mode."""
    quotient = Decimal(value.numerator) / Decimal(value.denominator)
    return int(quotient.to_integral_value(rounding=rounding))


class LedgerError(Exception):
    """Base class for PositionLedger accounting failures."""


class OversellError(LedgerError):
    """A sell would exceed remaining inventory (long-only invariant)."""


class LifecycleClosed(LedgerError):
    """An event was applied to an already-closed lifecycle."""


class ConflictingDuplicateEvent(LedgerError):
    """An event_id was reapplied with different content."""


class NonMonotonicSequence(LedgerError):
    """An event was applied out of sequence order."""


class AccountingInvariantViolation(LedgerError):
    """The exact conservation invariant between accounting and cash-flow break-even was violated."""


class CorporateActionError(LedgerError):
    """A corporate action could not be applied deterministically (e.g. fractional split w/o CIL)."""


class QuarantinedLedger(LedgerError):
    """An exposure-increasing event was applied to a quarantined lifecycle."""


class CounterfactualOnAuthoritativeLedger(LedgerError):
    """A hypothetical (counterfactual) fill was applied to an authoritative ledger."""
