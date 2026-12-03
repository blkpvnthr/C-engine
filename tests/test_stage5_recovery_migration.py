"""Stage 5 completion — order-lifecycle recovery + MongoDB->DuckDB migration (§8/§10)."""

from __future__ import annotations

from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.migration import map_collection, migrate_mongo_to_duckdb
from cengine.persistence.order_recovery import (
    TERMINAL_STATUS_VALUES,
    ExecutionRecoveryStore,
)
from cengine.persistence.trading_db import TradingDatabase


def _db(tmp_path, key="acct_aaa"):
    adb = AccountDatabase(root=tmp_path, expected=DatabaseIdentity(
        account_key=key, brokerage_account_id="PA3AAA", environment="paper", owner="o"))
    return TradingDatabase.open(adb, now_ns=1)


# ---------------------------------------------------------------- recovery
def test_terminal_status_values_match_order_manager():
    from order_manager import TERMINAL_STATUSES
    assert TERMINAL_STATUS_VALUES == frozenset(s.value for s in TERMINAL_STATUSES)


def _order(db, cid, status):
    db.record("orders", {"client_order_id": cid, "symbol": "QQQ", "side": "buy",
                         "order_type": "limit", "tif": "day", "quantity": 1,
                         "created_ns": 1, "status": status})


def test_in_flight_and_ambiguous_and_known(tmp_path):
    db = _db(tmp_path)
    _order(db, "done", "filled")          # terminal
    _order(db, "open", "accepted")        # non-terminal -> in_flight
    _order(db, "stuck", "submitting")     # ambiguous
    # a later order_event supersedes orders.status
    _order(db, "flipped", "submitting")
    db.record("order_events", {"client_order_id": "flipped", "event_seq": 1, "ts_ns": 2,
                               "status": "filled", "detail": ""})
    rec = ExecutionRecoveryStore(db)
    assert "open" in rec.in_flight() and "stuck" in rec.in_flight()
    assert "done" not in rec.in_flight()
    assert "flipped" not in rec.in_flight()   # event flipped it to terminal
    assert rec.ambiguous_submissions() == ["stuck"]
    assert rec.is_known("open") is True
    assert rec.is_known("never") is False
    db.close()


# ---------------------------------------------------------------- migration
class _FakeMongo:
    def __init__(self, data):
        self._data = data

    def collection_names(self):
        return list(self._data)

    def find(self, collection):
        return list(self._data.get(collection, []))


def test_map_collection():
    assert map_collection("journal_20261202") == "runtime_audit_events"
    assert map_collection("orders") == "orders"
    assert map_collection("mystery") is None


def test_migration_dry_run_counts_without_writing(tmp_path):
    db = _db(tmp_path)
    src = _FakeMongo({
        "journal_20261202": [
            {"sequence": 1, "kind": "order", "timestamp_ns": 5, "payload": {"a": 1},
             "sha256": "x"},
            {"sequence": 2, "kind": "fill", "timestamp_ns": 6, "payload": {"b": 2},
             "sha256": "y"},
        ],
        "mystery": [{"foo": 1}],
    })
    m = migrate_mongo_to_duckdb(source=src, db=db, account_key="acct_aaa", dry_run=True)
    assert m.dry_run is True
    assert m.source_counts["journal_20261202"] == 2
    assert m.mapping["journal_20261202"] == "runtime_audit_events"
    assert "mystery" in m.unmapped_collections
    # nothing written in dry-run
    assert db.query("SELECT COUNT(*) FROM runtime_audit_events")[0][0] == 0
    db.close()


def test_migration_writes_dedups_and_rejects_foreign(tmp_path):
    db = _db(tmp_path, key="acct_aaa")
    src = _FakeMongo({
        "journal_20261202": [
            {"sequence": 1, "kind": "order", "timestamp_ns": 5, "payload": {}, "sha256": "x"},
            {"sequence": 1, "kind": "order", "timestamp_ns": 5, "payload": {}, "sha256": "x"},
            {"sequence": 2, "kind": "fill", "timestamp_ns": 6, "payload": {}, "sha256": "y",
             "account_key": "acct_bbb"},  # foreign -> rejected
        ],
    })
    m = migrate_mongo_to_duckdb(source=src, db=db, account_key="acct_aaa", dry_run=False)
    assert m.migrated_counts["runtime_audit_events"] == 1  # seq 1 once
    assert m.duplicates_skipped == 1                        # the repeated seq 1
    assert m.rejected_foreign == 1                          # acct_bbb doc
    assert db.query("SELECT COUNT(*) FROM runtime_audit_events")[0][0] == 1
    # restartable: a second run migrates nothing new
    m2 = migrate_mongo_to_duckdb(source=src, db=db, account_key="acct_aaa", dry_run=False)
    assert m2.migrated_counts.get("runtime_audit_events", 0) == 0
    db.close()


def test_migration_rejects_wrong_target_account(tmp_path):
    db = _db(tmp_path, key="acct_aaa")
    m = migrate_mongo_to_duckdb(source=_FakeMongo({}), db=db, account_key="acct_bbb",
                                dry_run=True)
    assert m.ok is False and m.issues
    db.close()
