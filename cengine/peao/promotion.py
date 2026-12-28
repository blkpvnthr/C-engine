"""PEAO per-account promotion / rollback controller (PEAO-M7, directive §10).

Ties the M2 :class:`~cengine.peao.policy_registry.PolicyRegistry` to the lifecycle state machine
with per-account, durable stage tracking. A registered policy starts at ``CANDIDATE``; it is
advanced through the whitelisted graph; ``ACTIVE`` requires explicit operator approval; rollback
is always legal and records its reason. Accounts are isolated (per-account stage file) and the
state survives restart.

Durable, atomic (temp-file + ``os.replace``), governance-only — no orders, no financial authority.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from cengine.peao.lifecycle import PolicyStage, check_transition
from cengine.peao.policy_registry import PolicyRegistry, _SAFE_ACCOUNT


class PolicyLifecycleController:
    """Advance/roll back each account's active policy through the lifecycle, durably."""

    def __init__(self, registry: PolicyRegistry, root: Path) -> None:
        self._registry = registry
        self._base = Path(root) / "peao" / "lifecycle"
        self._base.mkdir(parents=True, exist_ok=True)

    def _path(self, account_id: str) -> Path:
        if not _SAFE_ACCOUNT.match(account_id):
            raise ValueError(f"unsafe account_id: {account_id!r}")
        return self._base / f"{account_id}.stage.json"

    def _load(self, account_id: str) -> Optional[Dict]:
        path = self._path(account_id)
        if not path.exists():
            return None
        with open(path, "r") as fh:
            return json.load(fh)

    def _atomic_write(self, path: Path, data: Dict) -> None:
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump(data, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def current_stage(self, account_id: str) -> Optional[PolicyStage]:
        """Current stage; ``CANDIDATE`` for a registered-but-untracked policy, else ``None``."""
        state = self._load(account_id)
        if state is not None:
            return PolicyStage(state["current"])
        if self._registry.active(account_id) is not None:
            return PolicyStage.CANDIDATE
        return None

    def log(self, account_id: str) -> List[Dict]:
        state = self._load(account_id)
        return state["log"] if state else []

    def _transition(self, account_id: str, to: PolicyStage, *, approved: bool, reason: str) -> None:
        frm = self.current_stage(account_id)
        if frm is None:
            raise ValueError(f"no registered policy for {account_id!r}")
        check_transition(frm, to, approved=approved)  # raises on illegal / unapproved-live
        state = self._load(account_id) or {"current": frm.value, "log": []}
        state["current"] = to.value
        state["log"].append({"from": frm.value, "to": to.value, "approved": approved,
                             "reason": reason})
        self._atomic_write(self._path(account_id), state)

    def advance(self, account_id: str, to: PolicyStage, *, approved: bool = False) -> None:
        """Advance to ``to`` across a legal edge (``ACTIVE`` requires ``approved=True``)."""
        self._transition(account_id, to, approved=approved, reason=f"advance:{to.value}")

    def rollback(self, account_id: str, reason: str) -> None:
        """Roll back to ``ROLLED_BACK`` — always legal from any non-terminal stage."""
        self._transition(account_id, PolicyStage.ROLLED_BACK, approved=False,
                         reason=f"rollback:{reason}")
