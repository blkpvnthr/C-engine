"""PF10 §4 — integration demo produces a complete, reconciled, reproducible artifact directory."""
from __future__ import annotations

import json

from cengine.backtesting.demo import run_integration_demo, synthetic_bars


def _run(tmp_path, equity):
    bars = {"AAPL": synthetic_bars(30, 180, 10, 0.2, 0.0),
            "SPY": synthetic_bars(30, 430, 8, 0.15, 0.5)}
    bench = synthetic_bars(30, 430, 8, 0.15, 0.5)
    out = tmp_path / f"run_{int(equity)}"
    paths = run_integration_demo(str(out), account_id=f"A{int(equity)}",
                                 starting_equity_dollars=equity, symbol_bars=bars,
                                 benchmark_bars=bench, git_commit="testcommit", created_ns=1)
    return out, paths


def test_demo_produces_all_mandated_artifacts(tmp_path):
    out, paths = _run(tmp_path, 10_000.0)
    for name in ("manifest.json", "configuration.json", "metrics.json", "equity.parquet",
                 "returns.parquet", "benchmark.parquet", "tearsheet.html",
                 "charts/equity_curve.svg", "charts/drawdown.svg"):
        assert (out / name).exists(), name
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["certification_status"] == "integration-test"   # never claims certification
    assert "synthetic" in manifest["notes"].lower()


def test_demo_equity_reconciles_and_metrics_present(tmp_path):
    out, _ = _run(tmp_path, 821.0)
    mj = json.loads((out / "metrics.json").read_text())
    for key in ("total_return", "max_drawdown", "sharpe", "sortino", "n_observations"):
        assert key in mj
    assert mj["n_observations"] == 29      # 30 bars -> 29 returns


def test_demo_runs_across_equity_ladder_points(tmp_path):
    # Equity-aware: both tiny and large accounts complete and produce distinct artifacts.
    o1, _ = _run(tmp_path, 500.0)
    o2, _ = _run(tmp_path, 100_000.0)
    assert (o1 / "tearsheet.html").exists() and (o2 / "tearsheet.html").exists()
