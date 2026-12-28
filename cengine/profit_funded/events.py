"""PF1 lifecycle events — executed economic events folded by :class:`PositionLedger`.

All amounts are exact: share quantities are :class:`cengine.quantity.Quantity` (nano-units), money
is an integer count of **money-ticks** (:data:`MONEY_SCALE` = 10_000 ticks per dollar, mirroring the
engine-wide ``DEFAULT_PRICE_SCALE``). Every event carries an ``event_id`` (idempotency key), a
``sequence`` (deterministic total order) and a ``timestamp_ns``. Events describe ACTUAL executed
facts, never proposed orders.
"""
from __future__ import annotations

from dataclasses import dataclass

from cengine.quantity import Quantity

# Money-ticks per dollar. Mirrors market_data.alpaca_stream.DEFAULT_PRICE_SCALE (10_000); a
# drift-guard test asserts equality so the two can never silently diverge.
MONEY_SCALE = 10_000

# Reserved event-id prefix for HYPOTHETICAL (counterfactual) fills. An authoritative ledger refuses
# any event whose id carries this prefix, so a simulated fill can never be mistaken for, or
# mutate, a confirmed execution. The CTE only ever applies these to non-authoritative clones.
COUNTERFACTUAL_ID_PREFIX = "__cf__"


def _check_int(name: str, value, *, positive: bool = False, non_negative: bool = False) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(f"{name} must be int money-ticks")
    if positive and value <= 0:
        raise ValueError(f"{name} must be strictly positive")
    if non_negative and value < 0:
        raise ValueError(f"{name} must be non-negative")


@dataclass(frozen=True, slots=True)
class Fill:
    """An executed fill. ``side`` is 'buy' or 'sell'; long-only (a sell may not exceed remaining).

    ``price_ticks`` is the execution price in money-ticks. ``fee_ticks`` is the commission/fee for
    this fill in money-ticks (>= 0); Alpaca equities are commission-free (0) but the field keeps the
    accounting general.
    """

    event_id: str
    sequence: int
    side: str
    quantity: Quantity
    price_ticks: int
    fee_ticks: int = 0
    timestamp_ns: int = 0

    def __post_init__(self) -> None:
        if self.side not in ("buy", "sell"):
            raise ValueError(f"Fill.side must be 'buy' or 'sell', got {self.side!r}")
        if not isinstance(self.quantity, Quantity):
            raise TypeError("Fill.quantity must be a Quantity")
        if self.quantity.units <= 0:
            raise ValueError("Fill.quantity must be strictly positive")
        _check_int("Fill.price_ticks", self.price_ticks, positive=True)
        _check_int("Fill.fee_ticks", self.fee_ticks, non_negative=True)


@dataclass(frozen=True, slots=True)
class Split:
    """A stock split of ratio ``numerator:denominator`` (forward if num>den, reverse if num<den).

    Post-split quantity = pre-split × num/den. Aggregate cost basis, cumulative realized P&L and net
    unrecovered capital are preserved; only per-share basis and quantity rescale. If the result is
    not an exact nano-share quantity, a ``cash_in_lieu_price_ticks`` must be supplied: whole shares
    are retained and the fractional remainder is cashed out at that price (a basis-reducing sale).
    """

    event_id: str
    sequence: int
    numerator: int
    denominator: int
    cash_in_lieu_price_ticks: int | None = None
    timestamp_ns: int = 0

    def __post_init__(self) -> None:
        _check_int("Split.numerator", self.numerator, positive=True)
        _check_int("Split.denominator", self.denominator, positive=True)
        if self.cash_in_lieu_price_ticks is not None:
            _check_int(
                "Split.cash_in_lieu_price_ticks", self.cash_in_lieu_price_ticks, positive=True)


@dataclass(frozen=True, slots=True)
class Dividend:
    """A cash dividend of ``per_share_ticks`` per held share.

    ``action='accrue'`` records an entitlement (receivable — NOT buying power) on the currently held
    shares at the ex-date; ``action='pay'`` moves that entitlement from receivable to paid cash. The
    two events share a ``dividend_id``.
    """

    event_id: str
    sequence: int
    dividend_id: str
    per_share_ticks: int
    action: str
    timestamp_ns: int = 0

    def __post_init__(self) -> None:
        if self.action not in ("accrue", "pay"):
            raise ValueError("Dividend.action must be 'accrue' or 'pay'")
        _check_int("Dividend.per_share_ticks", self.per_share_ticks, positive=True)


@dataclass(frozen=True, slots=True)
class UnsupportedCorporateAction:
    """A corporate action PF1 does not model economically (merger, spinoff, delisting, ...).

    Applying it QUARANTINES the lifecycle: exposure-increasing events are blocked until a
    :class:`ResolveQuarantine`.
    """

    event_id: str
    sequence: int
    action_type: str
    reason: str
    timestamp_ns: int = 0


@dataclass(frozen=True, slots=True)
class ResolveQuarantine:
    """Clears a quarantine after the unsupported action has been reconciled out of band."""

    event_id: str
    sequence: int
    resolution: str
    timestamp_ns: int = 0


# Evidence/risk-driven lifecycle control signals (PF2). These carry NO economic effect on the
# ledger; they drive the lifecycle state machine only. Fills drive execution-side transitions.
LIFECYCLE_SIGNALS = (
    "confirm",          # evidence supports the thesis -> CONFIRMING
    "core",             # position matured into a core holding -> CORE_HOLDING
    "pullback",         # harvested, now monitoring for a reload opportunity -> PULLBACK_MONITORING
    "reload_arm",       # a reload is justified; the next add becomes a RELOADING add
    "invalidate",       # thesis invalidated (evidence) -> INVALIDATED (from any active state)
    "mandatory_exit",   # independent risk control demands exit -> LIQUIDATING (any active state)
)


@dataclass(frozen=True, slots=True)
class LifecycleSignal:
    """A non-economic lifecycle control signal. ``signal`` is one of :data:`LIFECYCLE_SIGNALS`."""

    event_id: str
    sequence: int
    signal: str
    reason: str = ""
    timestamp_ns: int = 0

    def __post_init__(self) -> None:
        if self.signal not in LIFECYCLE_SIGNALS:
            raise ValueError(f"LifecycleSignal.signal must be one of {LIFECYCLE_SIGNALS}")
