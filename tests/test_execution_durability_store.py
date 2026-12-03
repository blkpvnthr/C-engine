"""M11.3-B — durable execution-acceptance store (directive §5/§6/§9/§15).

Exercises the REAL per-account DuckDB (`TradingDatabase`) with isolated `tmp_path`
databases: schema presence, idempotent accepted-fill facts, scoped replay watermark,
quarantine event log + enforcement read, projection-completion tracking, deterministic
reconstruction ordering, account-scoped isolation, and additive forward migration from a
schema that predates the execution-durability tables.
"""

from __future__ import annotations

import duckdb

from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.execution_acceptance_store import (
    PROJECTION_POSITION_BOOK,
    PROJECTION_STRATEGY_STATE,
    DurableExecutionAcceptanceStore,
)
from cengine.persistence.schema import (
    EXECUTION_DURABILITY_TABLES,
    SCHEMA_META_DDL,
    SCHEMA_META_TABLE,
    SCHEMA_VERSION,
    TABLES,
)
from cengine.persistence.schema_migrations import MIGRATIONS, SchemaMigrationRegistry
from cengine.persistence.trading_db import TradingDatabase


def _identity(account_key="acct_aaa", brokerage="PA3AAA"):
    return DatabaseIdentity(
        account_key=account_key, brokerage_account_id=brokerage,
        environment="paper", owner="trade2:1",
    )


def _open(tmp_path, account_key="acct_aaa", brokerage="PA3AAA"):
    adb = AccountDatabase(root=tmp_path, expected=_identity(account_key, brokerage))
    return TradingDatabase.open(adb, now_ns=1000)


def _store(tmp_path, account_key="acct_aaa", brokerage="PA3AAA"):
    return DurableExecutionAcceptanceStore(_open(tmp_path, account_key, brokerage))


# --- schema presence + stamping --------------------------------------------
def test_durability_tables_created_and_writable(tmp_path):
    db = _open(tmp_path)
    info = db.integrity_check()
    assert set(info["tables"]) >= set(EXECUTION_DURABILITY_TABLES)
    assert set(info["counts"]) >= set(EXECUTION_DURABILITY_TABLES)
    db.close()


# --- accepted-fill facts + idempotency -------------------------------------
def test_accepted_fill_idempotent_and_cumulative(tmp_path):
    store = _store(tmp_path)
    first = store.record_accepted_fill(
        client_order_id="c1", cumulative_accepted=3, incremental_quantity=3,
        symbol="AAPL", strategy="turtle", side="BUY", fill_price_ticks=100,
        cumulative_avg_price_ticks=100, event_ns=2, ingest_ns=5, venue_sequence=1)
    assert first is True
    # Exact replay of the same cumulative does not double-insert.
    replay = store.record_accepted_fill(
        client_order_id="c1", cumulative_accepted=3, incremental_quantity=3,
        symbol="AAPL", strategy="turtle", side="BUY", fill_price_ticks=100,
        cumulative_avg_price_ticks=100, event_ns=2, ingest_ns=9, venue_sequence=1)
    assert replay is False
    assert store.accepted_cumulative("c1") == 3
    assert store.already_applied("c1", 3) is True
    assert store.already_applied("c1", 4) is False


def test_scoped_watermark_is_per_order(tmp_path):
    store = _store(tmp_path)
    store.record_accepted_fill(
        client_order_id="c1", cumulative_accepted=1, incremental_quantity=1,
        event_ns=2, ingest_ns=5, venue_sequence=7)
    store.record_accepted_fill(
        client_order_id="c2", cumulative_accepted=1, incremental_quantity=1,
        event_ns=3, ingest_ns=6, venue_sequence=2)
    # Watermarks are scoped per ORDER, not a single account maximum.
    assert store.watermark(scope_kind="order", scope_id="c1") == 7
    assert store.watermark(scope_kind="order", scope_id="c2") == 2
    assert store.watermark(scope_kind="order", scope_id="unknown") == 0


# --- quarantine event log + current-state read -----------------------------
def test_quarantine_latest_event_wins(tmp_path):
    store = _store(tmp_path)
    assert store.is_quarantined("symbol:DIA") is False
    store.quarantine(scope="symbol:DIA", reason="cumulative regression", ts_ns=10)
    assert store.is_quarantined("symbol:DIA") is True
    assert store.quarantined_scopes() == {"symbol:DIA"}
    # Release requires an explicit reconciliation reason; latest event wins.
    store.release_quarantine(scope="symbol:DIA", reason="authoritative reconcile", ts_ns=20)
    assert store.is_quarantined("symbol:DIA") is False
    assert store.quarantined_scopes() == set()


# --- projection-completion tracking (recovery) -----------------------------
def test_projection_completion_and_incomplete_detection(tmp_path):
    store = _store(tmp_path)
    store.record_accepted_fill(
        client_order_id="c1", cumulative_accepted=3, incremental_quantity=3,
        symbol="AAPL", strategy="turtle", side="BUY", fill_price_ticks=100,
        cumulative_avg_price_ticks=100, event_ns=2, ingest_ns=5, venue_sequence=1)
    projections = (PROJECTION_POSITION_BOOK, PROJECTION_STRATEGY_STATE)
    # Nothing applied yet -> both projections are incomplete.
    missing = store.incomplete_projections(projections)
    assert {p for p, _ in missing} == set(projections)
    # Apply the position-book projection only.
    assert store.mark_projection_applied(
        projection=PROJECTION_POSITION_BOOK, client_order_id="c1",
        cumulative_accepted=3, applied_ns=6) is True
    assert store.projection_applied(
        projection=PROJECTION_POSITION_BOOK, client_order_id="c1", cumulative_accepted=3) is True
    # Idempotent re-mark.
    assert store.mark_projection_applied(
        projection=PROJECTION_POSITION_BOOK, client_order_id="c1",
        cumulative_accepted=3, applied_ns=9) is False
    # Only strategy_state remains incomplete.
    missing2 = store.incomplete_projections(projections)
    assert [p for p, _ in missing2] == [PROJECTION_STRATEGY_STATE]


# --- deterministic reconstruction ordering ---------------------------------
def test_accepted_fills_reconstruction_order(tmp_path):
    store = _store(tmp_path)
    store.record_accepted_fill(
        client_order_id="c1", cumulative_accepted=2, incremental_quantity=1,
        symbol="AAPL", strategy="turtle", side="BUY", event_ns=5, ingest_ns=5)
    store.record_accepted_fill(
        client_order_id="c1", cumulative_accepted=1, incremental_quantity=1,
        symbol="AAPL", strategy="turtle", side="BUY", event_ns=3, ingest_ns=3)
    fills = store.accepted_fills()
    # Ordered by event_ns -> the earlier partial comes first (deterministic replay).
    assert [f.cumulative_accepted for f in fills] == [1, 2]
    assert [f.incremental_quantity for f in fills] == [1, 1]


# --- account-scoped isolation (two DBs) ------------------------------------
def test_account_scoped_isolation(tmp_path):
    a = _store(tmp_path / "a", account_key="acct_a", brokerage="PAAAA")
    b = _store(tmp_path / "b", account_key="acct_b", brokerage="PBBBB")
    a.record_accepted_fill(
        client_order_id="c1", cumulative_accepted=3, incremental_quantity=3,
        symbol="AAPL", strategy="turtle", side="BUY", event_ns=2, ingest_ns=5, venue_sequence=1)
    # Same client_order_id in a different account's DB is independent.
    assert a.already_applied("c1", 3) is True
    assert b.already_applied("c1", 3) is False
    assert b.accepted_cumulative("c1") == 0


# --- §15 additive forward migration from a pre-durability schema -----------
def test_forward_migration_adds_tables_to_legacy_db(tmp_path):
    """A database created with ONLY the canonical 14 tables (the M10/M11.3 era) gains the
    execution-durability tables on open, with existing data preserved."""
    adb = AccountDatabase(root=tmp_path, expected=_identity())
    path = adb.path
    path.parent.mkdir(parents=True, exist_ok=True)
    # Hand-build a "legacy" DB: meta + the 14 canonical tables only, same SCHEMA_VERSION.
    con = duckdb.connect(str(path))
    con.execute(SCHEMA_META_DDL)
    for ddl in TABLES.values():
        con.execute(ddl)
    con.execute(
        f"INSERT INTO {SCHEMA_META_TABLE} (version, account_key, created_ns) VALUES (?,?,?)",
        [SCHEMA_VERSION, "acct_aaa", 1])
    con.execute(
        "INSERT INTO account_identity "
        "(account_key, brokerage_account_id, environment, owner, created_ns) VALUES (?,?,?,?,?)",
        ["acct_aaa", "PA3AAA", "paper", "trade2:1", 1])
    con.execute(
        "INSERT INTO fills (account_key, client_order_id, fill_seq, ts_ns, quantity, price_ticks) "
        "VALUES (?,?,?,?,?,?)", ["acct_aaa", "legacy", 0, 1, 5, 100])
    con.close()
    # Opening with current code must forward-migrate (additive) without a version bump.
    db = TradingDatabase.open(adb, now_ns=2000)
    info = db.integrity_check()
    assert set(info["tables"]) >= set(EXECUTION_DURABILITY_TABLES)
    assert info["schema_version"] == SCHEMA_VERSION
    # Pre-existing data preserved.
    assert db.query("SELECT quantity FROM fills WHERE client_order_id = 'legacy'")[0][0] == 5
    # New tables are writable through the single writer.
    store = DurableExecutionAcceptanceStore(db)
    assert store.record_accepted_fill(
        client_order_id="c1", cumulative_accepted=1, incremental_quantity=1,
        event_ns=2, ingest_ns=3, venue_sequence=1) is True
    db.close()


# --- registry migration carries v3 and validates without drift -------------
def test_migration_registry_applies_v3(tmp_path):
    adb = AccountDatabase(root=tmp_path, expected=_identity())
    adb.path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(adb.path))
    reg = SchemaMigrationRegistry(con, migrations=MIGRATIONS)
    applied = reg.apply()
    assert 3 in applied  # the execution-durability migration ran
    reg.validate()  # no checksum drift across v1/v2/v3
    tables = {
        r[0] for r in con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='main'"
        ).fetchall()
    }
    assert set(EXECUTION_DURABILITY_TABLES) <= tables
    con.close()
