"""Convergence graft — journal integrity/conflict/gap verification over account2's
TradingDatabase (M10 improvement grafted onto the account2 architecture; directive §4).

account2's DuckDBJournalSink persists audit records idempotently but silently
(ON CONFLICT DO NOTHING) with no payload-integrity, conflict, or gap detection. This
verifying sink adds those — using account2's TradingDatabase.record (NOT a second store).
"""

from __future__ import annotations

import hashlib
import json

import pytest

from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.journal_integrity import (
    IntegrityVerifyingJournalSink,
    JournalConflictError,
    JournalGapError,
    JournalIntegrityError,
)
from cengine.persistence.trading_db import TradingDatabase


def _db(tmp_path):
    identity = DatabaseIdentity(
        account_key="PKOF", brokerage_account_id="A1", environment="paper", owner="o"
    )
    return TradingDatabase.open(AccountDatabase(root=tmp_path, expected=identity), now_ns=1)


def _record(sequence: int, kind: str, ts_ns: int, payload) -> dict:
    body = {"sequence": sequence, "kind": kind, "timestamp_ns": ts_ns, "payload": payload}
    enc = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return {**body, "sha256": hashlib.sha256(enc.encode()).hexdigest()}


def test_write_persists_into_runtime_audit_events(tmp_path):
    db = _db(tmp_path)
    sink = IntegrityVerifyingJournalSink(db)
    sink.write(_record(1, "order_event", 10, {"side": "buy"}))
    rows = db.query(
        "SELECT sequence, kind, payload_json FROM runtime_audit_events ORDER BY sequence"
    )
    db.close()
    assert len(rows) == 1 and rows[0][0] == 1 and rows[0][1] == "order_event"
    assert json.loads(rows[0][2]) == {"side": "buy"}


def test_idempotent_duplicate(tmp_path):
    db = _db(tmp_path)
    sink = IntegrityVerifyingJournalSink(db)
    rec = _record(1, "k", 10, {"x": 1})
    sink.write(rec)
    sink.write(rec)  # replay — no dup, no raise
    assert db.query("SELECT COUNT(*) FROM runtime_audit_events")[0][0] == 1
    db.close()


def test_integrity_failure_rejected(tmp_path):
    db = _db(tmp_path)
    sink = IntegrityVerifyingJournalSink(db)
    rec = _record(1, "k", 10, {"x": 1})
    rec["payload"] = {"x": 999}  # tamper -> sha mismatch
    with pytest.raises(JournalIntegrityError):
        sink.ingest(rec)
    db.close()


def test_conflicting_payload_rejected_strict_and_recorded_resilient(tmp_path):
    db = _db(tmp_path)
    sink = IntegrityVerifyingJournalSink(db)
    sink.ingest(_record(1, "k", 10, {"x": 1}))
    with pytest.raises(JournalConflictError):
        sink.ingest(_record(1, "k", 10, {"x": 2}))
    # resilient write must not crash and must record the conflict, not overwrite
    sink.write(_record(1, "k", 10, {"x": 3}))
    rows = db.query("SELECT payload_json FROM runtime_audit_events WHERE sequence = 1")
    assert json.loads(rows[0][0]) == {"x": 1}  # original retained
    assert len(sink.conflicts()) >= 1
    db.close()


def test_sequence_gap_detected(tmp_path):
    db = _db(tmp_path)
    sink = IntegrityVerifyingJournalSink(db)
    sink.ingest(_record(1, "k", 10, {}))
    with pytest.raises(JournalGapError):
        sink.ingest(_record(3, "k", 30, {}))  # sequence 2 missing
    db.close()


def test_watermark_tracks_max_sequence(tmp_path):
    db = _db(tmp_path)
    sink = IntegrityVerifyingJournalSink(db)
    sink.ingest(_record(1, "k", 10, {}))
    sink.ingest(_record(2, "k", 20, {}))
    assert sink.watermark() == 2
    db.close()


def test_close_is_noop_db_owned_by_runtime(tmp_path):
    db = _db(tmp_path)
    sink = IntegrityVerifyingJournalSink(db)
    sink.ingest(_record(1, "k", 10, {}))
    sink.close()  # must NOT close the runtime-owned db
    assert db.query("SELECT COUNT(*) FROM runtime_audit_events")[0][0] == 1
    db.close()
