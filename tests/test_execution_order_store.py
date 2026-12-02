"""Convergence graft — durable order-lifecycle projection + recovery (directive §5).

M10's ExecutionOrderStore ported onto account2's canonical ``runtime_audit_events`` table.
Recovers per-order state from the authoritative order-event stream: in_flight() (recover
on restart) and ambiguous_submissions() (reconcile vs broker before retry).
"""

from __future__ import annotations

import hashlib
import json

from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.journal_integrity import IntegrityVerifyingJournalSink
from cengine.persistence.order_store import TERMINAL_STATUS_VALUES, ExecutionOrderStore
from cengine.persistence.trading_db import TradingDatabase


def _record(sequence, payload):
    body = {"sequence": sequence, "kind": "order_event", "timestamp_ns": 100 + sequence,
            "payload": payload}
    enc = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return {**body, "sha256": hashlib.sha256(enc.encode()).hexdigest()}


def _event(coid, status, event="e", symbol="AAPL", strategy_id="turtle"):
    return {"event": event, "client_order_id": coid, "status": status,
            "symbol": symbol, "strategy_id": strategy_id}


def _write(tmp_path, events, account_key="PKOF"):
    identity = DatabaseIdentity(account_key=account_key, brokerage_account_id="A1",
                               environment="paper", owner="o")
    adb = AccountDatabase(root=tmp_path, expected=identity)
    db = TradingDatabase.open(adb, now_ns=1)
    sink = IntegrityVerifyingJournalSink(db)
    for i, ev in enumerate(events, start=1):
        sink.ingest(_record(i, ev))
    path = db.path
    db.close()  # release writer -> read-only projection (recovery scenario)
    return path


def test_terminal_values_match_order_manager():
    from order_manager import TERMINAL_STATUSES

    assert {s.value for s in TERMINAL_STATUSES} == set(TERMINAL_STATUS_VALUES)


def test_project_empty_when_no_database(tmp_path):
    store = ExecutionOrderStore(tmp_path / "missing.duckdb", account_key="PKOF")
    assert store.project() == {} and store.in_flight() == []


def test_project_reconstructs_latest_status(tmp_path):
    path = _write(tmp_path, [
        _event("c1", "created", "created"),
        _event("c1", "submitting", "submitting"),
        _event("c1", "submitted", "submitted"),
        _event("c1", "filled", "reconciled"),
    ])
    states = ExecutionOrderStore(path, account_key="PKOF").project()
    assert states["c1"].status == "filled" and states["c1"].event_count == 4
    assert states["c1"].is_terminal


def test_in_flight_excludes_terminal_and_error(tmp_path):
    path = _write(tmp_path, [
        _event("open1", "submitted"),
        _event("done1", "filled"),
        _event("err1", "error"),
    ])
    store = ExecutionOrderStore(path, account_key="PKOF")
    assert {s.client_order_id for s in store.in_flight()} == {"open1"}


def test_ambiguous_submissions(tmp_path):
    path = _write(tmp_path, [
        _event("amb1", "created", "created"),
        _event("amb1", "submitting", "submitting"),
        _event("ok1", "submitted"),
    ])
    amb = ExecutionOrderStore(path, account_key="PKOF").ambiguous_submissions()
    assert [s.client_order_id for s in amb] == ["amb1"]


def test_account_scoped(tmp_path):
    path = _write(tmp_path, [_event("c1", "submitted")], account_key="PKOF")
    assert ExecutionOrderStore(path, account_key="PKVB").project() == {}
    assert set(ExecutionOrderStore(path, account_key="PKOF").project()) == {"c1"}
