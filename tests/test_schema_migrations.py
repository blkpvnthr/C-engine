"""M10-C — versioned schema migration registry (directive §2 persistence infrastructure).

Reuses account2's canonical ``schema.TABLES`` as migration v1 (no duplicate schema
definition) and adds deterministic, transactional, checksummed, forward-only migrations
with drift detection and unsupported-version rejection.
"""

from __future__ import annotations

import duckdb
import pytest

from cengine.persistence.schema_migrations import (
    MIGRATIONS,
    SchemaDriftError,
    SchemaMigrationRegistry,
    UnsupportedSchemaVersionError,
)


def _con(tmp_path):
    return duckdb.connect(str(tmp_path / "acct.duckdb"))


def test_fresh_db_is_version_zero(tmp_path):
    con = _con(tmp_path)
    reg = SchemaMigrationRegistry(con)
    assert reg.current_version() == 0
    assert [m.version for m in reg.pending()] == [m.version for m in MIGRATIONS]
    con.close()


def test_apply_creates_canonical_tables(tmp_path):
    con = _con(tmp_path)
    reg = SchemaMigrationRegistry(con)
    applied = reg.apply()
    assert applied == sorted(applied)
    assert reg.current_version() == max(m.version for m in MIGRATIONS)
    tables = {r[0] for r in con.execute(
        "SELECT table_name FROM information_schema.tables").fetchall()}
    # v1 = account2 canonical tables; v2 = journal conflicts aux table
    assert {"orders", "fills", "runtime_audit_events", "runtime_audit_conflicts"}.issubset(tables)
    con.close()


def test_apply_is_idempotent(tmp_path):
    con = _con(tmp_path)
    reg = SchemaMigrationRegistry(con)
    first = reg.apply()
    assert first and reg.apply() == [] and reg.pending() == []
    con.close()


def test_validate_passes_then_detects_drift(tmp_path):
    con = _con(tmp_path)
    reg = SchemaMigrationRegistry(con)
    reg.apply()
    reg.validate()
    con.execute("UPDATE schema_migrations SET checksum = 'tampered' WHERE version = 1")
    with pytest.raises(SchemaDriftError):
        reg.validate()
    con.close()


def test_validate_rejects_unsupported_future_version(tmp_path):
    con = _con(tmp_path)
    reg = SchemaMigrationRegistry(con)
    reg.apply()
    con.execute(
        "INSERT INTO schema_migrations (version, name, checksum, applied_ns, registry_version) "
        "VALUES (9999, 'future', 'x', 1, 'future')"
    )
    with pytest.raises(UnsupportedSchemaVersionError):
        reg.validate()
    con.close()


def test_persists_across_reopen(tmp_path):
    con = _con(tmp_path)
    SchemaMigrationRegistry(con).apply()
    con.close()
    con2 = _con(tmp_path)
    assert SchemaMigrationRegistry(con2).pending() == []
    con2.close()
