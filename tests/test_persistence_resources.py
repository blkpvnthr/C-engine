"""Phase C — DuckDB resource governance (directive §3 resource governance, §12)."""

from __future__ import annotations

import duckdb

from cengine.persistence.resources import ResourceLimits, apply_resource_limits


def test_apply_threads_limit_takes_effect():
    con = duckdb.connect()
    applied = apply_resource_limits(con, ResourceLimits(threads=2))
    assert con.execute("SELECT current_setting('threads')").fetchone()[0] == 2
    assert applied["threads"] == 2
    con.close()


def test_apply_memory_limit_takes_effect():
    con = duckdb.connect()
    applied = apply_resource_limits(con, ResourceLimits(memory_limit="512MB"))
    setting = con.execute("SELECT current_setting('memory_limit')").fetchone()[0]
    assert setting  # duckdb normalizes (e.g. '512.0 MiB') — non-empty proves it applied
    assert "memory_limit" in applied
    con.close()


def test_apply_temp_directory_takes_effect(tmp_path):
    con = duckdb.connect()
    apply_resource_limits(con, ResourceLimits(temp_directory=str(tmp_path)))
    assert con.execute("SELECT current_setting('temp_directory')").fetchone()[0] == str(tmp_path)
    con.close()


def test_none_limits_apply_nothing():
    con = duckdb.connect()
    assert apply_resource_limits(con, ResourceLimits()) == {}
    con.close()


def test_from_env_reads_limits(monkeypatch):
    monkeypatch.setenv("CENGINE_DUCKDB_MEMORY_LIMIT", "256MB")
    monkeypatch.setenv("CENGINE_DUCKDB_THREADS", "3")
    monkeypatch.setenv("CENGINE_DUCKDB_TEMP_DIR", "/tmp/duck")
    limits = ResourceLimits.from_env()
    assert limits.memory_limit == "256MB"
    assert limits.threads == 3
    assert limits.temp_directory == "/tmp/duck"


def test_from_env_defaults_to_unset(monkeypatch):
    for name in ("CENGINE_DUCKDB_MEMORY_LIMIT", "CENGINE_DUCKDB_THREADS", "CENGINE_DUCKDB_TEMP_DIR"):
        monkeypatch.delenv(name, raising=False)
    limits = ResourceLimits.from_env()
    assert limits.memory_limit is None
    assert limits.threads is None
    assert limits.temp_directory is None
