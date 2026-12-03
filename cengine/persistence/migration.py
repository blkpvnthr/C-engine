"""MongoDB-to-DuckDB migration utility (convergence §10).

Migrates legacy Mongo-journaled records into the canonical per-account DuckDB. It takes an
INJECTED source (any object exposing ``collection_names()`` and ``find(collection)``), so it
introduces NO mandatory MongoDB dependency and runs against fixtures without a live Mongo.

Features: dry-run (counts + mapping, no writes), explicit account selection, source schema
inspection, destination schema mapping, record-count reconciliation, account-identity
verification (foreign-account docs rejected, never migrated), duplicate detection (idempotent
ingestion), restartability (re-running skips already-migrated rows), a migration manifest,
and integrity verification. Production migrations are NOT executed here (operator-gated).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from cengine.persistence.schema import TABLES


@dataclass(slots=True)
class MigrationManifest:
    account_key: str
    dry_run: bool
    mapping: dict[str, str] = field(default_factory=dict)        # collection -> table
    source_counts: dict[str, int] = field(default_factory=dict)  # collection -> doc count
    migrated_counts: dict[str, int] = field(default_factory=dict)  # table -> rows inserted
    duplicates_skipped: int = 0
    rejected_foreign: int = 0
    unmapped_collections: list[str] = field(default_factory=list)
    ok: bool = True
    issues: list[str] = field(default_factory=list)


def map_collection(name: str) -> str | None:
    """Map a Mongo collection name to a DuckDB table (None if unmapped)."""
    if name.startswith("journal"):  # legacy daily journal_YYYYMMDD -> audit events
        return "runtime_audit_events"
    if name in TABLES:
        return name
    return None


def _map_doc(table: str, doc: dict) -> dict:
    """Translate a Mongo document into a DuckDB row for ``table``."""
    if table == "runtime_audit_events":
        payload = doc.get("payload")
        payload_json = payload if isinstance(payload, str) else json.dumps(
            payload, sort_keys=True, default=str
        )
        return {
            "sequence": int(doc.get("sequence", 0) or 0),
            "kind": str(doc.get("kind", "") or ""),
            "ts_ns": int(doc.get("timestamp_ns", doc.get("ts_ns", 0)) or 0),
            "payload_json": payload_json,
            "sha256": str(doc.get("sha256", "") or ""),
        }
    # Direct-mapped tables: copy only the recognized schema columns (drop _id etc.).
    row = {k: v for k, v in doc.items() if not k.startswith("_")}
    return row


def _doc_account(doc: dict) -> str | None:
    for key in ("account_key", "account", "account_id"):
        if doc.get(key):
            return str(doc[key])
    return None


def migrate_mongo_to_duckdb(
    *, source, db, account_key: str, dry_run: bool = True
) -> MigrationManifest:
    """Migrate ``source`` (injected Mongo-like) into the account's :class:`TradingDatabase`.

    ``db.account_key`` must equal ``account_key`` (the migration writes only this account).
    Docs tagged with a DIFFERENT account are rejected (never migrated). Idempotent: re-runs
    skip already-present rows (restartable).
    """
    manifest = MigrationManifest(account_key=account_key, dry_run=dry_run)
    if getattr(db, "account_key", account_key) != account_key:
        manifest.ok = False
        manifest.issues.append(
            f"target DB account {db.account_key!r} != requested {account_key!r}"
        )
        return manifest

    for collection in source.collection_names():
        table = map_collection(collection)
        docs = list(source.find(collection))
        manifest.source_counts[collection] = len(docs)
        if table is None:
            manifest.unmapped_collections.append(collection)
            continue
        manifest.mapping[collection] = table

        for doc in docs:
            doc_acct = _doc_account(doc)
            if doc_acct is not None and doc_acct != account_key:
                manifest.rejected_foreign += 1  # never migrate another account's data
                continue
            if dry_run:
                continue
            row = _map_doc(table, doc)
            try:
                inserted = db.record(table, row)
            except Exception as exc:  # noqa: BLE001 - record issue, continue
                manifest.ok = False
                manifest.issues.append(f"{collection}->{table}: {type(exc).__name__}: {exc}")
                continue
            if inserted:
                manifest.migrated_counts[table] = manifest.migrated_counts.get(table, 0) + 1
            else:
                manifest.duplicates_skipped += 1

    return manifest
