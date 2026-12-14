"""§8 — individual campaign candlestick tear sheet: markers reconcile 1:1 with confirmed fills,
nothing fabricated, self-contained HTML."""
from __future__ import annotations

from cengine.backtesting.reporting import charts
from cengine.backtesting.reporting.campaign_report import build_campaign_report


def test_candlestick_svg_renders_candles_and_markers():
    ohlc = [(100_0000, 102_0000, 99_0000, 101_0000),
            (101_0000, 105_0000, 100_0000, 104_0000),
            (104_0000, 104_0000, 98_0000, 99_0000)]
    svg = charts.candlestick_svg(
        ohlc, markers=[{"i": 0, "stage": "tester", "price_ticks": 101_0000},
                       {"i": 2, "stage": "protect", "price_ticks": 99_0000}],
        overlays={"theoretical_average": [100_0000, 100_5000, 101_0000]})
    assert "<rect" in svg and svg.count("<circle") == 2          # two fill markers
    assert "$" in svg                                            # dollar axis labels


def _decisions():
    # one campaign: tester (applied), hold (not applied), harvest (applied), protect-close (applied)
    base = dict(symbol="NVDA", campaign_id=0, open_ticks=100_0000, high_ticks=100_0000,
                low_ticks=100_0000, close_ticks=100_0000, realized_after=0, unrealized_after=0,
                unrecovered_after=0)
    return [
        {**base, "ts_ns": 1, "stage": "tester", "action": "add", "applied": True,
         "fill_price_ticks": 100_0000},
        {**base, "ts_ns": 2, "stage": "hold", "action": "hold", "applied": False,
         "fill_price_ticks": 0},
        {**base, "ts_ns": 3, "stage": "harvest", "action": "trim", "applied": True,
         "fill_price_ticks": 110_0000},
        {**base, "ts_ns": 4, "stage": "protect", "action": "liquidate", "applied": True,
         "fill_price_ticks": 108_0000, "realized_after": 50_000},
    ]


def test_campaign_report_markers_reconcile_with_fills(tmp_path):
    rep = build_campaign_report(_decisions(), "NVDA", 0, closed=True)
    # exactly 3 applied fill rows -> 3 markers, no fabricated actions
    assert len(rep.markers) == 3
    assert {m["stage"] for m in rep.markers} == {"tester", "harvest", "protect"}
    assert rep.n_bars == 4
    out = tmp_path / "nvda_campaign.html"
    out.write_text(rep.html)
    assert "<svg" in rep.html and "campaign 0" in rep.html
    assert "closed" in rep.html


def test_campaign_report_does_not_fabricate_absent_stages():
    # a campaign that only ever did a tester entry -> only one marker, no scale/harvest invented
    rows = [{"symbol": "AAPL", "campaign_id": 0, "ts_ns": 1, "stage": "tester", "action": "add",
             "applied": True, "fill_price_ticks": 50_0000, "open_ticks": 50_0000,
             "high_ticks": 51_0000, "low_ticks": 49_0000, "close_ticks": 50_5000,
             "realized_after": 0, "unrealized_after": 0, "unrecovered_after": 0}]
    rep = build_campaign_report(rows, "AAPL", 0, closed=False)
    assert len(rep.markers) == 1 and rep.markers[0]["stage"] == "tester"
    assert "open" in rep.html
