"""Atomic risk reservations spanning pending orders and authoritative positions.

Exact fixed-point (nano-unit, scale 1e9) accounting on the canonical Quantity contract. Whole-share
callers remain byte-identical: a legacy ``quantity`` (shares) is interpreted as ``quantity * 1e9``
nano-units, so every existing projection / notional value is unchanged. Fractional orders carry
``quantity_nanos`` directly and are NEVER represented by only their whole-share component. The book
is the single shared reservation authority for an account (no parallel system); all mutation is
guarded by a re-entrant lock for concurrency-safe admission.
"""

from __future__ import annotations

from dataclasses import dataclass
from threading import RLock

from order_manager import Side

_SCALE = 1_000_000_000


@dataclass(frozen=True, slots=True)
class RiskReservation:
    client_order_id: str
    symbol: str
    side: Side
    quantity: int                      # legacy whole-share quantity (0 for a pure fractional order)
    price_ticks: int
    quantity_nanos: int = 0            # exact fixed-point quantity; authoritative when non-zero

    @property
    def nanos(self) -> int:
        """Effective reserved quantity in nano-units (whole-share quantity scaled when needed)."""
        return self.quantity_nanos if self.quantity_nanos else self.quantity * _SCALE

    @property
    def signed_quantity(self) -> int:
        return self.quantity if self.side is Side.BUY else -self.quantity

    @property
    def signed_nanos(self) -> int:
        return self.nanos if self.side is Side.BUY else -self.nanos

    @property
    def notional_ticks(self) -> int:
        return self.nanos * self.price_ticks // _SCALE


@dataclass
class _Live:
    reservation: RiskReservation
    filled_nanos: int = 0

    @property
    def remaining_nanos(self) -> int:
        return max(0, self.reservation.nanos - self.filled_nanos)

    @property
    def signed_remaining_nanos(self) -> int:
        r = self.remaining_nanos
        return r if self.reservation.side is Side.BUY else -r


class RiskReservationBook:
    """The shared, concurrency-safe reservation authority for one account."""

    def __init__(self) -> None:
        self._items: dict[str, _Live] = {}
        self._lock = RLock()

    # ------------------------------------------------------------------ admission
    def reserve(self, reservation: RiskReservation) -> None:
        if reservation.nanos <= 0 or reservation.price_ticks <= 0:
            raise ValueError("reservation quantity and price must be positive")
        with self._lock:
            if reservation.client_order_id in self._items:
                raise ValueError("duplicate risk reservation")
            self._items[reservation.client_order_id] = _Live(reservation)

    def release(self, client_order_id: str) -> None:
        with self._lock:
            self._items.pop(client_order_id, None)

    def apply_fill(self, client_order_id: str, *, filled_nanos: int) -> None:
        """Reduce a reservation by a (partial) fill; fully-filled reservations are removed.
        Over-fill is clamped so remaining never goes negative."""
        if filled_nanos < 0:
            raise ValueError("filled_nanos must be non-negative")
        with self._lock:
            live = self._items.get(client_order_id)
            if live is None:
                return
            live.filled_nanos += filled_nanos
            if live.remaining_nanos <= 0:
                self._items.pop(client_order_id, None)

    # ------------------------------------------------------------------ queries
    def remaining_nanos(self, client_order_id: str) -> int:
        with self._lock:
            live = self._items.get(client_order_id)
            return live.remaining_nanos if live is not None else 0

    def projected_position_nanos(self, symbol: str, authoritative_position_nanos: int) -> int:
        with self._lock:
            return authoritative_position_nanos + sum(
                live.signed_remaining_nanos for live in self._items.values()
                if live.reservation.symbol == symbol
            )

    def projected_position(self, symbol: str, authoritative_position: int) -> int:
        """Whole-share projection (toward zero) — backward-compatible with legacy int callers and
        now also accounts for any fractional reservations exactly before flooring."""
        auth_nanos = authoritative_position * _SCALE
        proj = self.projected_position_nanos(symbol, auth_nanos)
        # integer division toward zero (Python // floors toward -inf; correct toward-zero here)
        return int(proj / _SCALE) if proj < 0 else proj // _SCALE

    def would_oversell(self, symbol: str, authoritative_position_nanos: int,
                       sell_nanos: int) -> bool:
        """True when an additional SELL of ``sell_nanos`` would drive the reservation-projected
        position negative (fractional oversell)."""
        return self.projected_position_nanos(symbol, authoritative_position_nanos) - sell_nanos < 0

    def gross_notional_ticks(self) -> int:
        with self._lock:
            return sum(
                live.remaining_nanos * live.reservation.price_ticks // _SCALE
                for live in self._items.values()
            )

    def reserved_buy_notional_ticks(self) -> int:
        with self._lock:
            return sum(
                live.remaining_nanos * live.reservation.price_ticks // _SCALE
                for live in self._items.values() if live.reservation.side is Side.BUY
            )

    def snapshot(self) -> tuple[RiskReservation, ...]:
        with self._lock:
            return tuple(live.reservation for live in self._items.values())
