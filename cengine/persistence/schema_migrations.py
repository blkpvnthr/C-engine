"""Versioned schema migration registry (directive §2 persistence infrastructure).

Deterministic, forward-only, transactional migrations with a durable history table carrying
per-migration checksums, drift detection, and unsupported-future-version rejection.

Reuses account2's canonical ``cengine.persistence.schema`` as **migration v1** (no duplicate
schema definition — directive §9). v2 adds the journal-sink diagnostics table. This is the
schema *evolution* mechanism; ``TradingDatabase`` may adopt it as its schema-application path.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass

from cengine.persistence.schema import (
    EXECUTION_ACCEPTANCE_NANOS_MIGRATION,
    EXECUTION_DURABILITY_TABLES,
    SCHEMA_META_DDL,
    TABLES,
)

MIGRATION_REGISTRY_VERSION = "schema-migrations-1.0.0"


class SchemaError(Exception):
    """Base class for schema-migration failures."""


class SchemaDriftError(SchemaError):
    """An applied migration's recorded checksum differs from its definition."""


class UnsupportedSchemaVersionError(SchemaError):
    """The database records a migration newer/unknown to this code."""


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]

    def checksum(self) -> str:
        h = hashlib.sha256()
        h.update(f"{self.version}:{self.name}".encode())
        for stmt in self.statements:
            h.update(b"\x00")
            h.update(stmt.encode())
        return h.hexdigest()


# v1 == account2's canonical schema (the 14 record tables + the meta DDL), reused verbatim.
_V1 = Migration(version=1, name="trading_canonical_v1",
                statements=(SCHEMA_META_DDL, *TABLES.values()))

# v2 == the journal integrity-diagnostics table (used by DuckDBJournalSink).
_V2 = Migration(
    version=2,
    name="runtime_audit_conflicts",
    statements=(
        """
        CREATE TABLE IF NOT EXISTS runtime_audit_conflicts (
            account_key VARCHAR, sequence BIGINT, reason VARCHAR,
            existing_sha256 VARCHAR, incoming_sha256 VARCHAR, detected_ns BIGINT, detail VARCHAR
        )
        """,
    ),
)

# v3 == M11.3-B durable execution-acceptance state (additive; directive §5/§15). Defined
# from the SEPARATE EXECUTION_DURABILITY_TABLES dict so v1 (which renders schema.TABLES)
# keeps a stable checksum. An existing database at v2 migrates incrementally to v3; a
# fresh database applies v1..v3.
_V3 = Migration(
    version=3,
    name="execution_durability_v3",
    statements=tuple(EXECUTION_DURABILITY_TABLES.values()),
)

# v4 == M11.4 additive fractional nano-unit columns on execution_acceptances. Forward-only
# ALTER ... ADD COLUMN IF NOT EXISTS (idempotent); defined from the SEPARATE migration constant so
# v3 (which renders EXECUTION_DURABILITY_TABLES) keeps a stable checksum. An existing database at v3
# migrates incrementally to v4; a fresh database applies v1..v4.
_V4 = Migration(
    version=4,
    name="execution_acceptance_fractional_nanos_v4",
    statements=EXECUTION_ACCEPTANCE_NANOS_MIGRATION,
)

MIGRATIONS: tuple[Migration, ...] = (_V1, _V2, _V3, _V4)


class SchemaMigrationRegistry:
    """Applies and validates versioned migrations against one DuckDB connection."""

    def __init__(self, con, migrations: tuple[Migration, ...] = MIGRATIONS) -> None:
        self._con = con
        self._migrations = tuple(sorted(migrations, key=lambda m: m.version))
        self._by_version = {m.version: m for m in self._migrations}
        self._con.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version BIGINT PRIMARY KEY, name VARCHAR NOT NULL, checksum VARCHAR NOT NULL,
                applied_ns BIGINT NOT NULL, registry_version VARCHAR NOT NULL
            )
            """
        )

    def current_version(self) -> int:
        row = self._con.execute("SELECT max(version) FROM schema_migrations").fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    def pending(self) -> list[Migration]:
        current = self.current_version()
        return [m for m in self._migrations if m.version > current]

    def apply(self) -> list[int]:
        applied: list[int] = []
        for migration in self.pending():
            self._con.execute("BEGIN TRANSACTION")
            try:
                for stmt in migration.statements:
                    self._con.execute(stmt)
                self._con.execute(
                    "INSERT INTO schema_migrations (version, name, checksum, applied_ns, "
                    "registry_version) VALUES (?,?,?,?,?)",
                    [migration.version, migration.name, migration.checksum(), time.time_ns(),
                     MIGRATION_REGISTRY_VERSION],
                )
                self._con.execute("COMMIT")
            except BaseException:
                try:
                    self._con.execute("ROLLBACK")
                except Exception:  # noqa: BLE001
                    pass
                raise
            applied.append(migration.version)
        return applied

    def validate(self) -> None:
        rows = self._con.execute(
            "SELECT version, checksum FROM schema_migrations ORDER BY version"
        ).fetchall()
        max_known = max((m.version for m in self._migrations), default=0)
        for version, checksum in rows:
            version = int(version)
            defined = self._by_version.get(version)
            if version > max_known or defined is None:
                raise UnsupportedSchemaVersionError(
                    f"database records schema version {version} unknown to this code"
                )
            if checksum != defined.checksum():
                raise SchemaDriftError(f"migration {version} checksum drift")
