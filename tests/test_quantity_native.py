"""M11.4 §8 / §16(18) — Python <-> native C++ canonical quantity round-trip.

The native side runs in a CLEAN SUBPROCESS that loads the ISOLATED ``build-m11`` extension by
explicit path (and asserts the loaded module's ``__file__`` is that build, not the stale installed
venv binary — the §8 "verify the loaded extension originates from the intended build" requirement).
That subprocess compares the native ``Quantity`` against the pure-Python ``cengine.quantity.Quantity``
for units round-trip, ``from_shares``, notional (round-half-away-from-zero), arithmetic, overflow and
decimal-string agreement, over deterministic + seeded-random cases. Loading in a subprocess also
avoids pybind11 double-registration against any already-imported venv ``_cengine_native``.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_BUILD_DIR = _ROOT / "build-m11"


def _isolated_so() -> pathlib.Path | None:
    if not _BUILD_DIR.exists():
        return None
    sos = list(_BUILD_DIR.glob("_cengine_native*.so"))
    return sos[0] if sos else None


_CHILD = r'''
import importlib.util, pathlib, random, sys
from decimal import Decimal

SO = pathlib.Path(sys.argv[1])
ROOT = pathlib.Path(sys.argv[2])
sys.path.insert(0, str(ROOT))
# Drop the editable skbuild finder so cengine.* resolves to THIS worktree.
sys.meta_path[:] = [f for f in sys.meta_path
                    if not ((type(f).__module__ or "").startswith("_editable_skbc")
                            or "skbuild" in (type(f).__module__ or ""))]

# Load the ISOLATED native extension by explicit path (NOT the installed venv binary). It must be
# loaded under its real name (PyInit__cengine_native); safe here because this clean subprocess has
# not imported the venv copy, so there is no pybind11 double-registration.
spec = importlib.util.spec_from_file_location("_cengine_native", SO)
native = importlib.util.module_from_spec(spec)
sys.modules["_cengine_native"] = native
spec.loader.exec_module(native)

# §8 stale-binary guard: the loaded module MUST be the intended isolated build.
assert str(SO) == native.__file__, f"loaded {native.__file__}, expected {SO}"

from cengine.quantity import Quantity as PyQ, QUANTITY_SCALE

assert native.QUANTITY_SCALE == QUANTITY_SCALE, "native/python scale disagree"
assert native.QUANTITY_DECIMALS == 9

NQ = native.Quantity
rng = random.Random(20261204)
MAXU = 2**63 - 1
MINU = -(2**63 - 1)

# units round-trip + from_shares + is_integral/sign
for u in [0, 1, -1, QUANTITY_SCALE, -QUANTITY_SCALE, 1_123_456_789, MAXU, MINU]:
    assert NQ.from_units(u).units == PyQ.from_units(u).units == u
    assert NQ.from_units(u).is_integral == PyQ.from_units(u).is_integral
    assert NQ.from_units(u).sign == PyQ.from_units(u).sign
for s in [0, 1, -3, 1000, -9_000_000_000]:
    assert NQ.from_shares(s).units == PyQ.from_shares(s).units

# to_string agreement
for u in [0, 1, -1, 1_500_000_000, -3_900_000_000, 1_123_456_789, MAXU, MINU]:
    assert NQ.from_units(u).to_string() == PyQ.from_units(u).to_string(), u

# arithmetic agreement + overflow agreement
for _ in range(5000):
    a = rng.randint(MINU // 2, MAXU // 2)
    b = rng.randint(MINU // 2, MAXU // 2)
    assert (NQ.from_units(a) + NQ.from_units(b)).units == (PyQ.from_units(a) + PyQ.from_units(b)).units
    assert (NQ.from_units(a) - NQ.from_units(b)).units == (PyQ.from_units(a) - PyQ.from_units(b)).units
    assert (-NQ.from_units(a)).units == (-PyQ.from_units(a)).units

# overflow: both sides REJECT (values beyond int64 raise TypeError at the pybind arg boundary;
# in-int64-range but beyond the Quantity range raise ValueError/QuantityError — both are rejections).
for bad in (MAXU + 1, MINU - 1, -(2**63)):
    try:
        NQ.from_units(bad); raise SystemExit("native accepted overflow %d" % bad)
    except (ValueError, TypeError, OverflowError):
        pass
    try:
        PyQ.from_units(bad); raise SystemExit("python accepted overflow %d" % bad)
    except ValueError:
        pass
try:
    NQ.from_units(MAXU) + NQ.from_units(1); raise SystemExit("native add overflow accepted")
except (ValueError, OverflowError):
    pass

# notional agreement (round half away from zero), deterministic + random
for u, p in [(1_500_000_000, 1_000_000), (2_500_000_000, 400), (-1_500_000_000, 1_000_000),
             (MAXU, 1_000_000), (1, 1)]:
    assert NQ.from_units(u).notional_ticks(p) == PyQ.from_units(u).notional_ticks(p), (u, p)
for _ in range(5000):
    u = rng.randint(-10**15, 10**15)
    p = rng.randint(1, 10**9)
    assert NQ.from_units(u).notional_ticks(p) == PyQ.from_units(u).notional_ticks(p), (u, p)

print("NATIVE_ROUNDTRIP_OK", native.__file__)
'''


def test_python_native_quantity_roundtrip():
    so = _isolated_so()
    if so is None:
        pytest.skip("isolated native build-m11/_cengine_native*.so not present "
                    "(run: cmake --build build-m11 --target _cengine_native)")
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    proc = subprocess.run([sys.executable, "-c", _CHILD, str(so), str(_ROOT)],
                          capture_output=True, text=True, timeout=300, env=env)
    assert proc.returncode == 0, f"native round-trip failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    assert "NATIVE_ROUNDTRIP_OK" in proc.stdout
    # Confirm the evidence line names the isolated build (not the venv binary).
    assert str(_BUILD_DIR) in proc.stdout
