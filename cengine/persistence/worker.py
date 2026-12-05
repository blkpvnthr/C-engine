"""Dedicated DuckDB persistence worker (directive §3 persistence worker / §12).

A single background thread owns writes to one account's :class:`TradingDatabase` (single
writer), draining a bounded in-memory queue. Execution-critical writes are never dropped;
analytical writes are best-effort and drop-oldest under overload (loss-accounted, never
silent). ``close()`` drains the queue, then stops the thread (graceful shutdown).

This decouples analytical/journal persistence latency from the critical path; the native
risk / protective-exit paths never depend on it. JSONL remains the authoritative journal.
"""

from __future__ import annotations

import threading
from collections import deque
from enum import Enum
from typing import Any


class WritePriority(str, Enum):
    CRITICAL = "critical"      # execution-critical: never dropped
    ANALYTICAL = "analytical"  # best-effort: drop-oldest under overload


class DuckDBPersistenceWorker:
    """Bounded, backpressure-aware single-writer persistence worker."""

    def __init__(self, db: Any, *, max_queue: int = 10_000) -> None:
        self._db = db
        self._max_queue = max(1, int(max_queue))
        self._queue: deque[tuple[str, dict]] = deque()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._processed = 0
        self._dropped = 0
        self._degraded = False

    # -- lifecycle -----------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="duckdb-persistence", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Graceful shutdown: drain the queue, then stop the thread."""
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=30.0)
            self._thread = None
        # Final synchronous drain (covers the never-started case and any residue).
        self._drain_all()

    # -- submission ----------------------------------------------------------
    def submit(self, table: str, row: dict,
               *, priority: WritePriority = WritePriority.ANALYTICAL) -> None:
        with self._lock:
            if priority is WritePriority.ANALYTICAL and len(self._queue) >= self._max_queue:
                self._queue.popleft()        # drop OLDEST analytical
                self._dropped += 1           # loss-accounted, never silent
            self._queue.append((table, row))  # critical is always enqueued (never dropped)
        self._wake.set()

    # -- draining ------------------------------------------------------------
    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(timeout=0.5)
            self._wake.clear()
            self._drain_all()
        self._drain_all()

    def _drain_all(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    return
                table, row = self._queue.popleft()
            try:
                self._db.record(table, row)
                self._processed += 1
            except Exception:  # noqa: BLE001 - persistence failure must not crash the worker
                self._degraded = True

    # -- health --------------------------------------------------------------
    def health(self) -> dict[str, Any]:
        with self._lock:
            queued = len(self._queue)
        return {
            "queued": queued,
            "processed": self._processed,
            "dropped": self._dropped,
            "running": self._thread is not None and self._thread.is_alive(),
            "degraded": self._degraded,
            "max_queue": self._max_queue,
        }
