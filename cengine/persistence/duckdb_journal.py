"""Additive DuckDB sink for the audit journal (DuckDB directive §3/§5).

Mirrors each authoritative audit record into the account's DuckDB
``runtime_audit_events`` table so the operational record is queryable in the
canonical database. The append-only JSONL journal remains AUTHORITATIVE (directive
§5); this is a queryable replica, exactly like the Parquet sink, and is purely
additive — it never blocks or breaks journaling.

Ingestion is idempotent on ``(account_key, sequence)`` so the journal's
replay-on-startup (``AuditJournal.__init__`` re-emits existing records to every
sink) does not duplicate rows.
"""

from __future__ import annotations

import json
from typing import Any

from cengine.persistence.trading_db import TradingDatabase


class DuckDBJournalSink:
    """JournalSink that writes audit records into a :class:`TradingDatabase`.

    The database lifecycle is owned by the runtime (not the sink): ``close()`` is a
    no-op so closing the journal never closes a database the engine still uses.
    """

    def __init__(self, db: TradingDatabase) -> None:
        self._db = db

    def write(self, record: dict[str, Any]) -> None:
        try:
            payload = record.get("payload")
            if isinstance(payload, str):
                payload_json = payload
            else:
                payload_json = json.dumps(payload, sort_keys=True, default=str)
            self._db.record(
                "runtime_audit_events",
                {
                    "sequence": int(record.get("sequence", 0) or 0),
                    "kind": str(record.get("kind", "") or ""),
                    "ts_ns": int(record.get("timestamp_ns", 0) or 0),
                    "payload_json": payload_json,
                    "sha256": str(record.get("sha256", "") or ""),
                },
            )
        except Exception:  # noqa: BLE001 - a replica sink must never break journaling
            pass

    def close(self) -> None:
        # The TradingDatabase is owned by the runtime; do not close it here.
        return None
