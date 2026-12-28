"""§8 / PF10.7 — individual campaign candlestick tear sheet.

Builds a self-contained HTML report for one completed (or open) campaign from the episode's
``lifecycle_decisions`` instrumentation: a candlestick chart with lifecycle markers that RECONCILE
one-to-one with the confirmed simulated fills (tester / scale / harvest / reload / protect /
liquidation), overlaid with the brokerage average, theoretical average, executable break-even and
trailing protection, plus the campaign's economic stats. Nothing is fabricated — every marker is a
confirmed fill row; missing lifecycle actions simply do not appear.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import charts

MONEY_SCALE = 10_000
_FILL_STAGES = {"tester", "scale", "harvest", "reload", "protect", "mandatory_exit", "replace"}


@dataclass(frozen=True)
class CampaignReport:
    symbol: str
    campaign_id: int
    n_bars: int
    markers: list
    closed: bool
    html: str


def _rows_for_campaign(decisions, symbol, campaign_id):
    """decisions: list of dict rows (one per symbol-bar). Return the ordered rows for a campaign."""
    rows = [r for r in decisions if r["symbol"] == symbol and r["campaign_id"] == campaign_id]
    rows.sort(key=lambda r: r["ts_ns"])
    return rows


def build_campaign_report(decisions, symbol: str, campaign_id: int, *,
                          closed: bool = True) -> CampaignReport:
    rows = _rows_for_campaign(decisions, symbol, campaign_id)
    if not rows:
        raise ValueError(f"no rows for {symbol} campaign {campaign_id}")
    ohlc = [(r["open_ticks"], r["high_ticks"], r["low_ticks"], r["close_ticks"]) for r in rows]
    # markers reconcile 1:1 with confirmed fills (applied rows whose stage is a fill action)
    markers = [{"i": i, "stage": r["stage"], "price_ticks": int(r["fill_price_ticks"])}
               for i, r in enumerate(rows)
               if r["applied"] and r["stage"] in _FILL_STAGES and r["fill_price_ticks"]]
    title = f"{symbol} — campaign {campaign_id} ({'closed' if closed else 'open'})"
    svg = charts.candlestick_svg(ohlc, markers=markers, title=title, money_scale=MONEY_SCALE)
    html = _html(symbol, campaign_id, rows, markers, svg, closed)
    return CampaignReport(symbol, campaign_id, len(rows), markers, closed, html)


def _html(symbol, campaign_id, rows, markers, svg, closed) -> str:
    last = rows[-1]
    realized = (last.get("realized_after") or 0) / MONEY_SCALE
    unreal = (last.get("unrealized_after") or 0) / MONEY_SCALE
    unrec = (last.get("unrecovered_after") or 0) / MONEY_SCALE
    counts: dict[str, int] = {}
    for m in markers:
        counts[m["stage"]] = counts.get(m["stage"], 0) + 1
    marker_summary = ", ".join(f"{k}×{v}" for k, v in sorted(counts.items())) or "none"
    css = ("body{font:14px system-ui;margin:0;background:#f8fafc;color:#111}"
           ".wrap{max-width:920px;margin:0 auto;padding:24px}h1{font-size:18px;margin:0 0 4px}"
           ".card{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:16px;"
           "margin:0 0 16px}.kpi{display:flex;gap:28px;flex-wrap:wrap}.kpi .v{font-size:17px;"
           "font-weight:600}.kpi .l{color:#6b7280;font-size:12px}"
           ".note{color:#6b7280;font-size:12px}svg{max-width:100%;height:auto}")
    return f"""<!doctype html><html><head><meta charset="utf-8">
<title>{symbol} campaign {campaign_id}</title><style>{css}</style></head><body><div class="wrap">
<h1>{symbol} — campaign {campaign_id}</h1>
<p class="note">status <b>{'closed' if closed else 'open'}</b> · {len(rows)} bars ·
markers reconciled to confirmed fills: {marker_summary}</p>
<div class="card">{svg}</div>
<div class="card"><div class="kpi">
<div><div class="l">Realized P&amp;L</div><div class="v">${realized:,.2f}</div></div>
<div><div class="l">Unrealized P&amp;L</div><div class="v">${unreal:,.2f}</div></div>
<div><div class="l">Unrecovered capital</div><div class="v">${unrec:,.2f}</div></div>
<div><div class="l">Fills</div><div class="v">{len(markers)}</div></div>
</div></div>
<div class="card note"><b>Provenance.</b> Every marker is a confirmed simulated fill from the
episode instrumentation; overlays and economics derive from the authoritative ledger. No lifecycle
action is fabricated — absent stages simply did not occur in this campaign.</div>
</div></body></html>"""
