"""HDF5 archive integrity + provenance validation (M10.7 / convergence §11).

Read-only validation of a daily HDF5 market-data archive: well-formed container, schema
version, feed/provider provenance, per-symbol timestamp monotonicity, and the account-
NEUTRAL property (market-data archives must never carry consuming-account identity —
account-specific trading records live in the per-account DuckDB, not here). HDF5 remains an
archival/replay format, not a competing operational database; this never enables archival in
the live runtime.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import h5py

from market_data.market_data_store import read_provenance

_FORBIDDEN_ACCOUNT_KEYS = frozenset(
    {"account", "account_key", "account_id", "account_number", "owner"}
)


def validate_archive(path: str | Path) -> dict[str, Any]:
    """Validate a daily HDF5 archive. Returns a report dict with ``ok`` + ``issues``."""
    path = Path(path)
    report: dict[str, Any] = {
        "path": str(path), "ok": True, "issues": [], "provenance": {},
        "symbols": [], "rows": 0, "datasets": 0,
    }

    try:
        report["provenance"] = read_provenance(path)
    except Exception as exc:  # noqa: BLE001
        report["ok"] = False
        report["issues"].append(f"read_provenance failed: {type(exc).__name__}: {exc}")
        return report

    try:
        h5 = h5py.File(path, "r")
    except Exception as exc:  # noqa: BLE001
        report["ok"] = False
        report["issues"].append(f"not a valid HDF5 file: {exc}")
        return report

    with h5:
        if "schema_version" not in h5.attrs:
            report["issues"].append("missing file attr schema_version")
        if "provider" not in h5.attrs:
            report["issues"].append("missing file attr provider")

        # Account-neutral + integrity across the WHOLE tree (file attrs + every group and
        # dataset), not just the file root — an account identity leaked onto any nested
        # object, or a non-monotonic dataset anywhere, must be caught.
        _check_attrs_account_neutral(h5, "/", report)
        symbols: set[str] = set()

        def _visit(name: str, obj) -> None:
            _check_attrs_account_neutral(obj, name, report)
            if isinstance(obj, h5py.Dataset):
                report["datasets"] += 1
                report["rows"] += int(obj.shape[0])
                _check_monotonic(obj, name, report)
                parts = name.split("/")
                # equities/<SYM>/<channel> and factors/<SYM>/observations
                if len(parts) >= 2 and parts[0] in ("equities", "factors"):
                    symbols.add(parts[1])

        h5.visititems(_visit)
        report["symbols"] = sorted(symbols)

    report["ok"] = not report["issues"]
    return report


def _check_attrs_account_neutral(obj, name: str, report: dict) -> None:
    """A market-data archive object must carry no consuming-account identity attr."""
    for key in obj.attrs:
        if str(key).lower() in _FORBIDDEN_ACCOUNT_KEYS:
            report["issues"].append(
                f"account identity leaked into archive attr {key!r} at {name}"
            )


def _check_monotonic(ds, label: str, report: dict) -> None:
    """Timestamps within a channel must be non-decreasing (append-only ordering)."""
    try:
        names = ds.dtype.names or ()
        if "timestamp_ns" not in names or ds.shape[0] <= 1:
            return
        ts = ds["timestamp_ns"][:]
        for i in range(1, len(ts)):
            if ts[i] < ts[i - 1]:
                report["issues"].append(f"{label}: non-monotonic timestamp at row {i}")
                return
    except Exception as exc:  # noqa: BLE001
        report["issues"].append(f"{label}: timestamp check failed: {exc}")


def replay_channel(path: str | Path, symbol: str, channel: str) -> list:
    """Deterministically read a channel's rows as a list of tuples (for replay checks)."""
    with h5py.File(path, "r") as h5:
        ds = h5[f"equities/{symbol}/{channel}"]
        return [tuple(row) for row in ds[:]]
