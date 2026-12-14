"""§9 — campaign-level financial metrics: each completed round-trip campaign's net realized P&L is
captured and fed to the metrics engine, so win_rate / profit_factor / payoff_ratio / expectancy are
defined (not silently None) whenever campaigns actually close."""
from __future__ import annotations

import json

from cengine.backtesting.demo import run_integration_demo, synthetic_bars
from cengine.profit_funded.simulation.contracts import BarEvent


def _down_only(n):
    # every bar closes BELOW its open -> never an up-day -> no tester entry -> no campaigns
    out = []
    for i in range(n):
        o = 1_000_000 - i * 1000
        c = o - 500
        out.append(BarEvent(ts_ns=i + 1, open_ticks=o, high_ticks=o + 200,
                            low_ticks=c - 200, close_ticks=c, volume=1000))
    return out


def test_closed_campaigns_populate_trade_metrics(tmp_path):
    # Oscillating series -> protective exits close campaigns -> completed round-trips exist.
    bars = {"AAPL": synthetic_bars(60, 180, 40, 0.0, 0.0),
            "SPY": synthetic_bars(60, 300, 60, 0.0, 1.0)}
    out = tmp_path / "campaigns"
    paths = run_integration_demo(str(out), account_id="C", starting_equity_dollars=50_000.0,
                                 symbol_bars=bars, benchmark_bars=synthetic_bars(60, 300, 60, 0, 1),
                                 git_commit="c", created_ns=1)
    mj = json.loads((out / "metrics.json").read_text())
    # transactions.parquet is written when campaign P&Ls exist
    assert "transactions.parquet" in paths
    # with completed campaigns, trade-level metrics are no longer None
    assert mj["win_rate"] is not None
    assert mj["profit_factor"] is not None
    assert mj["expectancy"] is not None


def test_no_campaigns_keeps_metrics_undefined(tmp_path):
    # A down-only series never triggers an entry -> no campaigns -> metrics honestly undefined.
    down = _down_only(10)
    out = tmp_path / "nocampaign"
    run_integration_demo(str(out), account_id="N", starting_equity_dollars=1_000.0,
                         symbol_bars={"X": down}, benchmark_bars=down, git_commit="c", created_ns=1)
    mj = json.loads((out / "metrics.json").read_text())
    assert mj["win_rate"] is None          # undefined, never fabricated
    assert mj["profit_factor"] is None
