"""Account-scoped DuckDB database identity (DuckDB directive §3).

Each account runtime resolves its OWN DuckDB database from its verified account
context and persists a *database identity manifest* alongside the database file. The
manifest records the non-secret account key, the verified brokerage account id, the
canonical brokerage environment, the schema version and ownership metadata — **never
credentials**. Before execution is enabled, a runtime must :meth:`AccountDatabase.bind`
its database: if the on-disk manifest does not match the runtime's verified identity
the bind is rejected (fail-closed), and there is **no fallback to another account's
database**.

The account key is the same non-secret identifier used by
:class:`cengine.runtime.account_ownership.AccountOwnershipLease`, so database identity
and the exclusive-ownership lease agree on who owns the account.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path

DATABASE_IDENTITY_SCHEMA_VERSION = "account-db-identity-1.0.0"
DEFAULT_DB_FILENAME = "cengine.duckdb"
MANIFEST_FILENAME = "identity.json"

# The manifest holds ONLY these non-secret fields. No credential material is ever
# persisted; serialization is restricted to this allow-list.
MANIFEST_KEYS = (
    "account_key", "brokerage_account_id", "environment",
    "owner", "schema_version", "created_ns",
)


class DatabaseIdentityError(Exception):
    """Base class for account-database identity failures."""


class DatabaseIdentityMismatch(DatabaseIdentityError):
    """The on-disk database identity does not match the runtime's verified identity."""


class DatabaseSchemaVersionMismatch(DatabaseIdentityError):
    """The on-disk database identity schema version differs (migration required)."""


def _safe_account(account_key: str) -> str:
    """Filesystem-safe account id (same convention as the ownership lease)."""
    key = (account_key or "").strip()
    if not key:
        raise ValueError("account_key is required and must be non-empty")
    return re.sub(r"[^A-Za-z0-9]+", "_", key)


@dataclass(frozen=True, slots=True)
class DatabaseIdentity:
    """Verified identity bound to one account database. Contains no credentials."""

    account_key: str
    brokerage_account_id: str
    environment: str
    owner: str
    schema_version: str = DATABASE_IDENTITY_SCHEMA_VERSION
    created_ns: int = field(default=0)

    @property
    def identity_tuple(self) -> tuple[str, str, str]:
        """The identity-defining triple compared on bind (independent of metadata)."""
        return (self.account_key, self.brokerage_account_id, self.environment)

    def to_manifest(self) -> dict:
        return {
            "account_key": self.account_key,
            "brokerage_account_id": self.brokerage_account_id,
            "environment": self.environment,
            "owner": self.owner,
            "schema_version": self.schema_version,
            "created_ns": int(self.created_ns),
        }

    @classmethod
    def from_manifest(cls, data: dict) -> "DatabaseIdentity":
        return cls(
            account_key=str(data["account_key"]),
            brokerage_account_id=str(data["brokerage_account_id"]),
            environment=str(data["environment"]),
            owner=str(data["owner"]),
            schema_version=str(data.get("schema_version", DATABASE_IDENTITY_SCHEMA_VERSION)),
            created_ns=int(data.get("created_ns", 0)),
        )

    @classmethod
    def from_manifest_path(cls, path: Path) -> "DatabaseIdentity":
        return cls.from_manifest(json.loads(Path(path).read_text(encoding="utf-8")))


def resolve_account_db_path(root: Path, account_key: str, *,
                            filename: str = DEFAULT_DB_FILENAME) -> Path:
    """Deterministic, account-scoped DuckDB path: ``root/accounts/<key>/<filename>``.

    Distinct account keys always resolve to distinct directories, so two accounts can
    never collide even under a single lakehouse root.
    """
    return Path(root) / "accounts" / _safe_account(account_key) / filename


def identity_manifest_path(db_path: Path) -> Path:
    """The identity manifest sits next to the database file, one per account dir."""
    return Path(db_path).with_name(MANIFEST_FILENAME)


class AccountDatabase:
    """Resolves and verifies one account's DuckDB database identity (fail-closed)."""

    def __init__(self, *, root: Path, expected: DatabaseIdentity) -> None:
        # Validates the account key (raises ValueError on empty) via path resolution.
        self._path = resolve_account_db_path(root, expected.account_key)
        self._expected = expected

    @property
    def path(self) -> Path:
        return self._path

    @property
    def manifest_path(self) -> Path:
        return identity_manifest_path(self._path)

    def bind(self, *, now_ns: int) -> DatabaseIdentity:
        """Bind this runtime to its account database, verifying or creating identity.

        Fresh database → write the identity manifest and return it. Existing database →
        verify the persisted identity matches (raising :class:`DatabaseIdentityMismatch`
        or :class:`DatabaseSchemaVersionMismatch` otherwise, without overwriting), then
        return the persisted identity.
        """
        manifest = self.manifest_path
        if manifest.exists():
            persisted = DatabaseIdentity.from_manifest_path(manifest)
            if persisted.identity_tuple != self._expected.identity_tuple:
                raise DatabaseIdentityMismatch(
                    f"database at {self._path} belongs to {persisted.identity_tuple}, "
                    f"runtime presented {self._expected.identity_tuple}"
                )
            if persisted.schema_version != self._expected.schema_version:
                raise DatabaseSchemaVersionMismatch(
                    f"database schema {persisted.schema_version} != "
                    f"runtime schema {self._expected.schema_version}"
                )
            return persisted

        ident = replace(self._expected, created_ns=int(now_ns) or self._expected.created_ns)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._write_manifest_atomic(manifest, ident)
        return ident

    @staticmethod
    def _write_manifest_atomic(manifest: Path, ident: DatabaseIdentity) -> None:
        payload = json.dumps(ident.to_manifest(), sort_keys=True, indent=2)
        fd, tmp = tempfile.mkstemp(suffix=".tmp", dir=str(manifest.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, manifest)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
