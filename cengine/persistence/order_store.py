"""Durable order-lifecycle projection + recovery (directive §5).

Convergence graft: M10's order-lifecycle recovery projection onto account2's canonical
``runtime_audit_events`` table. Projects the authoritative order-event stream
(``kind='order_event'``, payload ``{event, client_order_id, status, symbol, strategy_id}``)
into per-order current state. Read-only, additive, account-scoped, off the submit path.

On restart it answers the two §5 recovery questions:
* ``in_flight()`` — non-terminal orders whose lifecycle must be recovered.
* ``ambiguous_submissions()`` — orders that reached ``submitting`` with no confirmed
  outcome → reconcile against the broker before any retry (never blind-resend).

``status`` strings / the terminal set mirror ``order_manager`` (drift-guarded by a test).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import duckdb

TERMINAL_STATUS_VALUES = frozenset({"risk_rejected", "filled", "canceled", "rejected", "expired"})
FAILED_STATUS_VALUE = "error"
AMBIGUOUS_STATUS_VALUES = frozenset({"submitting"})


@dataclass(frozen=True, slots=True)
class OrderLifecycleState:
    client_order_id: str
    symbol: str
    strategy_id: str
    status: str
    last_event: str
    last_ns: int
    event_count: int

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUS_VALUES or self.status == FAILED_STATUS_VALUE

    @property
    def is_in_flight(self) -> bool:
        return not self.is_terminal

    @property
    def is_ambiguous(self) -> bool:
        return self.status in AMBIGUOUS_STATUS_VALUES


class ExecutionOrderStore:
    """Read-only projection of order lifecycles from the account's DuckDB journal table."""

    def __init__(self, db_path: str | Path, *, account_key: str) -> None:
        self.db_path = Path(db_path)
        self.account_key = str(account_key)

    def _order_event_rows(self) -> list[tuple]:
        if not self.db_path.exists():
            return []
        con = duckdb.connect(str(self.db_path), read_only=True)
        try:
            exists = con.execute(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_name = 'runtime_audit_events'"
            ).fetchone()
            if not exists or not exists[0]:
                return []
            return con.execute(
                "SELECT sequence, ts_ns, payload_json FROM runtime_audit_events "
                "WHERE account_key = ? AND kind = 'order_event' ORDER BY sequence",
                [self.account_key],
            ).fetchall()
        finally:
            con.close()

    def project(self) -> dict[str, OrderLifecycleState]:
        states: dict[str, OrderLifecycleState] = {}
        for _seq, ts_ns, payload_json in self._order_event_rows():
            payload = json.loads(payload_json)
            coid = str(payload.get("client_order_id", ""))
            if not coid:
                continue
            prev = states.get(coid)
            states[coid] = OrderLifecycleState(
                client_order_id=coid,
                symbol=str(payload.get("symbol", "")),
                strategy_id=str(payload.get("strategy_id", "")),
                status=str(payload.get("status", "")),
                last_event=str(payload.get("event", "")),
                last_ns=int(ts_ns or 0),
                event_count=(prev.event_count if prev else 0) + 1,
            )
        return states

    def in_flight(self) -> list[OrderLifecycleState]:
        return [s for s in self.project().values() if s.is_in_flight]

    def ambiguous_submissions(self) -> list[OrderLifecycleState]:
        return [s for s in self.project().values() if s.is_ambiguous]
