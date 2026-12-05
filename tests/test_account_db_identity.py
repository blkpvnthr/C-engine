"""Phase A — account-scoped DuckDB identity + manifest + fail-closed mismatch.

Covers the DuckDB persistence directive §3: each account resolves its own database
from verified account context, a database identity manifest is persisted (no
credentials), and a mismatched identity is rejected before execution is enabled —
with no fallback to another account's database.
"""

from __future__ import annotations

import re

import pytest

from cengine.persistence.account_db import (
    AccountDatabase,
    DatabaseIdentity,
    DatabaseIdentityMismatch,
    DatabaseSchemaVersionMismatch,
    resolve_account_db_path,
)


def _identity(**over) -> DatabaseIdentity:
    base = dict(
        account_key="PKOF",
        brokerage_account_id="acct-abc-123",
        environment="paper",
        owner="trade.py@host#pid42",
    )
    base.update(over)
    return DatabaseIdentity(**base)


def test_identity_roundtrips_through_manifest_dict():
    ident = _identity(created_ns=1234567890)
    restored = DatabaseIdentity.from_manifest(ident.to_manifest())
    assert restored == ident


def test_manifest_contains_no_credential_material():
    manifest = _identity(created_ns=1).to_manifest()
    assert set(manifest) == {
        "account_key", "brokerage_account_id", "environment",
        "owner", "schema_version", "created_ns",
    }
    assert not any(
        re.search(r"secret|password|token|api[_-]?key", key, re.IGNORECASE)
        for key in manifest
    )


def test_db_path_is_account_scoped_and_distinct_per_account(tmp_path):
    p1 = resolve_account_db_path(tmp_path, "PKOF")
    p2 = resolve_account_db_path(tmp_path, "PKVB")
    assert p1 != p2
    assert "PKOF" in str(p1)
    assert p1.name == "cengine.duckdb"


def test_bind_fresh_writes_identity_manifest(tmp_path):
    db = AccountDatabase(root=tmp_path, expected=_identity())
    ident = db.bind(now_ns=777)
    assert db.manifest_path.exists()
    assert ident.created_ns == 777
    persisted = DatabaseIdentity.from_manifest_path(db.manifest_path)
    assert persisted.brokerage_account_id == "acct-abc-123"


def test_bind_is_idempotent_when_identity_matches(tmp_path):
    first = AccountDatabase(root=tmp_path, expected=_identity()).bind(now_ns=100)
    # A later runtime with the same verified account context must not overwrite.
    second = AccountDatabase(root=tmp_path, expected=_identity()).bind(now_ns=200)
    assert second.created_ns == 100
    assert second.identity_tuple == first.identity_tuple


def test_bind_rejects_mismatched_brokerage_account_fail_closed(tmp_path):
    AccountDatabase(root=tmp_path, expected=_identity(brokerage_account_id="acct-A")).bind(now_ns=1)
    intruder = AccountDatabase(root=tmp_path, expected=_identity(brokerage_account_id="acct-B"))
    with pytest.raises(DatabaseIdentityMismatch):
        intruder.bind(now_ns=2)
    # The original manifest must be intact (never overwritten on mismatch).
    persisted = DatabaseIdentity.from_manifest_path(intruder.manifest_path)
    assert persisted.brokerage_account_id == "acct-A"


def test_bind_rejects_environment_mismatch(tmp_path):
    AccountDatabase(root=tmp_path, expected=_identity(environment="paper")).bind(now_ns=1)
    with pytest.raises(DatabaseIdentityMismatch):
        AccountDatabase(root=tmp_path, expected=_identity(environment="live")).bind(now_ns=2)


def test_bind_rejects_schema_version_mismatch(tmp_path):
    AccountDatabase(
        root=tmp_path, expected=_identity(schema_version="account-db-identity-1.0.0")
    ).bind(now_ns=1)
    with pytest.raises(DatabaseSchemaVersionMismatch):
        AccountDatabase(
            root=tmp_path, expected=_identity(schema_version="account-db-identity-2.0.0")
        ).bind(now_ns=2)


def test_no_cross_account_fallback(tmp_path):
    AccountDatabase(
        root=tmp_path, expected=_identity(account_key="PKOF", brokerage_account_id="acct-A")
    ).bind(now_ns=1)
    b_db = AccountDatabase(
        root=tmp_path, expected=_identity(account_key="PKVB", brokerage_account_id="acct-B")
    )
    b_ident = b_db.bind(now_ns=2)
    assert b_db.path != resolve_account_db_path(tmp_path, "PKOF")
    assert b_ident.brokerage_account_id == "acct-B"


def test_empty_account_key_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        AccountDatabase(root=tmp_path, expected=_identity(account_key="  "))
