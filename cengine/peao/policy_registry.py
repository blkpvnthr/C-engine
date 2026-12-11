"""Per-account equity-conditioned policy registry (PEAO-M2/M7, directive §5/§7/§11).

Each account maintains an independently-versioned policy history, persisted durably and
atomically (temp-file + ``os.replace``) under ``<root>/peao/policies/<account_id>.json``.
Accounts are strictly isolated — a per-account file and an independent version counter — so no
account can ever read or clobber another's policy (directive §11 account isolation). A fresh
registry over the same root recovers prior state exactly (restart recovery).

This is a research/governance store only: it holds candidate and active policies: it never
submits orders and grants no financial authority. Live activation remains an M7 operator gate.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import tempfile
from pathlib import Path
from typing import List, Optional

from cengine.peao.policy import (
    EquityConditionedPolicy,
    MandatoryConstraints,
    PolicyCoefficients,
)

_SAFE_ACCOUNT = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _to_dict(policy: EquityConditionedPolicy) -> dict:
    return {
        "account_id": policy.account_id,
        "version": policy.version,
        "created_ns": policy.created_ns,
        "coefficients": dataclasses.asdict(policy.coefficients),
        "constraints": dataclasses.asdict(policy.constraints),
    }


def _from_dict(d: dict) -> EquityConditionedPolicy:
    return EquityConditionedPolicy(
        account_id=d["account_id"],
        version=d["version"],
        created_ns=d["created_ns"],
        coefficients=PolicyCoefficients(**d["coefficients"]),
        constraints=MandatoryConstraints(**d["constraints"]),
    )


class PolicyRegistry:
    """Durable, atomic, account-isolated store of versioned equity-conditioned policies."""

    def __init__(self, root: Path) -> None:
        self._base = Path(root) / "peao" / "policies"
        self._base.mkdir(parents=True, exist_ok=True)

    def _path(self, account_id: str) -> Path:
        if not _SAFE_ACCOUNT.match(account_id):
            raise ValueError(f"unsafe account_id: {account_id!r}")
        return self._base / f"{account_id}.json"

    def _load(self, account_id: str) -> List[dict]:
        path = self._path(account_id)
        if not path.exists():
            return []
        with open(path, "r") as fh:
            return json.load(fh)

    def _atomic_write(self, path: Path, rows: List[dict]) -> None:
        # Write to a temp file in the same directory, fsync, then atomically replace. No partial
        # file is ever visible at the destination, and the temp file never survives.
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump(rows, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def register(self, policy: EquityConditionedPolicy) -> EquityConditionedPolicy:
        """Append ``policy`` to its account's history with an authoritative incremented version."""
        rows = self._load(policy.account_id)
        next_version = len(rows) + 1
        stored = dataclasses.replace(policy, version=next_version)
        rows.append(_to_dict(stored))
        self._atomic_write(self._path(policy.account_id), rows)
        return stored

    def history(self, account_id: str) -> List[EquityConditionedPolicy]:
        return [_from_dict(d) for d in self._load(account_id)]

    def active(self, account_id: str) -> Optional[EquityConditionedPolicy]:
        rows = self._load(account_id)
        return _from_dict(rows[-1]) if rows else None
