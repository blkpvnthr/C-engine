"""Numerically stable lot quantization for V11.2 research."""
import numpy as np


def stable_lot(q, fractional):
    q = np.asarray(q, dtype=np.float64)

    if not np.isfinite(q).all():
        raise ArithmeticError("Nonfinite lot quantity")

    q = np.maximum(q, 0.0)

    scale = np.where(
        np.asarray(fractional, dtype=bool)[:, None],
        1_000_000.0,
        1.0
    )

    units = q * scale
    nearest = np.rint(units)

    # Correct representation noise, not genuine fractional lots.
    tolerance = 4.0 * np.spacing(
        np.maximum(np.abs(units), 1.0)
    )

    units = np.where(
        np.abs(units - nearest) <= tolerance,
        nearest,
        units
    )

    result = np.floor(units) / scale

    if np.any(result < 0):
        raise ArithmeticError("Negative lot quantity")

    if np.any(
        result - q >
        4.0 * np.spacing(np.maximum(q, 1.0))
    ):
        raise ArithmeticError("Lot exceeds requested quantity")

    return result


def install_stable_lot(ledger_class):
    def _lot(self, q):
        return stable_lot(q, self.frac)

    ledger_class._lot = _lot
