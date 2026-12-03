"""M10-C — dedicated persistence worker: bounded queue, backpressure, graceful shutdown,
execution-critical prioritization (directive §3 persistence worker).

Analytical writes are best-effort (drop-oldest under overload, loss-accounted); execution-
critical writes are never dropped. The worker owns the single writer; graceful close drains.
"""

from __future__ import annotations

from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.trading_db import TradingDatabase
from cengine.persistence.worker import DuckDBPersistenceWorker, WritePriority


def _db(tmp_path):
    identity = DatabaseIdentity(account_key="PKOF", brokerage_account_id="A1",
                               environment="paper", owner="o")
    return TradingDatabase.open(AccountDatabase(root=tmp_path, expected=identity), now_ns=1)


def _recon(i):
    return {"recon_id": f"r{i}", "ts_ns": i, "kind": "k", "detail": "d"}


def test_submitted_rows_are_drained_on_close(tmp_path):
    db = _db(tmp_path)
    worker = DuckDBPersistenceWorker(db, max_queue=100)
    worker.start()
    for i in range(10):
        worker.submit("reconciliation_events", _recon(i))
    worker.close()  # graceful: drains all pending before returning
    assert db.query("SELECT COUNT(*) FROM reconciliation_events")[0][0] == 10
    assert worker.health()["processed"] == 10
    db.close()


def test_analytical_overflow_drops_oldest_loss_accounted(tmp_path):
    db = _db(tmp_path)
    worker = DuckDBPersistenceWorker(db, max_queue=3)  # not started -> queue fills
    for i in range(10):
        worker.submit("reconciliation_events", _recon(i), priority=WritePriority.ANALYTICAL)
    health = worker.health()
    assert health["queued"] == 3            # bounded
    assert health["dropped"] == 7           # loss-accounted, never silent
    worker.close()
    db.close()


def test_execution_critical_is_never_dropped(tmp_path):
    db = _db(tmp_path)
    worker = DuckDBPersistenceWorker(db, max_queue=2)  # not started
    for i in range(5):
        worker.submit("reconciliation_events", _recon(i), priority=WritePriority.CRITICAL)
    health = worker.health()
    assert health["dropped"] == 0           # critical writes are never dropped
    assert health["queued"] >= 5
    worker.close()
    assert db.query("SELECT COUNT(*) FROM reconciliation_events")[0][0] == 5
    db.close()


def test_graceful_shutdown_drains_then_stops(tmp_path):
    db = _db(tmp_path)
    worker = DuckDBPersistenceWorker(db, max_queue=100)
    worker.start()
    for i in range(20):
        worker.submit("reconciliation_events", _recon(i))
    worker.close()
    assert not worker.health()["running"]
    assert db.query("SELECT COUNT(*) FROM reconciliation_events")[0][0] == 20
    db.close()


def test_health_reports_counters(tmp_path):
    db = _db(tmp_path)
    worker = DuckDBPersistenceWorker(db, max_queue=100)
    worker.start()
    worker.submit("reconciliation_events", _recon(1))
    worker.close()
    health = worker.health()
    assert set(health) >= {"queued", "processed", "dropped", "running", "degraded"}
    assert health["processed"] == 1 and health["degraded"] is False
    db.close()
