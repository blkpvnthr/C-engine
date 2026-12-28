"""Canonical per-account DuckDB trading database (DuckDB directive §3).

One DuckDB file per account (resolved + identity-verified by
:class:`cengine.persistence.account_db.AccountDatabase`), so there is a single
writer per file and no cross-process write contention. Every write stamps the
account_key and is idempotent on the table's primary key (``ON CONFLICT DO
NOTHING``); batches are transactional. Reads go through :meth:`query` for analytical
access. Schema is versioned and verified on open (fail-closed on mismatch →
migration required). DuckDB is canonical; Parquet export is a separate concern.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Sequence

import duckdb

from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.resources import ResourceLimits, apply_resource_limits
from cengine.persistence.schema import (
    EXECUTION_ACCEPTANCE_NANOS_MIGRATION,
    EXECUTION_DURABILITY_TABLES,
    SCHEMA_META_DDL,
    SCHEMA_META_TABLE,
    SCHEMA_VERSION,
    TABLES,
)

# Union of the canonical 14 record tables + the additive M11.3-B execution-durability
# tables. Additive tables are created idempotently at the same SCHEMA_VERSION, so an
# existing M10/M11.3 database gains them on open (seamless forward migration) without a
# coarse-version bump that would fail-close the open.
_ALL_TABLES: dict[str, str] = {**TABLES, **EXECUTION_DURABILITY_TABLES}


class TradingDatabaseError(RuntimeError):
    """Base class for trading-database failures."""


class TradingSchemaVersionMismatch(TradingDatabaseError):
    """The on-disk schema version differs from the runtime's (migration required)."""


class TradingDatabase:
    """A single account's canonical DuckDB persistence (single-writer)."""

    def __init__(self, con: "duckdb.DuckDBPyConnection", path: Path, account_key: str) -> None:
        self._con = con
        self._path = Path(path)
        self._account_key = account_key

    # ------------------------------------------------------------------ open
    @classmethod
    def open(cls, account_db: AccountDatabase, *, now_ns: int) -> "TradingDatabase":
        """Bind the account identity (fail-closed) and open the versioned schema."""
        identity = account_db.bind(now_ns=now_ns)  # verifies/creates the identity manifest
        con = duckdb.connect(str(account_db.path))
        # Resource governance (directive §3): bound memory/threads/temp from env so an
        # account database cannot starve execution-critical processing. No-op by default.
        apply_resource_limits(con, ResourceLimits.from_env())
        try:
            cls._ensure_schema(con, identity, now_ns)
        except BaseException:
            con.close()
            raise
        return cls(con, account_db.path, identity.account_key)

    @staticmethod
    def _ensure_schema(
        con: "duckdb.DuckDBPyConnection", identity: DatabaseIdentity, now_ns: int
    ) -> None:
        con.execute(SCHEMA_META_DDL)
        existing = con.execute(f"SELECT version FROM {SCHEMA_META_TABLE} LIMIT 1").fetchone()
        if existing is not None:
            if existing[0] != SCHEMA_VERSION:
                raise TradingSchemaVersionMismatch(
                    f"on-disk schema {existing[0]!r} != runtime schema {SCHEMA_VERSION!r}; "
                    "migration required"
                )
            # Idempotent: ensure every table exists (CREATE IF NOT EXISTS is a no-op).
            # Includes the additive execution-durability tables, so opening an existing
            # M10/M11.3 database transparently forward-migrates it.
            for ddl in _ALL_TABLES.values():
                con.execute(ddl)
            TradingDatabase._apply_additive_columns(con)
            return
        # Fresh database: create all tables, stamp version + the account identity row.
        for ddl in _ALL_TABLES.values():
            con.execute(ddl)
        TradingDatabase._apply_additive_columns(con)
        con.execute(
            f"INSERT INTO {SCHEMA_META_TABLE} (version, account_key, created_ns) VALUES (?,?,?)",
            [SCHEMA_VERSION, identity.account_key, int(now_ns)],
        )
        con.execute(
            "INSERT INTO account_identity "
            "(account_key, brokerage_account_id, environment, owner, created_ns) "
            "VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING",
            [identity.account_key, identity.brokerage_account_id, identity.environment,
             identity.owner, int(now_ns)],
        )

    @staticmethod
    def _apply_additive_columns(con: "duckdb.DuckDBPyConnection") -> None:
        """Apply forward-only additive column migrations idempotently (``ADD COLUMN IF NOT
        EXISTS``). Run on every open at the SAME SCHEMA_VERSION — like the additive-tables pattern
        — so an existing database gains the columns transparently without a coarse version bump."""
        for stmt in EXECUTION_ACCEPTANCE_NANOS_MIGRATION:
            con.execute(stmt)

    # ------------------------------------------------------------ properties
    @property
    def account_key(self) -> str:
        return self._account_key

    @property
    def path(self) -> Path:
        return self._path

    # ------------------------------------------------------------ writes
    def _stamp(self, table: str, row: dict) -> dict:
        if table not in _ALL_TABLES:
            raise ValueError(f"unknown table {table!r}")
        stamped = dict(row)
        present = stamped.get("account_key")
        if present is not None and present != self._account_key:
            raise ValueError(
                f"row account_key {present!r} does not match this database "
                f"({self._account_key!r}); cross-account write rejected"
            )
        stamped["account_key"] = self._account_key
        return stamped

    def _insert_sql(self, table: str, columns: Sequence[str]) -> str:
        cols = ", ".join(columns)
        placeholders = ", ".join("?" for _ in columns)
        return (
            f"INSERT INTO {table} ({cols}) VALUES ({placeholders}) "
            "ON CONFLICT DO NOTHING RETURNING 1"
        )

    def record(self, table: str, row: dict) -> bool:
        """Idempotently persist one row (account_key stamped). True iff inserted."""
        stamped = self._stamp(table, row)
        columns = list(stamped.keys())
        sql = self._insert_sql(table, columns)
        inserted = self._con.execute(sql, [stamped[c] for c in columns]).fetchall()
        return len(inserted) > 0

    def record_many(self, table: str, rows: Iterable[dict]) -> int:
        """Transactionally, idempotently persist many rows. Returns count inserted."""
        rows = list(rows)
        if not rows:
            return 0
        inserted = 0
        self._con.execute("BEGIN TRANSACTION")
        try:
            for row in rows:
                stamped = self._stamp(table, row)
                columns = list(stamped.keys())
                sql = self._insert_sql(table, columns)
                res = self._con.execute(sql, [stamped[c] for c in columns]).fetchall()
                inserted += len(res)
            self._con.execute("COMMIT")
        except BaseException:
            self._con.execute("ROLLBACK")
            raise
        return inserted

    # ------------------------------------------------------------ reads
    def query(self, sql: str, params: Sequence[Any] = ()) -> list[tuple]:
        """Analytical read access. Returns all rows as tuples."""
        return self._con.execute(sql, list(params)).fetchall()

    # ------------------------------------------------------------ integrity
    def integrity_check(self) -> dict:
        """Report schema version, present tables and per-table row counts."""
        version_row = self._con.execute(
            f"SELECT version FROM {SCHEMA_META_TABLE} LIMIT 1"
        ).fetchone()
        tables = [
            r[0]
            for r in self._con.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'main'"
            ).fetchall()
        ]
        counts = {
            t: self._con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in _ALL_TABLES
        }
        return {
            "schema_version": version_row[0] if version_row else None,
            "tables": tables,
            "counts": counts,
            "path": str(self._path),
            "account_key": self._account_key,
        }

    def close(self) -> None:
        try:
            self._con.close()
        except Exception:  # noqa: BLE001 - close must never raise
            pass
