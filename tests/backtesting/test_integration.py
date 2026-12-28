"""Integration audit — one analytics engine feeds reporting + certification + the equity schema,
and the backtester's decision layer is mode-invariant (production-parity)."""
from __future__ import annotations

from cengine.backtesting.reporting import metrics as m
from cengine.backtesting.reporting.schemas import EquityRecord
from cengine.certification.gates import evaluate_gates
from cengine.profit_funded import (
    MONEY_SCALE,
    ActionType,
    CounterfactualEvaluator,
    DecisionContext,
    Fill,
    PositionLedger,
    ProposedAction,
)
from cengine.quantity import Quantity


def _t(d):
    return int(round(d * MONEY_SCALE))


# ----------------------------------------- §5 one metrics engine feeds certification gates
def test_metrics_report_feeds_certification_gates():
    eq = [10_000.0, 10_800.0, 10_500.0, 11_500.0]
    report = m.compute_report(eq, periods_per_year=252, years=1.0)
    cert = report.to_certification_metrics()
    # The canonical tear-sheet engine produces exactly the keys the economic gates consume.
    assert {"sharpe", "profit_factor", "win_rate", "max_drawdown", "net_expectancy"} <= set(cert)
    result = evaluate_gates(cert, n_trades=0, effective_sample=None,
                            beats_buy_and_hold=None, beats_random_placebo=None)
    assert set(result) >= {"passed", "insufficient", "failures"}
    assert result["insufficient"]  # 0 trades -> honestly insufficient, not a silent pass


# ----------------------------------------- §5 equity records map onto the existing schema
def test_equity_record_maps_to_account_snapshots_columns():
    rec = EquityRecord(
        timestamp_ns=42, account_id="account01", starting_equity_ticks=_t(10_000),
        equity_ticks=_t(10_500), cash_ticks=_t(4_000),
        position_market_value_ticks=_t(6_500), realized_pnl_ticks=_t(100),
        unrealized_pnl_ticks=_t(400), gross_exposure_ticks=_t(6_500), drawdown=0.0)
    row = rec.to_account_snapshot_row()
    # exactly the account_snapshots columns (cengine/persistence/schema.py)
    assert set(row) == {"account_key", "as_of_ns", "cash_ticks", "buying_power_ticks",
                        "equity_ticks", "realized_pnl_ticks", "intraday_pnl_ticks"}
    assert row["equity_ticks"] == _t(10_500)
    assert row["intraday_pnl_ticks"] == _t(400)   # unrealized maps to intraday mark-to-market


# ----------------------------------------- §4 production parity: mode-invariant decisions
def _fills():
    return [Fill("b1", 1, "buy", Quantity.from_shares(10), _t(10)),
            Fill("b2", 2, "buy", Quantity.from_shares(5), _t(12)),
            Fill("s1", 3, "sell", Quantity.from_shares(4), _t(15))]


def test_decision_layer_is_mode_invariant():
    """Two operating modes that reach the same economic state by different paths (incremental apply
    vs from_events replay) must produce IDENTICAL CTE decisions — the backtester uses the SAME
    production decision components, not simplified substitutes."""
    mode_a = PositionLedger("AAPL")
    for f in _fills():
        mode_a.apply(f)
    mode_b = PositionLedger.from_events("AAPL", _fills())

    assert mode_a.state_snapshot() == mode_b.state_snapshot()

    cte = CounterfactualEvaluator()
    ctx = DecisionContext(mark_price_ticks=_t(16), available_cash_ticks=_t(10_000),
                          expected_return_per_share_ticks=_t(0.5), tail_loss_fraction=0.1)
    for action in (ProposedAction(ActionType.ADD, Quantity.from_shares(3)),
                   ProposedAction(ActionType.TRIM, Quantity.from_shares(2)),
                   ProposedAction(ActionType.LIQUIDATE)):
        ra = cte.evaluate(mode_a, ctx, action)
        rb = cte.evaluate(mode_b, ctx, action)
        assert ra.improves == rb.improves
        assert ra.projected.decision_score_ticks == rb.projected.decision_score_ticks
        assert ra.projected.theoretical_average_ticks == rb.projected.theoretical_average_ticks
