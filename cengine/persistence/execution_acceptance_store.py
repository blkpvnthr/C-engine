"""Durable execution-acceptance state (M11.3-B, directive §5/§6/§7/§9).

The in-memory :class:`cengine.execution_acceptance.ExecutionAcceptanceLedger` gives
idempotent at-least-once semantics *within a process*. This store makes that state
**durable** in the canonical per-account DuckDB so the guarantee survives a crash /
restart: a replayed provider update is recognised as already-applied, strategy
attribution / inventory / cost basis are deterministically reconstructed from durable
accepted facts, incomplete projections are recoverable, and quarantine persists (and is
enforced) across restarts.

Design: **append-only, idempotent**. Every fact is inserted with
``INSERT ... ON CONFLICT DO NOTHING`` against a primary key; current state is a
``max()`` / latest-row read. There is no in-place ``UPDATE``, so recovery is a
deterministic replay of durable facts and a crash can never leave a half-written row
behind. The store is **single-account** — it is bound to one
:class:`~cengine.persistence.trading_db.TradingDatabase` (one DuckDB file per account),
which itself fail-closes on a cross-account write. It reuses that single writer; it does
not open a second database or writer.

This store NEVER stores credentials or a complete brokerage account number — the
``account_key`` is the non-secret hashed identity used everywhere else.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from cengine.persistence.trading_db import TradingDatabase

# Canonical projection identities (directive §6/§12). Each names a downstream economic
# consumer whose application of an accepted economic point is tracked for idempotent
# recovery. Broker-authoritative consumers (native risk, protective state) are
# reconstructed from the restored PositionBook and are intentionally NOT tracked here.
PROJECTION_POSITION_BOOK = "position_book"
PROJECTION_STRATEGY_STATE = "strategy_state"

_QUARANTINED = "quarantined"
_RELEASED = "released"


@dataclass(frozen=True, slots=True)
class AcceptedFillRecord:
    """One durable accepted *economic* fill fact (a row of ``execution_acceptances``)."""

    client_order_id: str
    cumulative_accepted: int
    venue_order_id: str
    symbol: str
    strategy: str
    side: str
    outcome: str
    incremental_quantity: int
    fill_price_ticks: Optional[int]
    cumulative_avg_price_ticks: Optional[int]
    event_ns: int
    ingest_ns: int
    venue_sequence: Optional[int]
    seq_scope: str
    # Exact fixed-point economic size in nano-units (M11.4, increment 10). 0 for a pre-migration /
    # whole-share row; recovery falls back to ``incremental_quantity * 1e9`` when these are 0.
    cumulative_accepted_nanos: int = 0
    incremental_nanos: int = 0


class DurableExecutionAcceptanceStore:
    """Durable, idempotent, account-scoped persistence for execution acceptance."""

    def __init__(self, db: TradingDatabase) -> None:
        self._db = db
        self._account_key = db.account_key

    @property
    def account_key(self) -> str:
        return self._account_key

    # ------------------------------------------------------------------ writes
    def record_accepted_fill(
        self,
        *,
        client_order_id: str,
        cumulative_accepted: int,
        incremental_quantity: int,
        venue_order_id: str = "",
        symbol: str = "",
        strategy: str = "",
        side: str = "",
        outcome: str = "accepted_fill",
        fill_price_ticks: Optional[int] = None,
        cumulative_avg_price_ticks: Optional[int] = None,
        event_ns: int,
        ingest_ns: int,
        venue_sequence: Optional[int] = None,
        seq_scope: str = "order",
        cumulative_accepted_nanos: int = 0,
        incremental_nanos: int = 0,
    ) -> bool:
        """Durably record one accepted economic fill (idempotent on
        ``(account_key, client_order_id, cumulative_accepted)``). Returns True iff the row
        was newly inserted (False on an idempotent replay). Also advances the per-order
        replay watermark when a ``venue_sequence`` is present."""
        inserted = self._db.record(
            "execution_acceptances",
            {
                "client_order_id": client_order_id,
                "cumulative_accepted": int(cumulative_accepted),
                "venue_order_id": venue_order_id or "",
                "symbol": symbol or "",
                "strategy": strategy or "",
                "side": side or "",
                "outcome": outcome,
                "incremental_quantity": int(incremental_quantity),
                "fill_price_ticks": None if fill_price_ticks is None else int(fill_price_ticks),
                "cumulative_avg_price_ticks": (
                    None if cumulative_avg_price_ticks is None
                    else int(cumulative_avg_price_ticks)),
                "event_ns": int(event_ns),
                "ingest_ns": int(ingest_ns),
                "venue_sequence": None if venue_sequence is None else int(venue_sequence),
                "seq_scope": seq_scope,
                "cumulative_accepted_nanos": int(cumulative_accepted_nanos),
                "incremental_nanos": int(incremental_nanos),
            },
        )
        if venue_sequence is not None:
            self.record_watermark(
                scope_kind=seq_scope, scope_id=client_order_id,
                venue_sequence=int(venue_sequence), updated_ns=int(ingest_ns))
        return inserted

    def record_watermark(
        self, *, scope_kind: str, scope_id: str, venue_sequence: int, updated_ns: int
    ) -> None:
        """Advance a SCOPED replay watermark (append-only). The provider sequence orders
        per-order, so the canonical scope is ``('order', client_order_id)`` — an account
        maximum is deliberately not treated as a universal replay cursor."""
        self._db.record(
            "execution_recovery_watermarks",
            {
                "scope_kind": scope_kind,
                "scope_id": scope_id,
                "venue_sequence": int(venue_sequence),
                "updated_ns": int(updated_ns),
            },
        )

    def quarantine(self, *, scope: str, reason: str, ts_ns: int) -> None:
        """Append a ``quarantined`` event for ``scope`` (e.g. ``'symbol:DIA'``,
        ``'order:c1'``, ``'account'``). The latest event for a scope is its live state."""
        self._append_quarantine_event(scope=scope, state=_QUARANTINED, reason=reason, ts_ns=ts_ns)

    def release_quarantine(self, *, scope: str, reason: str, ts_ns: int) -> None:
        """Append a ``released`` event for ``scope``. Release requires an explicit,
        authoritative-reconciliation reason (directive §9): network reconnection alone must
        not clear accounting quarantine, so callers pass a reconciliation-derived reason."""
        self._append_quarantine_event(scope=scope, state=_RELEASED, reason=reason, ts_ns=ts_ns)

    def _append_quarantine_event(self, *, scope: str, state: str, reason: str, ts_ns: int) -> None:
        rows = self._db.query(
            "SELECT COALESCE(MAX(event_seq), -1) FROM execution_quarantine "
            "WHERE account_key = ? AND scope = ?",
            [self._account_key, scope],
        )
        next_seq = int(rows[0][0]) + 1 if rows else 0
        self._db.record(
            "execution_quarantine",
            {
                "scope": scope,
                "event_seq": next_seq,
                "state": state,
                "reason": reason,
                "ts_ns": int(ts_ns),
            },
        )

    def mark_projection_applied(
        self, *, projection: str, client_order_id: str, cumulative_accepted: int, applied_ns: int
    ) -> bool:
        """Record that ``projection`` applied the accepted economic point
        ``(client_order_id, cumulative_accepted)``. Idempotent; True iff newly recorded."""
        return self._db.record(
            "execution_projection_state",
            {
                "projection": projection,
                "client_order_id": client_order_id,
                "cumulative_accepted": int(cumulative_accepted),
                "applied_ns": int(applied_ns),
            },
        )

    # ------------------------------------------------------------------ reads
    def accepted_cumulative(self, client_order_id: str) -> int:
        """The highest accepted cumulative quantity durably recorded for an order (0 if none)."""
        rows = self._db.query(
            "SELECT COALESCE(MAX(cumulative_accepted), 0) FROM execution_acceptances "
            "WHERE account_key = ? AND client_order_id = ?",
            [self._account_key, client_order_id],
        )
        return int(rows[0][0]) if rows else 0

    def already_applied(self, client_order_id: str, cumulative: int) -> bool:
        """True iff an accepted cumulative >= ``cumulative`` is already durable for the order —
        the idempotent-recovery predicate: a replayed update must not be re-applied."""
        rows = self._db.query(
            "SELECT 1 FROM execution_acceptances WHERE account_key = ? AND client_order_id = ? "
            "AND cumulative_accepted >= ? LIMIT 1",
            [self._account_key, client_order_id, int(cumulative)],
        )
        return bool(rows)

    def watermark(self, *, scope_kind: str, scope_id: str) -> int:
        rows = self._db.query(
            "SELECT COALESCE(MAX(venue_sequence), 0) FROM execution_recovery_watermarks "
            "WHERE account_key = ? AND scope_kind = ? AND scope_id = ?",
            [self._account_key, scope_kind, scope_id],
        )
        return int(rows[0][0]) if rows else 0

    def is_quarantined(self, scope: str) -> bool:
        """True iff the latest quarantine event for ``scope`` is ``quarantined``."""
        rows = self._db.query(
            "SELECT state FROM execution_quarantine WHERE account_key = ? AND scope = ? "
            "ORDER BY event_seq DESC LIMIT 1",
            [self._account_key, scope],
        )
        return bool(rows) and rows[0][0] == _QUARANTINED

    def quarantined_scopes(self) -> set[str]:
        """All scopes whose latest event is ``quarantined`` (for startup enforcement seeding)."""
        rows = self._db.query(
            "SELECT scope, state FROM execution_quarantine q "
            "WHERE account_key = ? AND event_seq = ("
            "  SELECT MAX(event_seq) FROM execution_quarantine q2 "
            "  WHERE q2.account_key = q.account_key AND q2.scope = q.scope)",
            [self._account_key],
        )
        return {scope for scope, state in rows if state == _QUARANTINED}

    def projection_applied(
        self, *, projection: str, client_order_id: str, cumulative_accepted: int
    ) -> bool:
        rows = self._db.query(
            "SELECT 1 FROM execution_projection_state WHERE account_key = ? AND projection = ? "
            "AND client_order_id = ? AND cumulative_accepted = ? LIMIT 1",
            [self._account_key, projection, client_order_id, int(cumulative_accepted)],
        )
        return bool(rows)

    def accepted_fills(self) -> list[AcceptedFillRecord]:
        """All durable accepted fills in authoritative apply order (event_ns, then cumulative).
        Replaying these deterministically reconstructs attribution / inventory / cost basis."""
        rows = self._db.query(
            "SELECT client_order_id, cumulative_accepted, venue_order_id, symbol, strategy, side, "
            "outcome, incremental_quantity, fill_price_ticks, cumulative_avg_price_ticks, "
            "event_ns, ingest_ns, venue_sequence, seq_scope, "
            "COALESCE(cumulative_accepted_nanos, 0), COALESCE(incremental_nanos, 0) "
            "FROM execution_acceptances WHERE account_key = ? "
            "ORDER BY event_ns, client_order_id, cumulative_accepted",
            [self._account_key],
        )
        return [AcceptedFillRecord(*row) for row in rows]

    def incomplete_projections(
        self, projections: Sequence[str]
    ) -> list[tuple[str, AcceptedFillRecord]]:
        """Accepted economic points whose projection row is missing — incomplete work to
        recover after a crash. Returns ``(projection, fill)`` pairs for each missing
        ``projection`` in order."""
        missing: list[tuple[str, AcceptedFillRecord]] = []
        fills = self.accepted_fills()
        for projection in projections:
            for fill in fills:
                if not self.projection_applied(
                    projection=projection, client_order_id=fill.client_order_id,
                    cumulative_accepted=fill.cumulative_accepted):
                    missing.append((projection, fill))
        return missing
