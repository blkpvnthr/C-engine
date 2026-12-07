"""Last-good snapshot cache so portfolio/positions persist across market-closed hours,
transient broker/network gaps, and gateway restarts.

This is NOT fabrication: it stores the LAST BROKER-CONFIRMED value and, when a live
fetch is unavailable, serves it back marked ``stale`` with the real ``as_of`` time it
was captured — "as of 16:00, equity was $X", never "equity is $X now". Writes are
atomic (temp + os.replace) and account-scoped; a corrupt/absent file reads as None.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Optional


class SnapshotCache:
    def __init__(self, home: Path) -> None:
        self._dir = Path(home) / "state" / "gateway_cache"

    def _path(self, account: str, kind: str) -> Path:
        safe = "".join(c for c in f"{account}-{kind}" if c.isalnum() or c in "-_")
        return self._dir / f"{safe}.json"

    def write(self, account: str, kind: str, payload: Any) -> None:
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            path = self._path(account, kind)
            tmp = path.with_suffix(".json.tmp")
            record = {"as_of_ns": time.time_ns(), "account": account, "kind": kind, "payload": payload}
            with tmp.open("w", encoding="utf-8") as handle:
                json.dump(record, handle, default=str)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except OSError:
            # Caching is best-effort; never let a cache write affect the response path.
            pass

    def read(self, account: str, kind: str) -> Optional[tuple[Any, int]]:
        """Return (payload, as_of_ns) for the last stored snapshot, or None."""
        path = self._path(account, kind)
        if not path.exists():
            return None
        try:
            with path.open("r", encoding="utf-8") as handle:
                record = json.load(handle)
            return record.get("payload"), int(record.get("as_of_ns") or 0)
        except (OSError, json.JSONDecodeError, ValueError):
            return None
