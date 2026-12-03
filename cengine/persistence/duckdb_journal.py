"""Additive, integrity-aware DuckDB sink for the audit journal (directive §3/§4/§5).

Mirrors each authoritative audit record into the account's DuckDB ``runtime_audit_events``
table so the operational record is queryable in the canonical database. The append-only
JSONL journal remains AUTHORITATIVE (directive §5); this is a queryable replica — it never
blocks or breaks journaling.

Converged sink: account2's non-blocking replica + the worktree-M10 integrity/conflict/gap/
watermark semantics (one canonical sink, no duplicate store — directive §9).

- ``write`` (the wired critical-path method): resilient — never raises into the journal
  path. Idempotent on ``(account_key, sequence)``; a *different* payload for an existing
  sequence is a CONFLICT that is RECORDED to ``runtime_audit_conflicts`` (not silently
  dropped) and never overwrites the stored row. It does NOT recompute the canonical
  checksum (the sha is treated as opaque here), so an opaque/externally-supplied sha is
  accepted — matching the authoritative journal's own trust boundary.
- ``ingest`` (strict, for verification/backfill contexts): additionally recomputes the
  canonical sha256 (``JournalIntegrityError`` on mismatch) and RAISES on conflicting
  payload (``JournalConflictError``) or sequence gap (``JournalGapError``).
- ``watermark`` = ``max(sequence)`` already in the table (no separate watermark table).
- ``close`` is a no-op: the ``TradingDatabase`` is owned by the runtime, not the sink.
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
    """A record's payload does not match its recorded sha256 (strict path only)."""


class JournalConflictError(JournalError):
    """A different payload was presented for an already-recorded (account, sequence)."""


class JournalGapError(JournalError):
    """A sequence gap was detected relative to the durable watermark (strict path)."""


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


def _payload_json(record: dict[str, Any]) -> str:
    payload = record.get("payload")
    if isinstance(payload, str):
        return payload
    return json.dumps(payload, sort_keys=True, default=str)


class DuckDBJournalSink:
    """JournalSink writing audit records into a :class:`TradingDatabase` (verifying)."""

    def __init__(self, db: TradingDatabase) -> None:
        self._db = db
        self._db.query(_CONFLICTS_DDL)  # idempotent

    # -- durable watermark ---------------------------------------------------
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

    # -- strict ingest (verification / backfill) ----------------------------
    def ingest(self, record: dict[str, Any]) -> str:
        """Strictly ingest one record. Returns 'inserted'|'duplicate'; raises on integrity
        failure, conflicting payload, or sequence gap."""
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
            raise JournalGapError(f"sequence gap: watermark {watermark}, incoming {sequence}")
        self._insert(record, sequence, incoming_sha)
        return "inserted"

    # -- resilient critical-path sink ---------------------------------------
    def write(self, record: dict[str, Any]) -> None:
        """JournalSink.write — never raises; conflicts recorded, not silently dropped.

        Lenient on the checksum (opaque sha accepted) to match the authoritative journal;
        idempotent on sequence; a differing payload for an existing sequence is recorded as
        a conflict and never overwrites the stored row.
        """
        try:
            sequence = int(record.get("sequence", 0) or 0)
            incoming_sha = str(record.get("sha256", "") or "")
            existing = self._existing_sha(sequence)
            if existing is not None:
                if existing != incoming_sha:
                    self._record_conflict(record, "ConflictingPayload",
                                          f"stored {existing} != incoming {incoming_sha}")
                return  # idempotent (same sha) or conflict recorded (diff sha)
            self._insert(record, sequence, incoming_sha)
        except Exception as exc:  # noqa: BLE001 - a replica sink must never break journaling
            self._record_conflict(record, "UnexpectedError", repr(exc))

    def _insert(self, record: dict[str, Any], sequence: int, sha: str) -> None:
        self._db.record(
            "runtime_audit_events",
            {"sequence": sequence, "kind": str(record.get("kind", "")),
             "ts_ns": int(record.get("timestamp_ns", 0) or 0),
             "payload_json": _payload_json(record), "sha256": sha},
        )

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
