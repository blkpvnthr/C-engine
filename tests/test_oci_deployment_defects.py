"""Regression tests for the five OCI operational-deployment defects (cycle 3).

1. Canonical universe parsing incompatibility with historical ingestion.
2. (systemd ProtectHome interpreter accessibility — validated via the installer
   drop-in logic in scripts/cengine_systemd.sh; not unit-testable here.)
3. Read-only live broker inspection blocked by execution authorization.
4. Duplicate event identifiers and lakehouse ingestion idempotency.
5. Operational acceptance failing to propagate mandatory data-quality errors.
"""

from __future__ import annotations

import asyncio
import types

import pytest

# --------------------------------------------------------------------------- #
# Defect 1 — canonical universe parsing in the historical ingestion CLI
# --------------------------------------------------------------------------- #

def test_symbols_file_parses_quoted_csv_universe(tmp_path):
    """The quoted comma-separated single line written by write_canonical_universe
    must parse into individual symbols (previously consumed as one garbage token)."""
    from cengine.lakehouse.cli import _symbols_from_args
    f = tmp_path / "universe.txt"
    f.write_text("'SPY', 'QQQ', 'SOXL', 'TQQQ'\n")
    args = types.SimpleNamespace(symbols=None, symbols_file=str(f))
    assert _symbols_from_args(args) == ["SPY", "QQQ", "SOXL", "TQQQ"]


def test_symbols_file_still_parses_one_per_line_and_comments(tmp_path):
    from cengine.lakehouse.cli import _symbols_from_args
    f = tmp_path / "u.txt"
    f.write_text("# header\nAAPL\nMSFT\n\nNVDA  # inline\n")
    args = types.SimpleNamespace(symbols=None, symbols_file=str(f))
    assert _symbols_from_args(args) == ["AAPL", "MSFT", "NVDA"]


def test_symbols_file_matches_canonical_loader(tmp_path):
    """The CLI parse must agree with load_canonical_universe on the same file."""
    from cengine.lakehouse.cli import _symbols_from_args
    from universe import load_canonical_universe, write_canonical_universe
    f = tmp_path / "universe.txt"
    write_canonical_universe(["SPY", "QQQ", "IWM", "DIA"], f)
    args = types.SimpleNamespace(symbols=None, symbols_file=str(f))
    assert _symbols_from_args(args) == load_canonical_universe(f)


# --------------------------------------------------------------------------- #
# Defect 3 — read-only live broker inspection (no execution gates required)
# --------------------------------------------------------------------------- #

def test_readonly_venue_allows_live_endpoint_without_gates(monkeypatch):
    from cengine.execution import LIVE_URL, AlpacaExecutionVenue
    for g in ("CENGINE_ENABLE_LIVE", "CENGINE_LIVE_CONFIRMATION",
              "CENGINE_LIVE_RECONCILIATION_CERTIFIED"):
        monkeypatch.delenv(g, raising=False)
    v = AlpacaExecutionVenue(api_key="k", secret_key="s", base_url=LIVE_URL, read_only=True)
    assert v.read_only and v.base_url == LIVE_URL


def test_non_readonly_live_endpoint_still_gated(monkeypatch):
    from cengine.execution import LIVE_URL, AlpacaExecutionVenue, ExecutionConfigurationError
    for g in ("CENGINE_ENABLE_LIVE", "CENGINE_LIVE_CONFIRMATION",
              "CENGINE_LIVE_RECONCILIATION_CERTIFIED"):
        monkeypatch.delenv(g, raising=False)
    with pytest.raises(ExecutionConfigurationError):
        AlpacaExecutionVenue(api_key="k", secret_key="s", base_url=LIVE_URL)


def test_readonly_venue_refuses_order_submission():
    from cengine.execution import LIVE_URL, AlpacaExecutionVenue, ExecutionConfigurationError
    v = AlpacaExecutionVenue(api_key="k", secret_key="s", base_url=LIVE_URL, read_only=True)
    with pytest.raises(ExecutionConfigurationError):
        asyncio.run(v.submit(None))  # guard raises before touching the intent
    with pytest.raises(ExecutionConfigurationError):
        asyncio.run(v.cancel(client_order_id="c", venue_order_id="v"))


def test_readonly_rejects_non_alpaca_endpoint():
    from cengine.execution import AlpacaExecutionVenue, ExecutionConfigurationError
    with pytest.raises(ExecutionConfigurationError):
        AlpacaExecutionVenue(api_key="k", secret_key="s",
                             base_url="https://evil.example.com", read_only=True)


# --------------------------------------------------------------------------- #
# Defect 4 + 5 — duplicate bars: detection, idempotent view, reversible repair,
#                and quality-error propagation.
# --------------------------------------------------------------------------- #

def _bar(ts_ns, avail_ns, close_ticks):
    return {"symbol_id": "SPY", "timeframe": "1Min", "event_timestamp_ns": ts_ns,
            "availability_timestamp_ns": avail_ns, "bar_open_ticks": 1000,
            "bar_high_ticks": 1010, "bar_low_ticks": 990, "bar_close_ticks": close_ticks,
            "volume": 100, "trade_count": 5, "price_scale": 10000, "source_feed": "sip",
            "schema_version": "x", "receipt_timestamp_ns": avail_ns}


@pytest.fixture
def dup_lakehouse(tmp_path, monkeypatch):
    """A lakehouse whose market_bars has one duplicated bar key across two parts."""
    monkeypatch.setenv("CENGINE_LAKEHOUSE_ROOT", str(tmp_path / "lh"))
    from cengine.lakehouse.config import LakehouseConfig
    from cengine.lakehouse.parquet_writer import ParquetWriter
    cfg = LakehouseConfig.from_env()
    w = ParquetWriter(cfg)
    t0 = 1_700_000_000_000_000_000
    tf = 60 * 1_000_000_000
    # Part A: bars at t0, t0+1tf. Part B: the t0+1tf bar again (later availability) + t0+2tf.
    w.write_rows("bronze", "market_bars",
                 [_bar(t0, t0 + 1, 1000), _bar(t0 + tf, t0 + 2, 1001)])
    w.write_rows("bronze", "market_bars",
                 [_bar(t0 + tf, t0 + 99, 1002), _bar(t0 + 2 * tf, t0 + 3, 1003)])
    return cfg


def test_market_bars_view_is_idempotent(dup_lakehouse):
    """Raw parts hold 4 rows (one key duplicated); the view returns 3 distinct, keeping latest."""
    from cengine.lakehouse.warehouse import DuckDBWarehouse
    wh = DuckDBWarehouse(dup_lakehouse)
    assert "market_bars" in wh.register_views()
    con = wh.connect(read_only=True)
    try:
        raw = con.execute("SELECT count(*) FROM read_parquet('"
                          + str(dup_lakehouse.dataset_path('bronze', 'market_bars')
                                / '**' / '*.parquet').replace("'", "''")
                          + "', union_by_name=true)").fetchone()[0]
        view = con.execute("SELECT count(*) FROM market_bars").fetchone()[0]
        # the duplicated key resolves to the later-availability row (close=1002)
        dup_close = con.execute("SELECT bar_close_ticks FROM market_bars WHERE "
                                "event_timestamp_ns = ?",
                                [1_700_000_000_000_000_000 + 60 * 1_000_000_000]).fetchone()[0]
    finally:
        con.close()
    assert raw == 4 and view == 3
    assert dup_close == 1002


def test_quality_detects_bar_key_duplicates(dup_lakehouse):
    from cengine.lakehouse.quality import DataQualityValidator
    results = DataQualityValidator(dup_lakehouse).validate_bronze()
    checks = {(c.check, c.dataset): c for c in results}
    bar_key = checks[("bar_key_uniqueness", "market_bars")]
    assert not bar_key.passed and bar_key.count == 1


def test_quality_cli_propagates_failure(dup_lakehouse, monkeypatch, capsys):
    """Defect 5: cmd_quality must exit non-zero when a data-quality check fails."""
    from cengine.lakehouse.cli import cmd_quality
    monkeypatch.delenv("CENGINE_QUALITY_ALLOW_FAILURES", raising=False)
    rc = cmd_quality(types.SimpleNamespace(), dup_lakehouse)
    assert rc == 1
    # escape hatch still allows ad-hoc inspection to pass
    monkeypatch.setenv("CENGINE_QUALITY_ALLOW_FAILURES", "1")
    assert cmd_quality(types.SimpleNamespace(), dup_lakehouse) == 0


def test_bar_remediation_is_reversible(dup_lakehouse):
    """Dry-run reports the duplicate; --confirm compacts; --restore returns to the prior state."""
    import scripts.lakehouse_remediate_bars as rem
    mb = rem._market_bars_dir(dup_lakehouse)
    assert rem._report(mb)["duplicate_rows"] == 1
    parts_before = sorted(p.name for p in mb.rglob("*.parquet"))
    rc = rem._confirm(dup_lakehouse, mb)
    assert rc == 0 and rem._report(mb)["duplicate_rows"] == 0
    # find the run_tag and restore
    run_tag = next((dup_lakehouse.root / "_remediation_backup").iterdir()).name
    assert rem._restore(dup_lakehouse, run_tag) == 0
    assert rem._report(mb)["duplicate_rows"] == 1
    assert sorted(p.name for p in mb.rglob("*.parquet")) == parts_before
