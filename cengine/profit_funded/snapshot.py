"""OPT1 — immutable economic snapshot for fast, allocation-light counterfactual evaluation.

Profiling (PF10 instrumentation) showed ``PositionLedger.clone()`` deepcopy is ~84% of CTE cost — it
copies the idempotency dict and whole event history that a single hypothetical fill does not need.

:class:`LedgerSnapshot` captures ONLY the compact fixed-point economic scalars (no dicts, no
history) and projects a hypothetical fill with :meth:`with_fill`, returning a NEW frozen snapshot
(structural sharing is trivial — just ints). It mirrors the ledger's read-only economic API
and the EXACT fill arithmetic (same ROUND_HALF_UP basis-removed rule), verified against the deepcopy
clone+apply oracle by randomized differential tests. The authoritative ledger is never mutated.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP
from fractions import Fraction

from cengine.quantity import QUANTITY_SCALE, Quantity

from .ledger import _fraction_to_int


@dataclass(frozen=True, slots=True)
class LedgerSnapshot:
    """Compact immutable economic state of one lifecycle (OPT1 counterfactual substrate)."""

    symbol: str
    qty_units: int
    cost_basis_ticks: int
    net_realized_ticks: int
    gross_realized_ticks: int
    purchase_expenditure_ticks: int
    net_sale_proceeds_ticks: int
    closed: bool
    closed_net_realized_ticks: int | None
    first_entry_units: int
    peak_total_ticks: int
    trough_total_ticks: int
    last_total_ticks: int
    dividends_receivable_ticks: int
    dividends_paid_ticks: int
    quarantined: bool

    # ----------------------------------------------------------- construction
    @classmethod
    def from_ledger(cls, led) -> "LedgerSnapshot":
        s = led.state_snapshot()
        return cls(
            symbol=s["symbol"],
            qty_units=s["qty_units"],
            cost_basis_ticks=s["cost_basis_ticks"],
            net_realized_ticks=s["net_realized_ticks"],
            gross_realized_ticks=s["gross_realized_ticks"],
            purchase_expenditure_ticks=s["purchase_expenditure_ticks"],
            net_sale_proceeds_ticks=s["net_sale_proceeds_ticks"],
            closed=s["closed"],
            closed_net_realized_ticks=s["closed_net_realized_ticks"],
            first_entry_units=s["first_entry_units"],
            peak_total_ticks=s["peak_total_ticks"],
            trough_total_ticks=s["trough_total_ticks"],
            last_total_ticks=s["last_total_ticks"],
            dividends_receivable_ticks=s["dividends_receivable_ticks"],
            dividends_paid_ticks=s["dividends_paid_ticks"],
            quarantined=s["quarantined"],
        )

    # --------------------------------------------------- hypothetical projection
    def with_fill(self, side: str, quantity: Quantity, price_ticks: int,
                  fee_ticks: int = 0) -> "LedgerSnapshot":
        """Project one hypothetical fill, returning a NEW snapshot. Mirrors
        ``PositionLedger._apply_fill`` exactly (verified by differential tests)."""
        if side == "buy":
            notional = quantity.notional_ticks(price_ticks, rounding=ROUND_HALF_UP)
            first = self.first_entry_units if self.qty_units != 0 else quantity.units
            return replace(
                self,
                cost_basis_ticks=self.cost_basis_ticks + notional + fee_ticks,
                purchase_expenditure_ticks=self.purchase_expenditure_ticks + notional + fee_ticks,
                qty_units=self.qty_units + quantity.units,
                first_entry_units=first,
            )
        if side == "sell":
            sell_units = quantity.units
            if sell_units > self.qty_units:
                raise ValueError("sell exceeds remaining (long-only)")
            gross = quantity.notional_ticks(price_ticks, rounding=ROUND_HALF_UP)
            net = gross - fee_ticks
            basis_removed = _fraction_to_int(
                Fraction(self.cost_basis_ticks * sell_units, self.qty_units), ROUND_HALF_UP)
            new_qty = self.qty_units - sell_units
            new_basis = self.cost_basis_ticks - basis_removed
            closed = new_qty == 0
            return replace(
                self,
                cost_basis_ticks=0 if closed else new_basis,
                qty_units=new_qty,
                gross_realized_ticks=self.gross_realized_ticks + gross - basis_removed,
                net_realized_ticks=self.net_realized_ticks + net - basis_removed,
                net_sale_proceeds_ticks=self.net_sale_proceeds_ticks + net,
                closed=closed or self.closed,
                closed_net_realized_ticks=(self.net_realized_ticks + net - basis_removed) if closed
                else self.closed_net_realized_ticks,
            )
        raise ValueError(f"side must be 'buy' or 'sell', got {side!r}")

    # -------------------------------------------- read API (mirrors PositionLedger)
    @property
    def remaining_quantity(self) -> Quantity:
        return Quantity.from_units(self.qty_units)

    @property
    def remaining_cost_basis_ticks(self) -> int:
        return self.cost_basis_ticks

    @property
    def cumulative_net_realized_ticks(self) -> int:
        return self.net_realized_ticks

    @property
    def total_purchase_expenditure_ticks(self) -> int:
        return self.purchase_expenditure_ticks

    @property
    def total_net_sale_proceeds_ticks(self) -> int:
        return self.net_sale_proceeds_ticks

    @property
    def is_closed(self) -> bool:
        return self.closed

    @property
    def net_unrecovered_capital_ticks(self) -> int:
        return self.purchase_expenditure_ticks - self.net_sale_proceeds_ticks

    @property
    def ordinary_average_cost_ticks(self) -> Fraction | None:
        if self.qty_units == 0:
            return None
        return Fraction(self.cost_basis_ticks * QUANTITY_SCALE, self.qty_units)

    @property
    def theoretical_average(self) -> Fraction | None:
        if self.qty_units == 0:
            return None
        return Fraction(
            (self.cost_basis_ticks - self.net_realized_ticks) * QUANTITY_SCALE, self.qty_units)

    def theoretical_average_ticks(self, rounding: str = ROUND_HALF_UP) -> int | None:
        b = self.theoretical_average
        return None if b is None else _fraction_to_int(b, rounding)

    def market_exposure_ticks(self, price_ticks: int) -> int:
        if self.qty_units == 0:
            return 0
        return self.remaining_quantity.notional_ticks(price_ticks, rounding=ROUND_HALF_UP)

    def unrealized_ticks(self, price_ticks: int) -> int:
        if self.qty_units == 0:
            return 0
        return self.market_exposure_ticks(price_ticks) - self.cost_basis_ticks

    def total_pnl_ticks(self, price_ticks: int) -> int:
        return self.net_realized_ticks + self.unrealized_ticks(price_ticks)

    @property
    def profit_giveback_ticks(self) -> int:
        return self.peak_total_ticks - self.last_total_ticks
