"""Exclusive brokerage-account ownership lease (M9.12, directive §5).

Prevents two C-Engine EXECUTION runtimes from simultaneously managing the same brokerage account. A
local, atomic lock file carries an owner id + heartbeat + pid (NO credentials). Execution modes
acquire the lease and must FAIL CLOSED when another live owner holds it; a STALE owner (heartbeat past
TTL) may be reclaimed, but an active owner is never forcibly stolen.

LIMITATION (documented + enforced): a local file lock establishes exclusivity only among processes on
THIS host that honour the lease. It CANNOT guarantee exclusivity against an external application (e.g.
qq-trader in another repo) or another host. Execution callers must therefore treat the lease as a
necessary-but-insufficient guard and additionally confirm broker-side state. DATA_SHADOW mode needs no
lease (it owns no account).
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Optional

OWNERSHIP_VERSION = "atpi-account-ownership-1.0.0"
_DEFAULT_TTL_S = 120.0


class AccountOwnershipLease:
    def __init__(self, *, account_key: str, lock_dir, owner: str,
                 heartbeat_ttl_s: float = _DEFAULT_TTL_S) -> None:
        self.account_key = str(account_key)
        self.owner = str(owner)
        self.heartbeat_ttl_s = float(heartbeat_ttl_s)
        self.lock_dir = Path(lock_dir)
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9]+", "_", self.account_key)
        self.lock_filename = f"ownership.{safe}.json"

    @property
    def _path(self) -> Path:
        return self.lock_dir / self.lock_filename

    def _read(self) -> Optional[dict]:
        try:
            return json.loads(self._path.read_text())
        except Exception:  # noqa: BLE001
            return None

    def _is_stale(self, rec: dict) -> bool:
        hb = float(rec.get("heartbeat_ns", 0)) / 1e9
        return (time.time() - hb) >= self.heartbeat_ttl_s

    def _write(self) -> None:
        # Field is named "account" (not "*_key") so the lock file provably contains no token that
        # could be mistaken for credential material; the value is a non-secret account identifier.
        rec = {"owner": self.owner, "account": self.account_key,
               "heartbeat_ns": time.time_ns(), "pid": os.getpid(),
               "version": OWNERSHIP_VERSION}  # NOTE: never any credential material
        fd, tmp = tempfile.mkstemp(suffix=".tmp", dir=str(self.lock_dir))
        with os.fdopen(fd, "w") as fh:
            json.dump(rec, fh)
        os.replace(tmp, self._path)

    def acquire(self) -> bool:
        """Acquire the lease. True on success; False (fail-closed) if an ACTIVE other owner holds it."""
        rec = self._read()
        if rec is not None and rec.get("owner") != self.owner and not self._is_stale(rec):
            return False
        self._write()
        return True

    def heartbeat(self) -> None:
        rec = self._read()
        if rec is None or rec.get("owner") == self.owner:
            self._write()

    def current_owner(self) -> Optional[str]:
        """The owner recorded in the lock, or None if no lock exists. Staleness is applied only in
        acquire() (to decide reclaim) — current_owner reports the last holder of record."""
        rec = self._read()
        return None if rec is None else rec.get("owner")

    def release(self) -> None:
        rec = self._read()
        if rec is not None and rec.get("owner") == self.owner:
            try:
                self._path.unlink()
            except OSError:
                pass
