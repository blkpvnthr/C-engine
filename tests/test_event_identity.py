"""Bronze event-id integrity: reversible remediation + idempotent persistence (v2.1).

Covers the duplicate-event_id correction:
  * identical re-persists are collapsed to one row;
  * true conflicts (same id, different content) keep one representative and copy
    the full group to a queryable quarantine dataset;
  * the operation is reversible and leaves the main datasets pk-unique so the
    data-quality pk_uniqueness check passes with no bypass.
"""

from __future__ import annotations

import pytest


@pytest.fixture
def events_lakehouse(tmp_path, monkeypatch):
    monkeypatch.setenv("CENGINE_LAKEHOUSE_ROOT", str(tmp_path / "lh"))
    from cengine.lakehouse.config import LakehouseConfig
    from cengine.lakehouse.parquet_writer import ParquetWriter
    cfg = LakehouseConfig.from_env()
    w = ParquetWriter(cfg)
    ns = 1_700_000_000_000_000_000

    def rec(eid, close, ts=ns):
        return {"event_id": eid, "event_timestamp_ns": ts,
                "availability_timestamp_ns": ts + 1, "source_feed": "sip",
                "payload_close": close}

    # risk_decisions: an IDENTICAL re-persist (same id, same content, two parts).
    w.write_rows("bronze", "risk_decisions", [rec("r1", 100), rec("r2", 101)])
    w.write_rows("bronze", "risk_decisions", [rec("r1", 100)])  # exact duplicate of r1
    # engine_decisions: a TRUE conflict (same id, DIFFERENT content).
    w.write_rows("bronze", "engine_decisions", [rec("e1", 200)])
    w.write_rows("bronze", "engine_decisions", [rec("e1", 999)])  # same id, different payload
    return cfg


def _dup_groups(cfg, dataset):
    import duckdb
    d = cfg.dataset_path("bronze", dataset)
    g = str(d / "**" / "*.parquet").replace("'", "''")
    con = duckdb.connect()
    try:
        return con.execute(f"SELECT count(*) FROM (SELECT event_id FROM "
                           f"read_parquet('{g}', union_by_name=true) "
                           f"GROUP BY event_id HAVING count(*)>1)").fetchone()[0]
    finally:
        con.close()


def test_event_dry_run_is_read_only(events_lakehouse):
    import scripts.lakehouse_remediate_events as rem
    assert rem.main([]) == 0            # dry-run
    assert _dup_groups(events_lakehouse, "risk_decisions") == 1      # unchanged
    assert _dup_groups(events_lakehouse, "engine_decisions") == 1


def test_event_remediation_makes_pk_unique_and_quality_passes(events_lakehouse):
    import scripts.lakehouse_remediate_events as rem
    assert rem._confirm(events_lakehouse) == 0
    assert _dup_groups(events_lakehouse, "risk_decisions") == 0
    assert _dup_groups(events_lakehouse, "engine_decisions") == 0
    # the data-quality pk_uniqueness check now passes for every bronze dataset
    from cengine.lakehouse.quality import DataQualityValidator
    pk = [c for c in DataQualityValidator(events_lakehouse).validate_bronze()
          if c.check == "pk_uniqueness"]
    assert pk and all(c.passed for c in pk)


def test_quality_cli_exit_zero_after_remediation(events_lakehouse):
    """The task's acceptance target: after remediation the data-quality CLI exits 0
    with NO bypass flag (CENGINE_QUALITY_ALLOW_FAILURES unset)."""
    import types

    import scripts.lakehouse_remediate_events as rem
    from cengine.lakehouse.cli import cmd_quality
    assert rem._confirm(events_lakehouse) == 0
    assert cmd_quality(types.SimpleNamespace(), events_lakehouse) == 0


def test_event_conflict_is_quarantined_not_lost(events_lakehouse):
    import duckdb

    import scripts.lakehouse_remediate_events as rem
    assert rem._confirm(events_lakehouse) == 0
    # the conflicting engine_decisions group (both payloads) is preserved in quarantine
    qroot = events_lakehouse.root / "quarantine_events"
    parts = list(qroot.rglob("engine_decisions/**/*.parquet"))
    assert parts, "conflict group must be quarantined"
    con = duckdb.connect()
    try:
        files = [str(p) for p in parts]
        payloads = {r[0] for r in con.execute(
            "SELECT DISTINCT payload_close FROM read_parquet(?, union_by_name=true) "
            "WHERE event_id='e1'", [files]).fetchall()}
    finally:
        con.close()
    assert payloads == {200, 999}       # BOTH conflicting versions retained


def test_event_remediation_is_reversible(events_lakehouse):
    import scripts.lakehouse_remediate_events as rem
    before = sorted(p.name for p in
                    events_lakehouse.dataset_path("bronze", "risk_decisions").rglob("*.parquet"))
    assert rem._confirm(events_lakehouse) == 0
    run_tag = next((events_lakehouse.root / "_remediation_backup").iterdir()).name
    assert rem._restore(events_lakehouse, run_tag) == 0
    assert _dup_groups(events_lakehouse, "risk_decisions") == 1      # back to original
    after = sorted(p.name for p in
                   events_lakehouse.dataset_path("bronze", "risk_decisions").rglob("*.parquet"))
    assert after == before
    # quarantine copies for this run are removed on restore
    assert not (events_lakehouse.root / "quarantine_events" / run_tag).exists()


# --------------------------------------------------------------------------- #
# Forward fixes: account-aware identity + idempotent sink persistence.
# --------------------------------------------------------------------------- #

def _row(event_type="risk_approval", ts=123, decision_id="d1", symbol="SPY", **extra):
    r = {"event_type": event_type, "timestamp_ns": ts, "decision_id": decision_id,
         "symbol_id": symbol, "payload": {"correlation_id": "c1", "approved": True}}
    r.update(extra)
    return r


def test_event_id_is_account_aware():
    from cengine.lakehouse.envelope import envelope_from_decision_row
    e1 = envelope_from_decision_row(_row(), account_id="account01")
    e2 = envelope_from_decision_row(_row(), account_id="account02")
    assert e1.event_id != e2.event_id          # same logical event, different account
    assert e1.account_id == "account01" and e2.account_id == "account02"


def test_event_id_distinguishes_symbol():
    """Two decisions differing only by symbol no longer collide (engine_decisions fix)."""
    from cengine.lakehouse.envelope import envelope_from_decision_row
    a = envelope_from_decision_row(_row(symbol="SPY"), account_id="account01")
    b = envelope_from_decision_row(_row(symbol="QQQ"), account_id="account01")
    assert a.event_id != b.event_id


def test_sink_idempotent_persistence(tmp_path, monkeypatch):
    import duckdb
    monkeypatch.setenv("CENGINE_LAKEHOUSE_ROOT", str(tmp_path / "lh"))
    from cengine.lakehouse.bronze import AnalyticalIngestionSink
    from cengine.lakehouse.config import LakehouseConfig
    cfg = LakehouseConfig.from_env()
    sink = AnalyticalIngestionSink(cfg, account="account01")
    sink.ingest_decision_rows([_row()])
    sink.ingest_decision_rows([_row()])        # exact re-persist across drains
    assert sink.stats.deduped == 1
    g = str(cfg.dataset_path("bronze", "risk_decisions") / "**" / "*.parquet").replace("'", "''")
    n = duckdb.connect().execute(
        f"SELECT count(*) FROM read_parquet('{g}', union_by_name=true)").fetchone()[0]
    assert n == 1                               # only one physical row persisted


def test_sink_quarantines_event_id_conflict(tmp_path, monkeypatch):
    monkeypatch.setenv("CENGINE_LAKEHOUSE_ROOT", str(tmp_path / "lh"))
    from cengine.lakehouse.bronze import AnalyticalIngestionSink
    from cengine.lakehouse.config import LakehouseConfig
    cfg = LakehouseConfig.from_env()
    sink = AnalyticalIngestionSink(cfg, account="account01")
    # Identical identity fields -> same event_id, but a different non-identity column
    # (strategy_family) -> conflicting content -> must be quarantined, not overwritten.
    sink.ingest_decision_rows([_row(event_type="strategy_recommendation", strategy_family="alpha")])
    sink.ingest_decision_rows([_row(event_type="strategy_recommendation", strategy_family="beta")])
    assert sink.stats.quarantined >= 1
    assert any((cfg.root / "quarantine").rglob("*.parquet"))


def test_duplicate_fills_do_not_double_count_in_silver(tmp_path, monkeypatch):
    """Duplicate identical bronze fills collapse at silver (event_id dedup), so gold
    FIFO / accounting / performance (which read silver) cannot double-count."""
    import duckdb

    monkeypatch.setenv("CENGINE_LAKEHOUSE_ROOT", str(tmp_path / "lh"))
    from cengine.lakehouse.config import LakehouseConfig
    from cengine.lakehouse.envelope import envelope_from_decision_row
    from cengine.lakehouse.parquet_writer import ParquetWriter
    from cengine.lakehouse.silver import SilverTransformer
    cfg = LakehouseConfig.from_env()
    w = ParquetWriter(cfg)
    drow = {"event_type": "complete_fill", "timestamp_ns": 1_700_000_000_000_000_000,
            "decision_id": "o1", "symbol_id": "SPY",
            "payload": {"last_fill_quantity": 10, "side": "buy", "correlation_id": "c1"}}
    erow = envelope_from_decision_row(drow, account_id="account01").to_row()
    w.write_rows("bronze", "fill_events", [dict(erow)])
    w.write_rows("bronze", "fill_events", [dict(erow)])   # duplicate event_id across parts
    out = SilverTransformer(cfg).transform("fills")
    assert out["rows"] == 1
    g = str(cfg.dataset_path("silver", "fills") / "**" / "*.parquet").replace("'", "''")
    n = duckdb.connect().execute(
        f"SELECT count(*) FROM read_parquet('{g}', union_by_name=true)").fetchone()[0]
    assert n == 1
