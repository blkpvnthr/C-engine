"""Canonical fixed-point quantity representation (M11.4 §5).

ONE exact quantity type shared across C-Engine's Python boundaries (and mirrored in the native C++
RiskEngine). A quantity is an integer count of **nano-units** — ``QUANTITY_SCALE = 1_000_000_000``
sub-units per share/coin, i.e. **9 fractional decimal digits**. That scale is chosen from the
authoritative provider contract, not for convenience: Alpaca documents a maximum of **9 decimal
places** for both fractional-equity ``qty`` and crypto ``qty`` (excess is truncated toward zero by
the venue), so 9 digits represents every quantity the broker will accept without loss. It mirrors
the engine's existing integer price-"ticks" convention (prices are scaled int, scale 10_000); binary
float is never used as an authoritative execution quantity.

Numerical safety (§6): units are a signed value held within the **int64** range so the value
round-trips losslessly through the native C++ ``int64_t`` boundary and DuckDB ``BIGINT``.
``INT64_MIN`` is deliberately rejected so negation and ``abs`` can never overflow. Construction is
checked; arithmetic is checked and raises rather than wrapping/saturating/truncating. The maximum
representable quantity is ``(2**63 - 1) / 1e9 ≈ 9.22e9`` shares — far beyond any documented broker
position limit. Monetary products (quantity × price) are computed in Python's arbitrary-precision
integers, so the notional calculation itself cannot overflow; the result is range-checked where it
must cross back into a fixed-width boundary.

Parsing vs quantization (§7): :meth:`Quantity.parse` is EXACT — it rejects any value finer than 9
decimal places (an unsupported precision) rather than silently rounding, so an authoritative broker
quantity is never distorted. Order-sizing quantization is the separate, explicit :meth:`quantize`
(truncate toward zero by default, matching the venue). An authoritative fill is therefore never
rounded merely to satisfy a strategy's sizing increment.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Union

QUANTITY_DECIMALS = 9
QUANTITY_SCALE = 10 ** QUANTITY_DECIMALS  # 1_000_000_000 nano-units per share/coin

# Signed int64 range, with INT64_MIN excluded so -x and abs(x) are always representable.
_MAX_UNITS = 2 ** 63 - 1
_MIN_UNITS = -(2 ** 63 - 1)

_SCALE_DEC = Decimal(QUANTITY_SCALE)


class QuantityError(ValueError):
    """Base class for quantity construction / arithmetic failures."""


class UnsupportedQuantityPrecision(QuantityError):
    """A value carries more precision than the canonical 9 decimal places."""


class QuantityOverflow(QuantityError):
    """A value or arithmetic result is outside the representable int64 unit range."""


def _check_units(units: int) -> int:
    if isinstance(units, bool) or not isinstance(units, int):
        raise QuantityError(f"quantity units must be int, got {type(units).__name__}")
    if units < _MIN_UNITS or units > _MAX_UNITS:
        raise QuantityOverflow(f"quantity units {units} outside representable int64 range")
    return units


@dataclass(frozen=True, slots=True)
class Quantity:
    """An exact fixed-point quantity: a signed integer count of nano-units (1e-9 of a share)."""

    _units: int

    def __post_init__(self) -> None:
        _check_units(self._units)

    # ---------------------------------------------------------------- builders
    @classmethod
    def from_units(cls, units: int) -> "Quantity":
        """Wrap a raw nano-unit count (checked int64)."""
        return cls(_check_units(units))

    @classmethod
    def from_shares(cls, shares: int) -> "Quantity":
        """A whole-share quantity (the common integer-share case)."""
        if isinstance(shares, bool) or not isinstance(shares, int):
            raise QuantityError("from_shares requires an int number of whole shares")
        return cls(_check_units(shares * QUANTITY_SCALE))

    @classmethod
    def zero(cls) -> "Quantity":
        return cls(0)

    @classmethod
    def parse(cls, value: Union[int, str, Decimal]) -> "Quantity":
        """Parse an EXACT quantity from an int, a decimal string, or a Decimal.

        Rejects binary ``float`` (never an authoritative quantity), non-finite values, and any value
        finer than 9 decimal places (:class:`UnsupportedQuantityPrecision` — the caller must
        :meth:`quantize` deliberately if truncation is intended). The broker/boundary parser; it
        never rounds."""
        if isinstance(value, bool):
            raise QuantityError("bool is not a valid quantity")
        if isinstance(value, float):
            raise QuantityError(
                "float is not an authoritative quantity; use Quantity.from_float_checked")
        if isinstance(value, int):
            return cls.from_shares(value)
        if isinstance(value, Decimal):
            dec = value
        elif isinstance(value, str):
            try:
                dec = Decimal(value.strip())
            except (InvalidOperation, ValueError) as exc:
                raise QuantityError(f"malformed quantity string {value!r}") from exc
        else:
            raise QuantityError(f"unsupported quantity type {type(value).__name__}")
        if not dec.is_finite():
            raise QuantityError(f"non-finite quantity {value!r}")
        scaled = dec * _SCALE_DEC
        if scaled != scaled.to_integral_value():
            raise UnsupportedQuantityPrecision(
                f"quantity {value!r} exceeds {QUANTITY_DECIMALS} decimal places")
        return cls(_check_units(int(scaled)))

    @classmethod
    def from_float_checked(cls, value: float) -> "Quantity":
        """Explicit, validated conversion from an analytical ``float`` (§5). Requires a finite value
        and rejects anything finer than 9 dp — use ONLY at an analytical→economic boundary, never
        for an authoritative broker quantity."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise QuantityError("from_float_checked requires a real number")
        dec = Decimal(str(value))
        return cls.parse(dec)

    # ------------------------------------------------------------- properties
    @property
    def units(self) -> int:
        return self._units

    @property
    def is_zero(self) -> bool:
        return self._units == 0

    @property
    def is_integral(self) -> bool:
        """True iff the quantity is an exact whole number of shares."""
        return self._units % QUANTITY_SCALE == 0

    @property
    def sign(self) -> int:
        return (self._units > 0) - (self._units < 0)

    # ------------------------------------------------------------ conversions
    def to_decimal(self) -> Decimal:
        """Exact decimal value in shares."""
        return (Decimal(self._units) / _SCALE_DEC).normalize()

    def to_string(self) -> str:
        """Canonical decimal string (no exponent, trailing zeros trimmed, '0' for zero)."""
        dec = Decimal(self._units) / _SCALE_DEC
        text = format(dec, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text or "0"

    def to_units(self) -> int:
        """The raw nano-unit count — the lossless wire form for native C++ and DuckDB."""
        return self._units

    def whole_shares_toward_zero(self) -> int:
        """Integer shares truncated toward zero (for display / integer-only venues). Lossy — use
        only where whole shares are required; never for economic state."""
        q, r = divmod(abs(self._units), QUANTITY_SCALE)
        return self.sign * q

    # -------------------------------------------------------------- arithmetic
    def __add__(self, other: "Quantity") -> "Quantity":
        if not isinstance(other, Quantity):
            return NotImplemented
        return Quantity(_check_units(self._units + other._units))

    def __sub__(self, other: "Quantity") -> "Quantity":
        if not isinstance(other, Quantity):
            return NotImplemented
        return Quantity(_check_units(self._units - other._units))

    def __neg__(self) -> "Quantity":
        return Quantity(-self._units)  # INT64_MIN excluded on construction -> always safe

    def __abs__(self) -> "Quantity":
        return Quantity(abs(self._units))

    # ------------------------------------------------------------- comparison
    def _other_units(self, other: object):
        if isinstance(other, Quantity):
            return other._units
        if isinstance(other, int) and not isinstance(other, bool):
            # An int is interpreted as a WHOLE-SHARE count (ergonomic equality for the common case).
            return other * QUANTITY_SCALE
        return None

    def __eq__(self, other: object) -> bool:
        ou = self._other_units(other)
        return NotImplemented if ou is None else self._units == ou

    def __lt__(self, other: object) -> bool:
        ou = self._other_units(other)
        return NotImplemented if ou is None else self._units < ou

    def __le__(self, other: object) -> bool:
        ou = self._other_units(other)
        return NotImplemented if ou is None else self._units <= ou

    def __gt__(self, other: object) -> bool:
        ou = self._other_units(other)
        return NotImplemented if ou is None else self._units > ou

    def __ge__(self, other: object) -> bool:
        ou = self._other_units(other)
        return NotImplemented if ou is None else self._units >= ou

    def __hash__(self) -> int:
        # Hash on units. NOTE: not hash-compatible with int even when integral — Quantity and int
        # must not be mixed as dict/set keys (equality-with-int is for assertions/comparisons only).
        return hash(("Quantity", self._units))

    def __bool__(self) -> bool:
        return self._units != 0

    def __repr__(self) -> str:
        return f"Quantity('{self.to_string()}')"

    # --------------------------------------------------------- order sizing
    def quantize(self, increment: "Quantity", rounding: str = ROUND_DOWN) -> "Quantity":
        """Round to a multiple of ``increment`` (order-sizing quantization). Default rounds toward
        zero (truncation), matching the venue's documented ``qty`` behaviour. Distinct from
        :meth:`parse`: this deliberately changes a quantity to fit a sizing step and must NEVER be
        applied to an authoritative broker fill."""
        if not isinstance(increment, Quantity) or increment._units <= 0:
            raise QuantityError("quantize increment must be a positive Quantity")
        q = (Decimal(self._units) / Decimal(increment._units)).to_integral_value(rounding=rounding)
        return Quantity(_check_units(int(q) * increment._units))

    # ------------------------------------------------------------ monetary
    def notional_ticks(self, price_ticks: int, rounding: str = ROUND_HALF_UP) -> int:
        """Monetary notional in price-ticks = shares × price_ticks, computed exactly in Python
        arbitrary-precision integers (cannot overflow) and rounded to an integer tick at the
        monetary boundary. ``price_ticks`` is the engine's signed integer price scale (1e4)."""
        if isinstance(price_ticks, bool) or not isinstance(price_ticks, int):
            raise QuantityError("price_ticks must be int")
        value = Decimal(self._units * price_ticks) / _SCALE_DEC
        return int(value.to_integral_value(rounding=rounding))


# Convenience singletons / constructors.
ZERO = Quantity(0)


def shares(n: int) -> Quantity:
    """Shorthand for a whole-share quantity."""
    return Quantity.from_shares(n)
