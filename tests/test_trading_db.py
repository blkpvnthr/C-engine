"""DuckDB canonical trading persistence (DuckDB directive §3) — schema, idempotent
transactional ingestion, account-identity stamping, integrity validation.

Per-account DuckDB database (one writer per file → no cross-process write contention).
All writes stamp the account_key; ingestion is idempotent on each table's primary key;
analytical reads go through a read path. No network; tmp_path only.
"""

from __future__ import annotations

import pytest

from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.schema import SCHEMA_VERSION, TABLES
from cengine.persistence.trading_db import (
    TradingDatabase,
    TradingSchemaVersionMismatch,
)


def _identity(account_key="acct_aaa"):
    return DatabaseIdentity(
        account_key=account_key, brokerage_account_id="PA3AAA",
        environment="paper", owner="trade2:1",
    )


def _open(tmp_path, account_key="acct_aaa"):
    adb = AccountDatabase(root=tmp_path, expected=_identity(account_key))
    return TradingDatabase.open(adb, now_ns=1000)


def test_open_creates_all_tables_and_sets_version(tmp_path):
    db = _open(tmp_path)
    info = db.integrity_check()
    assert info["schema_version"] == SCHEMA_VERSION
    assert set(info["tables"]) >= set(TABLES)
    assert len(TABLES) == 14  # the directive's 14 record types
    db.close()


def test_record_stamps_account_key_and_is_idempotent(tmp_path):
    db = _open(tmp_path)
    row = {"client_order_id": "a02-turtle-1", "symbol": "QQQ", "side": "buy",
           "order_type": "market", "tif": "day", "quantity": 10, "created_ns": 1,
           "status": "submitted"}
    assert db.record("orders", dict(row)) is True
    # same primary key -> idempotent no-op
    assert db.record("orders", dict(row)) is False
    rows = db.query("SELECT account_key, client_order_id, symbol FROM orders")
    assert len(rows) == 1
    assert rows[0][0] == "acct_aaa"  # account_key stamped
    db.close()


def test_record_rejects_foreign_account_key(tmp_path):
    db = _open(tmp_path, account_key="acct_aaa")
    with pytest.raises(ValueError):
        db.record("orders", {"account_key": "acct_bbb", "client_order_id": "x",
                             "symbol": "QQQ", "side": "buy", "order_type": "market",
                             "tif": "day", "quantity": 1, "created_ns": 1,
                             "status": "new"})
    db.close()


def test_record_many_is_transactional_and_idempotent(tmp_path):
    db = _open(tmp_path)
    rows = [{"client_order_id": "x", "event_seq": i, "ts_ns": i, "status": "s",
             "detail": ""} for i in range(5)]
    assert db.record_many("order_events", rows) == 5
    # re-ingest the same batch -> zero new rows (idempotent)
    assert db.record_many("order_events", rows) == 0
    assert db.query("SELECT COUNT(*) FROM order_events")[0][0] == 5
    db.close()


def test_all_fourteen_tables_accept_a_row(tmp_path):
    db = _open(tmp_path)
    samples = {
        "account_identity": {"brokerage_account_id": "PA3AAA", "environment": "paper",
                             "owner": "o", "created_ns": 1},
        "account_snapshots": {"as_of_ns": 1, "cash_ticks": 1, "buying_power_ticks": 2,
                              "equity_ticks": 3, "realized_pnl_ticks": 0,
                              "intraday_pnl_ticks": 0},
        "positions": {"symbol": "QQQ", "as_of_ns": 1, "quantity": 10,
                      "avg_price_ticks": 1000},
        "orders": {"client_order_id": "o1", "symbol": "QQQ", "side": "buy",
                   "order_type": "market", "tif": "day", "quantity": 1,
                   "created_ns": 1, "status": "new"},
        "order_events": {"client_order_id": "o1", "event_seq": 0, "ts_ns": 1,
                         "status": "new", "detail": ""},
        "fills": {"client_order_id": "o1", "fill_seq": 0, "ts_ns": 1, "quantity": 1,
                  "price_ticks": 1000},
        "strategy_recommendations": {"recommendation_id": "r1", "ts_ns": 1,
                                     "symbol": "QQQ", "strategy": "turtle",
                                     "side": "long", "score": 0.5, "detail": ""},
        "risk_decisions": {"decision_id": "d1", "ts_ns": 1, "client_order_id": "o1",
                           "approved": True, "reason": "", "policy_version": "v1"},
        "protective_exits": {"exit_id": "e1", "ts_ns": 1, "symbol": "QQQ",
                             "trigger": "loss", "quantity": 1, "detail": ""},
        "reconciliation_events": {"recon_id": "rc1", "ts_ns": 1, "kind": "fill",
                                  "detail": ""},
        "runtime_audit_events": {"sequence": 1, "kind": "order", "ts_ns": 1,
                                 "payload_json": "{}", "sha256": "abc"},
        "feed_transition_events": {"transition_id": "t1", "ts_ns": 1,
                                   "from_feed": "sip", "to_feed": "boats",
                                   "reason": "session", "session": "overnight"},
        "market_data_quality_events": {"event_id": "q1", "ts_ns": 1, "symbol": "QQQ",
                                       "feed": "sip", "kind": "stale", "detail": ""},
        "research_metadata": {"key": "k1", "ts_ns": 1, "value_json": "{}"},
    }
    assert set(samples) == set(TABLES)
    for table, row in samples.items():
        db.record(table, dict(row))
        assert db.query(f"SELECT COUNT(*) FROM {table}")[0][0] >= 1
    db.close()


def test_reopen_same_identity_ok(tmp_path):
    db = _open(tmp_path)
    db.record("orders", {"client_order_id": "o1", "symbol": "QQQ", "side": "buy",
                         "order_type": "market", "tif": "day", "quantity": 1,
                         "created_ns": 1, "status": "new"})
    db.close()
    db2 = _open(tmp_path)  # same identity + root
    assert db2.query("SELECT COUNT(*) FROM orders")[0][0] == 1
    db2.close()


def test_schema_version_mismatch_fails_closed(tmp_path, monkeypatch):
    db = _open(tmp_path)
    db.close()
    # tamper the stored schema version to simulate an older/newer DB
    import duckdb

    con = duckdb.connect(str(AccountDatabase(root=tmp_path, expected=_identity()).path))
    con.execute("UPDATE _trading_schema_meta SET version = 'trading-0.0.1'")
    con.close()
    with pytest.raises(TradingSchemaVersionMismatch):
        _open(tmp_path)


def test_duckdb_journal_sink_writes_audit_events(tmp_path):
    from cengine.persistence.duckdb_journal import DuckDBJournalSink

    db = _open(tmp_path)
    sink = DuckDBJournalSink(db)
    rec = {"sequence": 1, "kind": "order", "timestamp_ns": 5, "payload": {"a": 1},
           "sha256": "deadbeef"}
    sink.write(rec)
    sink.write(rec)  # idempotent on sequence
    rows = db.query("SELECT sequence, kind FROM runtime_audit_events")
    assert rows == [(1, "order")]
    sink.close()
    db.close()
