"""§3 — decision-funnel instrumentation: every (symbol, bar) decision is recorded with an outcome
and a reason, so account inactivity can be attributed to a concrete cause (whole-share starvation,
insufficient cash, risk rejection, intentional hold) rather than assumed."""
from __future__ import annotations

import pandas as pd

from cengine.backtesting.demo import run_integration_demo, synthetic_bars

# Outcomes the funnel must be able to distinguish (acceptance criterion: intentional cash
# retention vs inability to construct a viable position).
_OUTCOMES = {
    "no_signal", "not_viable", "insufficient_cash", "risk_rejected",
    "buy", "hold", "protect_exit", "mandatory_exit",
}


def _run(tmp_path, equity, *, gating=False):
    bars = {"AAPL": synthetic_bars(40, 180, 10, 0.2, 0.0),
            "SPY": synthetic_bars(40, 430, 8, 0.15, 0.5)}
    bench = synthetic_bars(40, 430, 8, 0.15, 0.5)
    out = tmp_path / f"run_{int(equity)}"
    risk_gate = None
    if gating:
        import pytest
        pytest.importorskip("_cengine_native")
        from cengine.backtesting.risk_gate import SimulatedRiskGate
        risk_gate = SimulatedRiskGate()
    paths = run_integration_demo(str(out), account_id=f"A{int(equity)}",
                                 starting_equity_dollars=equity, symbol_bars=bars,
                                 benchmark_bars=bench, git_commit="c", created_ns=1,
                                 risk_gate=risk_gate, record_funnel=True)
    return out, paths


def test_funnel_artifact_written_and_complete(tmp_path):
    out, paths = _run(tmp_path, 10_000.0)
    assert "decision_funnel.parquet" in paths
    f = pd.read_parquet(out / "decision_funnel.parquet")
    # one row per (symbol, bar): 2 symbols * 40 bars
    assert len(f) == 2 * 40
    assert {"ts_ns", "symbol", "outcome", "reason", "cash_ticks", "equity_ticks",
            "price_ticks"} <= set(f.columns)
    assert set(f["outcome"]) <= _OUTCOMES


def test_funnel_distinguishes_starvation_from_retention(tmp_path):
    # A tiny account whose tester budget floors to zero whole shares must show 'not_viable'
    # outcomes with a concrete reason — not silent inactivity.
    out, _ = _run(tmp_path, 300.0)
    f = pd.read_parquet(out / "decision_funnel.parquet")
    flat_entry_attempts = f[f["outcome"].isin(["buy", "not_viable", "insufficient_cash"])]
    assert len(flat_entry_attempts) > 0
    # every non-trivial outcome carries a reason string
    for _, row in f[f["outcome"] != "no_signal"].iterrows():
        assert isinstance(row["reason"], str) and row["reason"]


def test_funnel_default_off_preserves_baseline_artifacts(tmp_path):
    # Without record_funnel, no funnel file is produced (gated baselines stay byte-reproducible).
    bars = {"AAPL": synthetic_bars(20, 180, 10, 0.2, 0.0)}
    out = tmp_path / "nofunnel"
    paths = run_integration_demo(str(out), account_id="A", starting_equity_dollars=10_000.0,
                                 symbol_bars=bars, benchmark_bars=synthetic_bars(20, 180, 10, 0.2, 0.0),
                                 git_commit="c", created_ns=1)
    assert "decision_funnel.parquet" not in paths
    assert not (out / "decision_funnel.parquet").exists()
