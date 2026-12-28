"""§8 — capital-utilization analytics: how much of the account's equity is actually deployed over
the horizon, so under-deployment (the $821 pathology) is a reported, reconciled metric."""
from __future__ import annotations

from cengine.backtesting.reporting.schemas import EquityRecord
from cengine.backtesting.reporting.utilization import capital_utilization

MS = 10_000


def _rec(mv_dollars, eq_dollars, ts):
    return EquityRecord(
        timestamp_ns=ts, account_id="A", starting_equity_ticks=100 * MS,
        equity_ticks=int(eq_dollars * MS), cash_ticks=int((eq_dollars - mv_dollars) * MS),
        position_market_value_ticks=int(mv_dollars * MS),
        realized_pnl_ticks=0, unrealized_pnl_ticks=0,
        gross_exposure_ticks=int(mv_dollars * MS), drawdown=0.0)


def test_utilization_basic_fractions():
    # three sessions at 0%, 50%, 100% deployed
    recs = [_rec(0, 100, 1), _rec(50, 100, 2), _rec(100, 100, 3)]
    u = capital_utilization(recs)
    assert abs(u["mean_deployed_fraction"] - 0.5) < 1e-9
    assert abs(u["median_deployed_fraction"] - 0.5) < 1e-9
    assert abs(u["max_deployed_fraction"] - 1.0) < 1e-9
    assert u["n_sessions"] == 3


def test_utilization_flags_idle_sessions():
    # two fully-idle (0%) sessions out of four -> 50% idle
    recs = [_rec(0, 100, 1), _rec(0, 100, 2), _rec(40, 100, 3), _rec(60, 100, 4)]
    u = capital_utilization(recs, idle_threshold=0.01)
    assert abs(u["pct_sessions_idle"] - 0.5) < 1e-9
    assert abs(u["pct_sessions_active"] - 0.5) < 1e-9


def test_utilization_empty_is_defined_not_crash():
    u = capital_utilization([])
    assert u["n_sessions"] == 0
    assert u["mean_deployed_fraction"] is None   # undefined, never fabricated as 0
