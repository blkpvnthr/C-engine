"""PF10.6 — institutional tear-sheet + artifact writer.

Writes the mandated versioned artifact directory from immutable simulation outputs: machine-readable
metrics + parquet tables, inline-SVG charts, and a self-contained, independently-viewable HTML tear
sheet (print-ready). Reports regenerate from the persisted artifacts without rerunning the sim.
Reporting is isolated from the simulation hot path and from live execution. PDF export requires a
renderer (weasyprint / headless Chrome) not installed here — see ``pdf_status`` in the manifest.

Nothing here fabricates data: every figure derives from the passed-in records / metrics.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from . import charts
from .metrics import MetricsReport, simple_returns
from .schemas import BacktestManifest, EquityRecord
from .utilization import capital_utilization

REPORTING_VERSION = "pf10.6"
MONEY_SCALE = 10_000


def _dollars(ticks):
    return None if ticks is None else ticks / MONEY_SCALE


def write_backtest_artifacts(run_dir, *, manifest: BacktestManifest, configuration: dict,
                             records: list[EquityRecord], metrics: MetricsReport,
                             trade_pnls=None, risk_events=None, decision_funnel=None) -> dict:
    """Write the full artifact directory and return a map of artifact name -> path."""
    run = Path(run_dir)
    (run / "charts").mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}

    def _write(name: str, text: str):
        p = run / name
        p.write_text(text)
        paths[name] = str(p)

    equity = [r.equity_ticks for r in records]
    drawdown = [r.drawdown for r in records]
    benchmark = ([r.benchmark_equity_ticks for r in records]
                 if records and records[0].benchmark_equity_ticks is not None else None)

    # machine-readable
    pdf_status = "unavailable: install weasyprint or a headless renderer to export PDF"
    _write("manifest.json", json.dumps({**manifest.to_dict(), "pdf_status": pdf_status}, indent=2))
    _write("configuration.json", json.dumps(configuration, indent=2))
    _write("metrics.json", json.dumps(metrics.to_dict(), indent=2))
    utilization = capital_utilization(records)
    _write("capital_utilization.json", json.dumps(utilization, indent=2))

    pd.DataFrame([r.to_dict() for r in records]).to_parquet(run / "equity.parquet")
    paths["equity.parquet"] = str(run / "equity.parquet")
    rets = simple_returns(equity) if len(equity) >= 2 else []
    pd.DataFrame({"ret": rets}).to_parquet(run / "returns.parquet")
    paths["returns.parquet"] = str(run / "returns.parquet")
    if benchmark is not None:
        pd.DataFrame({"benchmark_equity_ticks": benchmark}).to_parquet(run / "benchmark.parquet")
        paths["benchmark.parquet"] = str(run / "benchmark.parquet")
    if trade_pnls is not None:
        pd.DataFrame({"pnl_ticks": list(trade_pnls)}).to_parquet(run / "transactions.parquet")
        paths["transactions.parquet"] = str(run / "transactions.parquet")
    if risk_events:
        pd.DataFrame(list(risk_events)).to_parquet(run / "risk_events.parquet")
        paths["risk_events.parquet"] = str(run / "risk_events.parquet")
    if decision_funnel is not None:
        pd.DataFrame(list(decision_funnel)).to_parquet(run / "decision_funnel.parquet")
        paths["decision_funnel.parquet"] = str(run / "decision_funnel.parquet")

    # charts
    eq_svg = charts.equity_curve_svg(equity, benchmark, title="Account equity (money-ticks)")
    dd_svg = charts.drawdown_svg(drawdown)
    (run / "charts" / "equity_curve.svg").write_text(eq_svg)
    (run / "charts" / "drawdown.svg").write_text(dd_svg)
    paths["charts/equity_curve.svg"] = str(run / "charts" / "equity_curve.svg")
    paths["charts/drawdown.svg"] = str(run / "charts" / "drawdown.svg")

    _write("tearsheet.html",
           _html(manifest, metrics, eq_svg, dd_svg, records, pdf_status, utilization))
    return paths


def _metric_rows(m: MetricsReport):
    def fmt(v, pct=False):
        if v is None:
            return '<span class="undef">undefined</span>'
        return f"{v * 100:.2f}%" if pct else f"{v:.4f}"
    rows = [
        ("Total return", fmt(m.total_return, pct=True)),
        ("CAGR", fmt(m.cagr, pct=True)),
        ("Max drawdown", fmt(-m.max_drawdown, pct=True)),
        ("Volatility (ann.)", fmt(m.volatility, pct=True)),
        ("Sharpe", fmt(m.sharpe)),
        ("Sortino", fmt(m.sortino)),
        ("Calmar", fmt(m.calmar)),
        ("VaR 95%", fmt(m.value_at_risk_95, pct=True)),
        ("Expected shortfall 95%", fmt(m.expected_shortfall_95, pct=True)),
        ("Beta", fmt(m.beta)),
        ("Alpha (ann.)", fmt(m.alpha, pct=True)),
        ("Win rate", fmt(m.win_rate, pct=True)),
        ("Profit factor", fmt(m.profit_factor)),
        ("Expectancy", fmt(m.expectancy)),
        ("Observations", str(m.n_observations)),
    ]
    return "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in rows)


def _html(manifest: BacktestManifest, metrics: MetricsReport, eq_svg: str, dd_svg: str,
          records, pdf_status: str, utilization: dict | None = None) -> str:
    start = _dollars(manifest.starting_equity_ticks)
    end = _dollars(records[-1].equity_ticks) if records else None
    net = (end - start) if (start is not None and end is not None) else None
    util = utilization or {}
    mdf = util.get("mean_deployed_fraction")
    idle = util.get("pct_sessions_idle")
    util_v = "undefined" if mdf is None else f"{mdf * 100:.1f}%"
    idle_v = "undefined" if idle is None else f"{idle * 100:.1f}%"
    css = ("body{font:14px system-ui;margin:0;background:#f8fafc;color:#111}"
           ".wrap{max-width:860px;margin:0 auto;padding:24px}"
           "h1{font-size:20px;margin:0 0 2px}.sub{color:#6b7280;margin:0 0 16px}"
           ".card{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:16px;"
           "margin:0 0 16px}.kpi{display:flex;gap:24px;flex-wrap:wrap}"
           ".kpi div{min-width:120px}.kpi .v{font-size:18px;font-weight:600}.kpi .l{color:#6b7280;"
           "font-size:12px}table{border-collapse:collapse;width:100%}td{padding:4px 8px;"
           "border-bottom:1px solid #f1f5f9}td:last-child{text-align:right;font-variant-numeric:"
           "tabular-nums}.undef{color:#b45309}.note{color:#6b7280;font-size:12px}"
           "svg{max-width:100%;height:auto}"
           "@media print{body{background:#fff}.card{break-inside:avoid}}")
    return f"""<!doctype html><html><head><meta charset="utf-8">
<title>Tear sheet — {manifest.strategy} — {manifest.account_id}</title><style>{css}</style></head>
<body><div class="wrap">
<h1>{manifest.strategy} — {manifest.account_id}</h1>
<p class="sub">run {manifest.run_id} · status <b>{manifest.certification_status}</b> ·
commit {manifest.git_commit[:10]} · sim {manifest.simulation_contract_version} ·
report {REPORTING_VERSION}</p>
<div class="card"><div class="kpi">
<div><div class="l">Starting equity</div><div class="v">${start:,.2f}</div></div>
<div><div class="l">Ending equity</div><div class="v">${end:,.2f}</div></div>
<div><div class="l">Net P&amp;L</div><div class="v">${net:,.2f}</div></div>
<div><div class="l">Max drawdown</div><div class="v">{-metrics.max_drawdown * 100:.2f}%</div></div>
<div><div class="l">Mean capital deployed</div><div class="v">{util_v}</div></div>
<div><div class="l">Idle sessions</div><div class="v">{idle_v}</div></div>
</div></div>
<div class="card">{eq_svg}</div>
<div class="card">{dd_svg}</div>
<div class="card"><table>{_metric_rows(metrics)}</table></div>
<div class="card note"><b>Methodology &amp; provenance.</b> All figures derive from persisted sim
artifacts (equity.parquet / metrics.json) and regenerate without rerunning the simulation. Undefined
metrics are shown as such, never as zero. Money is integer money-ticks (10,000/$). PDF export:
{pdf_status}. <b>Certification:</b> {manifest.certification_status} — not an economic certification;
see PF12 for controlled, cost-realistic, out-of-sample validation. {manifest.notes}</div>
</div></body></html>"""
