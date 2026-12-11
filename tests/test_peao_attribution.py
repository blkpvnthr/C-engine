"""PEAO-M1 account performance attribution (directive §4).

Attribution reads an account's own genuine journal records (``portfolio_metrics`` equity
series + ``order_event`` + ``execution_update``) and produces normalized, honestly-bounded
performance metrics. The engine is decoupled from file I/O: it consumes already-parsed records
so every fixture here is hand-built and hand-verifiable.

The honesty gates are the point of these tests:

* no equity observations (e.g. account02, which has no local lakehouse) => ``INSUFFICIENT_DATA``;
* zero genuine closed round-trips => net expectancy is *withheld*, never reported as 0;
* a suspected UNRECORDED capital flow (a large equity discontinuity with no flow record — the
  account-funding step is a deposit, not a +100,000% return) => a naive TWR across the
  discontinuity is withheld and the flow is surfaced, not silently booked as performance.
"""

from __future__ import annotations

import pytest

from cengine.peao.attribution import AttributionStatus, attribute_account

PRICE_SCALE = 10_000  # ticks per dollar (cengine DEFAULT_PRICE_SCALE)


def _pm(equity_ticks: int, ts_ns: int, *, gross_ticks: int = 0, realized_ticks: int = 0) -> dict:
    return {
        "kind": "portfolio_metrics",
        "payload": {
            "equity_ticks": equity_ticks,
            "gross_exposure_ticks": gross_ticks,
            "realized_pnl_ticks": realized_ticks,
            "timestamp_ns": ts_ns,
        },
    }


def test_no_equity_observations_is_insufficient_data() -> None:
    # account02 reality: no local journal / no portfolio_metrics.
    report = attribute_account("account02", records=[], price_scale=PRICE_SCALE)
    assert report.status is AttributionStatus.INSUFFICIENT_DATA
    assert report.data_available is False
    assert report.account_id == "account02"
    assert report.time_weighted_return is None
    assert report.net_expectancy_per_trade is None


def test_clean_equity_series_computes_twr_and_drawdown() -> None:
    # $10,000 -> $10,100 -> $10,050 -> $10,200. No suspected flows (all steps small).
    recs = [
        _pm(100_000_000, 1),
        _pm(101_000_000, 2),
        _pm(100_500_000, 3),
        _pm(102_000_000, 4),
    ]
    report = attribute_account("account01", records=recs, price_scale=PRICE_SCALE)
    assert report.status is AttributionStatus.OK
    assert report.data_available is True
    assert report.observations == 4
    assert report.begin_equity == pytest.approx(10_000.0)
    assert report.end_equity == pytest.approx(10_200.0)
    assert report.peak_equity == pytest.approx(10_200.0)
    # No recorded flows => TWR equals the simple return here.
    assert report.time_weighted_return == pytest.approx(0.02, rel=1e-9)
    assert report.simple_return == pytest.approx(0.02, rel=1e-9)
    # Max drawdown: peak 10,100 -> trough 10,050 = -0.4950...%
    assert report.max_drawdown == pytest.approx((10_050.0 - 10_100.0) / 10_100.0, rel=1e-9)


def test_zero_closed_trades_withholds_net_expectancy() -> None:
    # realized_pnl stays 0 throughout (the real account01 reality) => no closed round-trips.
    recs = [_pm(100_000_000, 1), _pm(100_500_000, 2)]
    report = attribute_account("account01", records=recs, price_scale=PRICE_SCALE)
    assert report.closed_trade_count == 0
    assert report.net_expectancy_per_trade is None
    assert any("closed" in n.lower() for n in report.notes)


def test_suspected_unrecorded_flow_withholds_naive_twr() -> None:
    # $10 funding bootstrap -> $10,000 is a +99,900% single step: a DEPOSIT, not performance.
    # With no flow record supplied, a naive TWR across it must be withheld and the flow surfaced.
    recs = [
        _pm(100_000, 1),          # $10.00 bootstrap
        _pm(100_000_000, 2),      # $10,000.00 after funding
        _pm(100_500_000, 3),      # $10,050.00
    ]
    report = attribute_account("account01", records=recs, price_scale=PRICE_SCALE)
    assert report.suspected_unrecorded_flows >= 1
    assert report.time_weighted_return is None
    assert report.status is AttributionStatus.PARTIAL
    assert any("flow" in n.lower() for n in report.notes)


def test_suspected_flow_still_reports_trustworthy_post_flow_window() -> None:
    # $10 bootstrap -> $10,000 (funding flow at index 1) -> $10,050 -> $10,100.
    # The overall TWR is withheld, but the largest flow-free sub-window ([10000, 10050, 10100])
    # is trustworthy and must be measured: $10,000 -> $10,100 = +1.0%.
    recs = [
        _pm(100_000, 1),
        _pm(100_000_000, 2),
        _pm(100_500_000, 3),
        _pm(101_000_000, 4),
    ]
    report = attribute_account("account01", records=recs, price_scale=PRICE_SCALE)
    assert report.time_weighted_return is None  # overall still withheld
    assert report.trustworthy_window_observations == 3
    assert report.trustworthy_window_return == pytest.approx(0.01, rel=1e-9)
    assert report.trustworthy_window_begin_equity == pytest.approx(10_000.0)
    assert report.trustworthy_window_end_equity == pytest.approx(10_100.0)


def test_order_fill_rejection_counts_and_fill_rate() -> None:
    recs = [
        _pm(100_000_000, 1),
        _pm(100_200_000, 2),
        {"kind": "order_event", "payload": {"event": "created", "client_order_id": "a"}},
        {"kind": "order_event", "payload": {"event": "created", "client_order_id": "b"}},
        {"kind": "order_event", "payload": {"event": "rejected", "client_order_id": "b"}},
        {"kind": "execution_update", "payload": {"client_order_id": "a", "status": "filled",
                                                  "cumulative_filled_quantity": 5}},
    ]
    report = attribute_account("account01", records=recs, price_scale=PRICE_SCALE)
    assert report.order_count == 2
    assert report.rejection_count == 1
    assert report.fill_count == 1
    assert report.fill_rate == pytest.approx(0.5)
