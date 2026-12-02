"""Integrity-verifying audit-journal sink over the canonical TradingDatabase.

Convergence graft (directive §4): grafts worktree-M10's journal integrity semantics onto
account2's architecture. account2's :class:`cengine.persistence.duckdb_journal.DuckDBJournalSink`
persists audit records idempotently but **silently** (``ON CONFLICT DO NOTHING``) with no
payload-integrity, conflict, or sequence-gap detection. This sink adds them while reusing
the SAME canonical store (:class:`cengine.persistence.trading_db.TradingDatabase`) — it is
NOT a second journal store.

Authority is unchanged: the append-only JSONL ``AuditJournal`` remains authoritative
(directive §5/§6); this is a verifying replica.

- ``ingest`` is strict (raises on integrity failure / conflicting payload / sequence gap).
- ``write`` is the resilient critical-path sink method — it never raises into the journal
  path (protective exits must not depend on the replica); rejections are recorded to the
  ``runtime_audit_conflicts`` diagnostics table, never silently dropped.
- The durable watermark is ``max(sequence)`` already present in ``runtime_audit_events`` —
  no separate watermark table is needed.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from cengine.persistence.trading_db import TradingDatabase

# Auxiliary operational-diagnostics table (not part of the versioned record schema).
_CONFLICTS_DDL = """
CREATE TABLE IF NOT EXISTS runtime_audit_conflicts (
    account_key VARCHAR, sequence BIGINT, reason VARCHAR,
    existing_sha256 VARCHAR, incoming_sha256 VARCHAR, detected_ns BIGINT, detail VARCHAR
)
"""


class JournalError(Exception):
    """Base class for journal-integrity failures."""


class JournalIntegrityError(JournalError):
    """A record's payload does not match its recorded sha256."""


class JournalConflictError(JournalError):
    """A different payload was presented for an already-recorded (account, sequence)."""


class JournalGapError(JournalError):
    """A sequence gap was detected relative to the durable watermark."""


def canonical_sha256(record: dict[str, Any]) -> str:
    """Recompute a journal record's checksum (mirrors ``AuditJournal.append``)."""
    body = {
        "sequence": record["sequence"],
        "kind": record["kind"],
        "timestamp_ns": record["timestamp_ns"],
        "payload": record["payload"],
    }
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


class IntegrityVerifyingJournalSink:
    """JournalSink writing into a :class:`TradingDatabase` with integrity verification."""

    def __init__(self, db: TradingDatabase) -> None:
        self._db = db
        self._db.query(_CONFLICTS_DDL)  # idempotent; query() executes DDL too

    # -- durable watermark (max persisted sequence) --------------------------
    def watermark(self) -> int:
        row = self._db.query(
            "SELECT max(sequence) FROM runtime_audit_events WHERE account_key = ?",
            [self._db.account_key],
        )
        return int(row[0][0]) if row and row[0][0] is not None else 0

    def _existing_sha(self, sequence: int):
        row = self._db.query(
            "SELECT sha256 FROM runtime_audit_events WHERE account_key = ? AND sequence = ?",
            [self._db.account_key, int(sequence)],
        )
        return row[0][0] if row else None

    # -- strict ingest -------------------------------------------------------
    def ingest(self, record: dict[str, Any]) -> str:
        """Strictly ingest one record. Returns 'inserted'|'duplicate'; raises on
        integrity failure, conflicting payload, or sequence gap."""
        sequence = int(record["sequence"])
        incoming_sha = str(record["sha256"])
        if canonical_sha256(record) != incoming_sha:
            raise JournalIntegrityError(f"sha256 mismatch at sequence {sequence}")

        existing = self._existing_sha(sequence)
        if existing is not None:
            if existing == incoming_sha:
                return "duplicate"
            raise JournalConflictError(
                f"conflicting payload at sequence {sequence}: {existing} != {incoming_sha}"
            )

        watermark = self.watermark()
        if watermark > 0 and sequence > watermark + 1:
            raise JournalGapError(
                f"sequence gap: watermark {watermark}, incoming {sequence}"
            )

        payload = record.get("payload")
        payload_json = payload if isinstance(payload, str) else json.dumps(
            payload, sort_keys=True, default=str
        )
        self._db.record(
            "runtime_audit_events",
            {"sequence": sequence, "kind": str(record.get("kind", "")),
             "ts_ns": int(record.get("timestamp_ns", 0) or 0),
             "payload_json": payload_json, "sha256": incoming_sha},
        )
        return "inserted"

    # -- resilient critical-path sink ---------------------------------------
    def write(self, record: dict[str, Any]) -> None:
        """JournalSink.write — never raises; rejections recorded, not silently dropped."""
        try:
            self.ingest(record)
        except (JournalIntegrityError, JournalConflictError, JournalGapError) as exc:
            self._record_conflict(record, type(exc).__name__, str(exc))
        except Exception as exc:  # noqa: BLE001 - must not break the journal path
            self._record_conflict(record, "UnexpectedError", repr(exc))

    def conflicts(self) -> list[tuple]:
        return self._db.query(
            "SELECT sequence, reason, existing_sha256, incoming_sha256, detail "
            "FROM runtime_audit_conflicts WHERE account_key = ? ORDER BY detected_ns",
            [self._db.account_key],
        )

    def _record_conflict(self, record: dict[str, Any], reason: str, detail: str) -> None:
        try:
            sequence = int(record.get("sequence", -1))
            self._db.query(
                "INSERT INTO runtime_audit_conflicts (account_key, sequence, reason, "
                "existing_sha256, incoming_sha256, detected_ns, detail) VALUES (?,?,?,?,?,?,?)",
                [self._db.account_key, sequence, reason, self._existing_sha(sequence),
                 str(record.get("sha256", "")), time.time_ns(), detail[:500]],
            )
        except Exception:  # noqa: BLE001 - diagnostics must never break the path
            pass

    def close(self) -> None:
        # The TradingDatabase is owned by the runtime; never close it here.
        return None
