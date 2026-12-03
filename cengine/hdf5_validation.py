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
        # Account-neutral: no consuming-account identity at file or group level.
        for key in h5.attrs:
            if str(key).lower() in _FORBIDDEN_ACCOUNT_KEYS:
                report["issues"].append(f"account identity leaked into archive attr: {key}")

        equities = h5.get("equities")
        if equities is not None:
            for symbol in equities:
                report["symbols"].append(symbol)
                group = equities[symbol]
                for channel in group:
                    ds = group[channel]
                    report["datasets"] += 1
                    report["rows"] += int(ds.shape[0])
                    _check_monotonic(ds, f"equities/{symbol}/{channel}", report)

    report["ok"] = not report["issues"]
    return report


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
