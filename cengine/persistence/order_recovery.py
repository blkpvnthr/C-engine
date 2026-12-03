"""Restart order-lifecycle recovery over the account's DuckDB (Stage 5 / convergence §8).

Projects the persisted order + order-event stream into each order's current state so a
restarted runtime can recover safely:
  * ``in_flight()``        — non-terminal orders that must be recovered/monitored.
  * ``ambiguous_submissions()`` — orders stuck at ``submitting`` (the cross-API gap): the
    broker may or may not have the order, so they MUST be reconciled against the brokerage
    before any replacement submission — never blindly re-sent.
  * ``is_known()``         — a dedup guard so a known client_order_id is never re-submitted.

Read-only and account-scoped (one account's DuckDB). Terminal statuses are sourced from the
authoritative ``order_manager.TERMINAL_STATUSES`` with a drift-guard test.
"""

from __future__ import annotations

from order_manager import TERMINAL_STATUSES, OrderStatus

TERMINAL_STATUS_VALUES = frozenset(s.value for s in TERMINAL_STATUSES)
AMBIGUOUS_STATUS_VALUE = OrderStatus.SUBMITTING.value


class ExecutionRecoveryStore:
    def __init__(self, db) -> None:
        self._db = db

    def latest_statuses(self) -> dict[str, str]:
        """client_order_id -> latest known status (order_events wins over orders.status)."""
        out: dict[str, str] = {}
        for cid, status in self._db.query("SELECT client_order_id, status FROM orders"):
            out[cid] = status
        # order_events ascending by event_seq -> last row per cid is the latest status.
        rows = self._db.query(
            "SELECT client_order_id, status FROM order_events ORDER BY client_order_id, event_seq"
        )
        for cid, status in rows:
            out[cid] = status
        return out

    def in_flight(self) -> list[str]:
        """Non-terminal client_order_ids (must be recovered on restart)."""
        return sorted(
            cid for cid, status in self.latest_statuses().items()
            if status not in TERMINAL_STATUS_VALUES
        )

    def ambiguous_submissions(self) -> list[str]:
        """Orders stuck at 'submitting' — reconcile vs broker before any replacement."""
        return sorted(
            cid for cid, status in self.latest_statuses().items()
            if status == AMBIGUOUS_STATUS_VALUE
        )

    def is_known(self, client_order_id: str) -> bool:
        """True iff this client_order_id is already persisted (dedup/no-resubmit guard)."""
        rows = self._db.query(
            "SELECT 1 FROM orders WHERE client_order_id = ? LIMIT 1", [client_order_id]
        )
        if rows:
            return True
        rows = self._db.query(
            "SELECT 1 FROM order_events WHERE client_order_id = ? LIMIT 1", [client_order_id]
        )
        return bool(rows)
