"""DuckDB resource governance (directive §3 resource governance / §12).

Configurable per-connection limits (memory, threads, temp storage) applied as DuckDB
``SET`` statements, so analytical workloads on an account database cannot starve
execution-critical processing. Values are read back from ``current_setting`` so callers
validate that a limit actually took effect rather than merely that it was requested.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Optional


@dataclass(frozen=True, slots=True)
class ResourceLimits:
    memory_limit: Optional[str] = None     # e.g. "512MB" (DuckDB normalizes to MiB)
    threads: Optional[int] = None
    temp_directory: Optional[str] = None

    @staticmethod
    def from_env() -> "ResourceLimits":
        threads = os.environ.get("CENGINE_DUCKDB_THREADS")
        return ResourceLimits(
            memory_limit=os.environ.get("CENGINE_DUCKDB_MEMORY_LIMIT") or None,
            threads=int(threads) if threads and threads.strip() else None,
            temp_directory=os.environ.get("CENGINE_DUCKDB_TEMP_DIR") or None,
        )

    def is_empty(self) -> bool:
        return self.memory_limit is None and self.threads is None and self.temp_directory is None


def apply_resource_limits(con: Any, limits: ResourceLimits) -> dict[str, Any]:
    """Apply the limits to a DuckDB connection; return the effective settings read back.

    Only requested limits are applied; unset fields are left at DuckDB defaults.
    """
    applied: dict[str, Any] = {}
    if limits.memory_limit:
        con.execute(f"SET memory_limit = '{limits.memory_limit}'")
        applied["memory_limit"] = con.execute(
            "SELECT current_setting('memory_limit')"
        ).fetchone()[0]
    if limits.threads is not None:
        con.execute(f"SET threads = {int(limits.threads)}")
        applied["threads"] = con.execute("SELECT current_setting('threads')").fetchone()[0]
    if limits.temp_directory:
        safe = str(limits.temp_directory).replace("'", "''")
        con.execute(f"SET temp_directory = '{safe}'")
        applied["temp_directory"] = con.execute(
            "SELECT current_setting('temp_directory')"
        ).fetchone()[0]
    return applied
