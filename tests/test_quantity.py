"""M11.4 §16 — canonical fixed-point Quantity: numerical correctness, precision, overflow,
exact round-trip, and property-based invariants.

Deterministic + property-based (seeded) tests of the pure Python quantity type. Native Python/C++
round-trip is covered separately in test_quantity_native.py.
"""

from __future__ import annotations

import random
from decimal import Decimal

import pytest

from cengine.quantity import (
    QUANTITY_DECIMALS,
    QUANTITY_SCALE,
    Quantity,
    QuantityError,
    QuantityOverflow,
    UnsupportedQuantityPrecision,
    shares,
)

_MAX_UNITS = 2 ** 63 - 1
_MIN_UNITS = -(2 ** 63 - 1)
_SEED = 20261204  # reproducible property-test seed (recorded per §16)


# 1 exact parsing of whole shares -------------------------------------------
def test_parse_whole_shares():
    assert Quantity.parse(3).units == 3 * QUANTITY_SCALE
    assert Quantity.parse("5").units == 5 * QUANTITY_SCALE
    assert Quantity.from_shares(7).units == 7 * QUANTITY_SCALE
    assert shares(2) == 2  # int-as-shares equality ergonomics


# 2 exact parsing of fractional shares --------------------------------------
def test_parse_fractional_shares():
    assert Quantity.parse("0.5").units == QUANTITY_SCALE // 2
    assert Quantity.parse("1.123456789").units == 1_123_456_789
    assert Quantity.parse(Decimal("2.000000001")).units == 2_000_000_001


# 3 smallest supported increment --------------------------------------------
def test_smallest_increment():
    assert Quantity.parse("0.000000001").units == 1
    assert QUANTITY_DECIMALS == 9 and QUANTITY_SCALE == 1_000_000_000


# 4 unsupported decimal precision rejected (not silently rounded) -----------
def test_unsupported_precision_rejected():
    with pytest.raises(UnsupportedQuantityPrecision):
        Quantity.parse("0.0000000001")       # 10 dp
    with pytest.raises(UnsupportedQuantityPrecision):
        Quantity.parse("1.1234567891")       # 10 dp


# 5 negative quantities -----------------------------------------------------
def test_negative_quantities():
    q = Quantity.parse("-3.5")
    assert q.units == -3_500_000_000 and q.sign == -1
    assert (-Quantity.from_shares(2)).units == -2 * QUANTITY_SCALE


# 6 zero --------------------------------------------------------------------
def test_zero():
    assert Quantity.zero().is_zero and not Quantity.from_shares(1).is_zero
    assert Quantity.parse("0").units == 0 and not bool(Quantity.zero())


# 7 non-finite / malformed rejected -----------------------------------------
def test_non_finite_and_malformed_rejected():
    for bad in ("nan", "inf", "-inf", "abc", "1.2.3", ""):
        with pytest.raises(QuantityError):
            Quantity.parse(bad)
    with pytest.raises(QuantityError):
        Quantity.parse(1.5)          # float rejected as non-authoritative
    with pytest.raises(QuantityError):
        Quantity.parse(True)         # bool rejected


# 8 exact decimal round-trip ------------------------------------------------
@pytest.mark.parametrize("text", ["0", "1", "3.5", "0.000000001", "1234.567890123"[:12],
                                  "-0.25", "9999.999999999"])
def test_decimal_round_trip(text):
    q = Quantity.parse(text)
    assert Quantity.parse(q.to_string()).units == q.units
    assert q.to_decimal() == Decimal(text).normalize()


# 9 repeated fractional addition (exact, no float drift) --------------------
def test_repeated_fractional_addition_exact():
    acc = Quantity.zero()
    step = Quantity.parse("0.1")
    for _ in range(10):
        acc = acc + step
    assert acc == 1 and acc.units == QUANTITY_SCALE   # 0.1*10 == 1 exactly (float would drift)


# 10 fractional subtraction -------------------------------------------------
def test_fractional_subtraction():
    assert (Quantity.parse("1.5") - Quantity.parse("0.9")).to_string() == "0.6"


# 11 comparison -------------------------------------------------------------
def test_comparison():
    assert Quantity.parse("0.5") < Quantity.parse("0.6") <= Quantity.parse("0.6")
    assert Quantity.from_shares(2) > Quantity.parse("1.999999999")
    assert Quantity.parse("3.0") == 3 and Quantity.parse("3.5") != 3


# 12 maximum representable quantity -----------------------------------------
def test_maximum_representable():
    top = Quantity.from_units(_MAX_UNITS)
    assert top.units == _MAX_UNITS
    bottom = Quantity.from_units(_MIN_UNITS)
    assert bottom.units == _MIN_UNITS and (-bottom).units == _MAX_UNITS  # neg never overflows


# 13 positive overflow rejected ---------------------------------------------
def test_positive_overflow_rejected():
    with pytest.raises(QuantityOverflow):
        Quantity.from_units(_MAX_UNITS + 1)
    with pytest.raises(QuantityOverflow):
        Quantity.from_units(_MAX_UNITS) + Quantity.parse("0.000000001")


# 14 negative overflow rejected (incl. INT64_MIN) ---------------------------
def test_negative_overflow_rejected():
    with pytest.raises(QuantityOverflow):
        Quantity.from_units(-(2 ** 63))      # INT64_MIN excluded by design
    with pytest.raises(QuantityOverflow):
        Quantity.from_units(_MIN_UNITS) - Quantity.parse("0.000000001")


# 15 intermediate multiplication (notional) cannot overflow -----------------
def test_notional_no_overflow():
    # Max shares * a large price in ticks -> huge, but computed in Python bigint, exact.
    big = Quantity.from_units(_MAX_UNITS)
    n = big.notional_ticks(1_000_000)        # $100.00/share, ROUND_HALF_UP at the monetary boundary
    assert n == round((_MAX_UNITS * 1_000_000) / QUANTITY_SCALE)
    # Fractional notional rounds at the monetary boundary.
    assert Quantity.parse("1.5").notional_ticks(1_000_000) == 1_500_000


# 16 quantity-price notional calculation ------------------------------------
def test_notional_calculation():
    assert Quantity.parse("2.5").notional_ticks(400) == 1000           # 2.5 * $0.04
    assert Quantity.from_shares(3).notional_ticks(1_000_000) == 3_000_000


# 17 explicit rounding / quantization policies ------------------------------
def test_quantize_policies():
    from decimal import ROUND_DOWN, ROUND_HALF_UP
    step = Quantity.parse("0.1")
    assert Quantity.parse("1.23").quantize(step).to_string() == "1.2"        # truncate toward zero
    assert Quantity.parse("1.23").quantize(step, ROUND_HALF_UP).to_string() == "1.2"
    assert Quantity.parse("1.27").quantize(step, ROUND_HALF_UP).to_string() == "1.3"
    # Default truncation also truncates negatives toward zero.
    assert Quantity.parse("-1.29").quantize(step, ROUND_DOWN).to_string() == "-1.2"
    with pytest.raises(QuantityError):
        Quantity.parse("1.23").quantize(Quantity.zero())


def test_whole_shares_toward_zero():
    assert Quantity.parse("3.9").whole_shares_toward_zero() == 3
    assert Quantity.parse("-3.9").whole_shares_toward_zero() == -3
    assert Quantity.from_shares(5).whole_shares_toward_zero() == 5


def test_is_integral_and_sign():
    assert Quantity.from_shares(4).is_integral and not Quantity.parse("4.5").is_integral
    assert Quantity.parse("-2").sign == -1 and Quantity.zero().sign == 0


# property-based invariants (seeded, reproducible) --------------------------
def test_property_add_sub_inverse():
    rng = random.Random(_SEED)
    for _ in range(2000):
        a = Quantity.from_units(rng.randint(_MIN_UNITS // 2, _MAX_UNITS // 2))
        b = Quantity.from_units(rng.randint(_MIN_UNITS // 2, _MAX_UNITS // 2))
        assert (a + b) - b == a                      # exact inverse, no drift
        assert (a + b) == (b + a)                    # commutative
        neg = -a
        assert -neg == a                             # double negation is identity


def test_property_parse_roundtrip():
    rng = random.Random(_SEED + 1)
    for _ in range(2000):
        units = rng.randint(_MIN_UNITS, _MAX_UNITS)
        q = Quantity.from_units(units)
        assert Quantity.parse(q.to_string()).units == units      # string round-trip exact
        assert Quantity.from_units(q.to_units()).units == units  # unit round-trip exact


def test_property_notional_matches_decimal():
    rng = random.Random(_SEED + 2)
    for _ in range(2000):
        units = rng.randint(-10 ** 15, 10 ** 15)
        price = rng.randint(1, 10 ** 9)
        q = Quantity.from_units(units)
        expected = int((Decimal(units * price) / Decimal(QUANTITY_SCALE)).to_integral_value(
            rounding="ROUND_HALF_UP"))
        assert q.notional_ticks(price) == expected
