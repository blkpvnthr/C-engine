"""PF10.6 — tear-sheet artifact production, reconciliation, and reproducibility."""
from __future__ import annotations

import json

import pandas as pd

from cengine.backtesting.reporting import metrics as m
from cengine.backtesting.reporting.equity import EquityReconciliationError, EquityRecorder
from cengine.backtesting.reporting.schemas import BacktestManifest
from cengine.backtesting.reporting.tearsheet import write_backtest_artifacts

MONEY = 10_000


def _recorder():
    rec = EquityRecorder("E06_$10k", starting_equity_ticks=10_000 * MONEY)
    curve = [10_000, 10_500, 10_200, 11_000, 10_800]      # dollars
    for i, eq in enumerate(curve):
        cash = (eq // 2) * MONEY
        mkt = eq * MONEY - cash
        rec.record(timestamp_ns=i + 1, cash_ticks=cash, position_market_value_ticks=mkt,
                   realized_pnl_ticks=0, unrealized_pnl_ticks=(eq - 10_000) * MONEY,
                   gross_exposure_ticks=mkt, benchmark_equity_ticks=(10_000 + i * 50) * MONEY)
    return rec


def test_equity_recorder_reconciles_and_flags_mismatch():
    rec = _recorder()
    assert len(rec.records) == 5
    assert rec.records[-1].equity_ticks == 10_800 * MONEY
    bad = rec.records[0]
    import pytest
    with pytest.raises(EquityReconciliationError):
        # fabricate an inconsistent record and reconcile it
        from dataclasses import replace
        EquityRecorder.reconcile(replace(bad, equity_ticks=bad.equity_ticks + 1))


def test_write_artifacts_produces_mandated_files(tmp_path):
    rec = _recorder()
    report = m.compute_report(rec.equity_series(), periods_per_year=252, years=1.0,
                              benchmark_equity=rec.benchmark_series())
    manifest = BacktestManifest(
        run_id="demo-run", created_ns=1, git_commit="deadbeefcafe", strategy="profit-funded",
        account_id=rec.account_id, starting_equity_ticks=rec.starting_equity_ticks,
        n_equity_points=len(rec.records), simulation_contract_version="pf10.v1",
        reporting_version="pf10.6", certification_status="integration-test")
    write_backtest_artifacts(
        tmp_path, manifest=manifest, configuration={"universe": ["AAPL", "SPY"]},
        records=rec.records, metrics=report, trade_pnls=[10.0, -5.0, 20.0])

    for name in ("manifest.json", "configuration.json", "metrics.json", "equity.parquet",
                 "returns.parquet", "benchmark.parquet", "tearsheet.html",
                 "charts/equity_curve.svg", "charts/drawdown.svg"):
        assert (tmp_path / name).exists(), name

    html = (tmp_path / "tearsheet.html").read_text()
    assert "<svg" in html and "Account equity" in html
    assert "integration-test" in html          # certification status surfaced honestly


def test_metrics_reproducible_from_persisted_artifacts(tmp_path):
    rec = _recorder()
    report = m.compute_report(rec.equity_series(), periods_per_year=252, years=1.0)
    manifest = BacktestManifest(
        run_id="r", created_ns=1, git_commit="abc", strategy="s", account_id=rec.account_id,
        starting_equity_ticks=rec.starting_equity_ticks, n_equity_points=len(rec.records),
        simulation_contract_version="pf10.v1", reporting_version="pf10.6",
        certification_status="integration-test")
    write_backtest_artifacts(tmp_path, manifest=manifest, configuration={}, records=rec.records,
                             metrics=report)
    # regenerate metrics from the persisted equity.parquet alone — must match metrics.json
    eq = pd.read_parquet(tmp_path / "equity.parquet")["equity_ticks"].tolist()
    regenerated = m.compute_report(eq, periods_per_year=252, years=1.0).to_dict()
    persisted = json.loads((tmp_path / "metrics.json").read_text())
    assert regenerated == persisted
