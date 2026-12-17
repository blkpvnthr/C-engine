"""Durable acceptance-store fractional nanos + exact cross-restart recovery (increment 10).

The durable ``execution_acceptances`` facts gain exact nano-unit columns
(``cumulative_accepted_nanos`` / ``incremental_nanos``) via an ADDITIVE, forward-only v4
migration (no SCHEMA_VERSION bump, no checksum drift on v1-v3), so an existing account database
— including the live account02 DB — upgrades in place. Recovery
(:func:`reconstruct_projections`) and :meth:`PositionBook.reattribute_within_net` rebuild strategy
attribution in EXACT nanos (with a ``*1e9`` fallback for legacy whole-share rows), so a restart
with an open fractional position reconstructs the exact ledger rather than a floored one that would
fail the increment-9 nano containment. Whole-share behaviour is byte-identical.

Known follow-up (NOT covered here): the durable idempotency PRIMARY KEY is keyed on the
whole-share ``cumulative_accepted``; two sub-whole-multiple partial fills whose cumulative floors to
the same whole value would collide across restart. Closing that needs a PK-rebuild migration on the
live table and is deliberately out of this increment's scope.
"""
from __future__ import annotations

import duckdb

from cengine.execution_acceptance_recovery import reconstruct_projections
from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.execution_acceptance_store import DurableExecutionAcceptanceStore
from cengine.persistence.schema_migrations import MIGRATIONS, SchemaMigrationRegistry
from cengine.persistence.trading_db import TradingDatabase
from cengine.portfolio import BrokerPosition, PositionBook
from cengine.strategy_state import StrategyStateBook

ACCOUNT = "acct_frac_rec"


def _db(tmp_path):
    ident = DatabaseIdentity(account_key=ACCOUNT, brokerage_account_id="PAFRC",
                             environment="paper", owner="test:1")
    return TradingDatabase.open(AccountDatabase(root=tmp_path, expected=ident), now_ns=1)


def _store(tmp_path):
    return DurableExecutionAcceptanceStore(_db(tmp_path))


# ── store persists + restores exact nanos ───────────────────────────────────

def test_store_persists_and_reads_fractional_nanos(tmp_path):
    store = _store(tmp_path)
    store.record_accepted_fill(
        client_order_id="cf", cumulative_accepted=2, incremental_quantity=2,
        cumulative_accepted_nanos=2_500_000_000, incremental_nanos=2_500_000_000,
        symbol="XLE", strategy="turtle", side="BUY", event_ns=2, ingest_ns=2, venue_sequence=1)
    fills = store.accepted_fills()
    assert len(fills) == 1
    assert fills[0].incremental_nanos == 2_500_000_000
    assert fills[0].cumulative_accepted_nanos == 2_500_000_000
    assert fills[0].incremental_quantity == 2        # whole-share view unchanged


def test_store_whole_share_defaults_nanos_zero(tmp_path):
    store = _store(tmp_path)
    store.record_accepted_fill(
        client_order_id="cw", cumulative_accepted=3, incremental_quantity=3,
        symbol="AAPL", strategy="turtle", side="BUY", event_ns=2, ingest_ns=2)
    fills = store.accepted_fills()
    assert fills[0].incremental_nanos == 0           # legacy/whole caller -> default 0
    assert fills[0].cumulative_accepted_nanos == 0


# ── additive schema migration ───────────────────────────────────────────────

def test_ensure_schema_has_nanos_columns(tmp_path):
    db = _db(tmp_path)
    cols = {r[1] for r in db.query("PRAGMA table_info('execution_acceptances')")}
    assert {"cumulative_accepted_nanos", "incremental_nanos"} <= cols
    db.close()


def test_v4_migration_is_additive_over_existing_v3(tmp_path):
    con = duckdb.connect(str(tmp_path / "acct.duckdb"))
    # Simulate a database that was created BEFORE this increment: apply only v1..v3.
    legacy = tuple(m for m in MIGRATIONS if m.version <= 3)
    SchemaMigrationRegistry(con, migrations=legacy).apply()
    legacy_cols = {r[1] for r in con.execute("PRAGMA table_info('execution_acceptances')").fetchall()}
    assert "incremental_nanos" not in legacy_cols            # not present at v3
    # Now open with the full registry: exactly v4 is pending and applies, adding the columns.
    reg = SchemaMigrationRegistry(con)
    assert [m.version for m in reg.pending()] == [4]
    reg.apply()
    reg.validate()                                           # v1-v3 checksums still match
    cols = {r[1] for r in con.execute("PRAGMA table_info('execution_acceptances')").fetchall()}
    assert {"cumulative_accepted_nanos", "incremental_nanos"} <= cols
    con.close()


# ── reattribute_within_net exact nanos ──────────────────────────────────────

def test_reattribute_within_net_nanos_updates_ledger(tmp_path):
    book = PositionBook()
    book.replace_from_broker((BrokerPosition("XLE", 2, 1000, quantity_nanos=2_500_000_000),), (), 1)
    ok = book.reattribute_within_net(
        "XLE", {"turtle": 2}, strategy_quantities_nanos={"turtle": 2_500_000_000})
    assert ok
    assert book.quantity_nanos("XLE", "turtle") == 2_500_000_000   # exact attribution
    assert book.quantity_nanos("XLE") == 2_500_000_000             # net unchanged
    assert book.unattributed("XLE") == 0
    assert book.quantity("XLE", "turtle") == 2                     # floored int view


# ── end-to-end exact fractional recovery ────────────────────────────────────

def test_recovery_reattributes_exact_fraction(tmp_path):
    store = _store(tmp_path)
    # Two durable fills for one fractional order, distinct whole cumulative steps: 1.0 -> 2.5.
    store.record_accepted_fill(
        client_order_id="cf", cumulative_accepted=1, incremental_quantity=1,
        cumulative_accepted_nanos=1_000_000_000, incremental_nanos=1_000_000_000,
        symbol="XLE", strategy="turtle", side="BUY", event_ns=2, ingest_ns=2, venue_sequence=1)
    store.record_accepted_fill(
        client_order_id="cf", cumulative_accepted=2, incremental_quantity=1,
        cumulative_accepted_nanos=2_500_000_000, incremental_nanos=1_500_000_000,
        symbol="XLE", strategy="turtle", side="BUY", event_ns=3, ingest_ns=3, venue_sequence=2)

    book, state = PositionBook(), StrategyStateBook()
    # Broker-authoritative net on restart is the exact 2.5 shares.
    book.replace_from_broker((BrokerPosition("XLE", 2, 1000, quantity_nanos=2_500_000_000),), (), 10)
    result = reconstruct_projections(store=store, position_book=book, strategy_state=state, now_ns=20)
    assert result.reattributed_symbols == ("XLE",)
    assert book.quantity_nanos("XLE", "turtle") == 2_500_000_000   # EXACT, not floored to 2e9
    assert book.quantity_nanos("XLE") == 2_500_000_000
    assert book.unattributed("XLE") == 0
    assert state.quantity("turtle", "XLE") == 2                    # whole-share inventory (floor)


def test_recovery_backfills_legacy_wholeshare_rows(tmp_path):
    store = _store(tmp_path)
    # A row written BEFORE this increment: incremental_nanos defaulted to 0.
    store.record_accepted_fill(
        client_order_id="cw", cumulative_accepted=3, incremental_quantity=3,
        symbol="AAPL", strategy="turtle", side="BUY", event_ns=2, ingest_ns=2, venue_sequence=1)
    book, state = PositionBook(), StrategyStateBook()
    book.replace_from_broker((BrokerPosition("AAPL", 3, 100),), (), 10)
    result = reconstruct_projections(store=store, position_book=book, strategy_state=state, now_ns=20)
    assert result.reattributed_symbols == ("AAPL",)
    assert book.quantity_nanos("AAPL", "turtle") == 3_000_000_000  # *1e9 fallback from whole
    assert book.quantity("AAPL", "turtle") == 3
    assert state.quantity("turtle", "AAPL") == 3
