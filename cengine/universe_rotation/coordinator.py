"""Engine-side universe-rotation coordinator — a periodic task (every ~5 min) that re-ranks the
fundamentally-qualified pool by intraday PnL%+volume and republishes universe.txt.

Design properties:
  * SINGLE-WRITER: only the designated account rotates/writes; a non-writer coordinator is inert.
  * two-tier: the slow fundamental screen (qualify) is cached with a TTL (fundamentals move
    quarterly); only the fast intraday re-rank runs every cycle.
  * fail-safe: any provider/screen error is isolated — the last good universe is kept and never a
    short/empty file (``write_canonical_universe`` is itself fail-closed).
  * write-on-change: universe.txt is only rewritten when the computed set actually changes.
  * non-blocking: ``run`` executes the (blocking, network-bound) rotate in a thread executor so the
    engine event loop is never stalled.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Callable, Optional, Sequence

from cengine.universe_rotation.screener import (
    FundamentalsProvider,
    RankWeights,
    ScreenCriteria,
    build_universe,
    qualify,
    rank_and_select,
)


class UniverseRotationCoordinator:
    def __init__(
        self,
        *,
        provider: FundamentalsProvider,
        candidate_source: Callable[[], Sequence[str]],
        anchors: Sequence[str],
        write_fn: Callable[[Sequence[str]], list[str]],
        is_writer: bool,
        criteria: Optional[ScreenCriteria] = None,
        weights: Optional[RankWeights] = None,
        n: int = 25,
        max_total: int = 30,
        interval_s: float = 300.0,
        fundamentals_ttl_s: float = 21_600.0,  # 6h — fundamentals move quarterly
        now_fn: Callable[[], float] = time.monotonic,
        log_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._provider = provider
        self._candidate_source = candidate_source
        self._anchors = list(anchors)
        self._write = write_fn
        self.is_writer = bool(is_writer)
        self.criteria = criteria or ScreenCriteria()
        self.weights = weights or RankWeights()
        self.n = int(n)
        self.max_total = int(max_total)
        self.interval_s = float(interval_s)
        self.fundamentals_ttl_s = float(fundamentals_ttl_s)
        self._now = now_fn
        self._log = log_fn or (lambda _m: None)
        self._qualified: list[str] = []
        self._qualified_at: Optional[float] = None
        self._last_universe: Optional[list[str]] = None

    # --------------------------------------------------------------- qualify (cached)
    def _refresh_qualified_if_stale(self) -> None:
        now = self._now()
        if self._qualified_at is not None and (now - self._qualified_at) < self.fundamentals_ttl_s:
            return
        candidates = list(self._candidate_source())
        funds = self._provider.fundamentals(candidates)
        ordered = [funds[s] for s in candidates if s in funds]
        self._qualified = qualify(ordered, self.criteria)
        self._qualified_at = now
        self._log(
            f"[universe-rotation] fundamental screen: {len(self._qualified)} of "
            f"{len(candidates)} candidates qualified"
        )

    # --------------------------------------------------------------- one cycle
    def rotate_once(self) -> Optional[list[str]]:
        """Run one rotation. Returns the current universe (new or unchanged), or None if this
        coordinator is not the writer. Never raises."""
        if not self.is_writer:
            return None
        try:
            self._refresh_qualified_if_stale()
            intraday = self._provider.intraday(self._qualified)
            selection = rank_and_select(
                self._qualified, intraday, self.criteria, self.weights, self.n)
            new_universe = build_universe(self._anchors, selection, max_total=self.max_total)
        except Exception as exc:  # noqa: BLE001 — a bad fetch must never crash the engine
            self._log(f"[universe-rotation] cycle error (keeping last universe): {exc}")
            return self._last_universe

        # Never publish an anchors-only universe. If the screen/intraday pass yields no stocks this
        # cycle — a transient fetch failure, a broad downturn, or the first run before data is warm —
        # keep whatever universe.txt already holds rather than overwriting it with watch-only anchors
        # (which would stop the live account entering anything). The writer only ever publishes a
        # universe that contains at least one ranked stock.
        if not selection:
            self._log("[universe-rotation] empty selection this cycle; keeping existing universe")
            return self._last_universe
        if new_universe == self._last_universe:
            return self._last_universe
        try:
            written = self._write(new_universe)
        except Exception as exc:  # noqa: BLE001 — writer is fail-closed; keep last on refusal
            self._log(f"[universe-rotation] write refused (keeping last): {exc}")
            return self._last_universe
        self._last_universe = list(written)
        self._log(
            f"[universe-rotation] published {len(self._last_universe)} symbols "
            f"({len(self._anchors)} anchors + {len(self._last_universe) - len(self._anchors)} ranked)"
        )
        return self._last_universe

    # --------------------------------------------------------------- loop
    async def run(self, stop: asyncio.Event) -> None:
        """Periodic rotation loop; the blocking rotate runs in a thread so the event loop is free."""
        if not self.is_writer:
            self._log("[universe-rotation] not the designated writer; coordinator inert")
            return
        self._log(
            f"[universe-rotation] active: every {self.interval_s:.0f}s, "
            f"{self.n} ranked + {len(self._anchors)} anchors (fundamentals TTL "
            f"{self.fundamentals_ttl_s / 3600:.1f}h)"
        )
        while not stop.is_set():
            try:
                await asyncio.to_thread(self.rotate_once)
            except Exception as exc:  # noqa: BLE001 — the loop must never die
                self._log(f"[universe-rotation] loop iteration error: {exc}")
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.interval_s)
            except asyncio.TimeoutError:
                pass
