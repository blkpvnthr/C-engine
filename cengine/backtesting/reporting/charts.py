"""PF10.6 — self-contained inline-SVG charts (no external plotting dependency).

matplotlib/plotly are not installed in this environment, so charts are rendered as inline SVG that
embeds directly in the HTML tear sheet (zoomable, archival, dependency-free). GLACIAL (PF14) will
layer TradingView Lightweight Charts for the frontend; these SVGs are the local/offline artifact.
"""
from __future__ import annotations


def _polyline(values, width, height, pad, *, baseline_zero=False):
    if not values:
        return "", 0.0, 0.0
    lo = min(values + ([0.0] if baseline_zero else []))
    hi = max(values + ([0.0] if baseline_zero else []))
    span = (hi - lo) or 1.0
    n = len(values)
    xs = (width - 2 * pad) / max(1, n - 1)
    pts = []
    for i, v in enumerate(values):
        x = pad + i * xs
        y = height - pad - (v - lo) / span * (height - 2 * pad)
        pts.append(f"{x:.2f},{y:.2f}")
    return " ".join(pts), lo, hi


def equity_curve_svg(equity, benchmark=None, *, width=720, height=260, pad=32,
                     title="Account equity") -> str:
    """Line chart of account equity (and optional benchmark), normalized per series."""
    eq = [float(x) for x in equity]
    body = [f'<text x="{pad}" y="18" class="t">{title}</text>']
    pts, lo, hi = _polyline(eq, width, height, pad)
    body.append(f'<polyline points="{pts}" class="eq"/>')
    if benchmark:
        bpts, _, _ = _polyline([float(x) for x in benchmark], width, height, pad)
        body.append(f'<polyline points="{bpts}" class="bench"/>')
    body.append(f'<text x="{pad}" y="{height - 6}" class="s">min {lo:,.0f}</text>')
    body.append(f'<text x="{width - pad - 90}" y="{height - 6}" class="s">max {hi:,.0f}</text>')
    return _wrap(width, height, "\n".join(body),
                 extra_css=".eq{fill:none;stroke:#2563eb;stroke-width:2}"
                           ".bench{fill:none;stroke:#9ca3af;stroke-width:1.5;stroke-dasharray:4 3}")


def drawdown_svg(drawdowns, *, width=720, height=140, pad=28, title="Drawdown") -> str:
    """Underwater chart: drawdown fractions (<= 0) filled below zero."""
    dd = [float(x) for x in drawdowns]
    body = [f'<text x="{pad}" y="16" class="t">{title}</text>']
    pts, lo, _ = _polyline(dd, width, height, pad, baseline_zero=True)
    if pts:
        first_x = pts.split()[0].split(",")[0]
        last_x = pts.split()[-1].split(",")[0]
        zero_y = height - pad - (0 - lo) / ((0 - lo) or 1.0) * (height - 2 * pad)
        area = f"{first_x},{zero_y:.2f} {pts} {last_x},{zero_y:.2f}"
        body.append(f'<polygon points="{area}" class="ddfill"/>')
        body.append(f'<polyline points="{pts}" class="dd"/>')
    body.append(f'<text x="{pad}" y="{height - 6}" class="s">max dd {min(dd) * 100:.1f}%</text>'
                if dd else "")
    return _wrap(width, height, "\n".join(body),
                 extra_css=".dd{fill:none;stroke:#dc2626;stroke-width:1.5}"
                           ".ddfill{fill:#fee2e2;stroke:none}")


_MARKER_STYLE = {
    "tester": ("#2563eb", "T"), "scale": ("#1d4ed8", "S"), "harvest": ("#16a34a", "H"),
    "reload": ("#7c3aed", "R"), "protect": ("#dc2626", "P"), "mandatory_exit": ("#991b1b", "X"),
    "liquidate": ("#dc2626", "L"), "replace": ("#d97706", "O"),
}


def candlestick_svg(ohlc, *, markers=None, overlays=None, width=860, height=360, pad=40,
                    money_scale=10_000, title="Campaign") -> str:
    """§8 — campaign candlestick with lifecycle markers and overlay price lines.

    ``ohlc``     : list of (open, high, low, close) in money-ticks.
    ``markers``  : list of {"i": bar_index, "stage": str, "price_ticks": int} — each MUST
                   reconcile with a confirmed simulated fill (caller-guaranteed; nothing invented).
    ``overlays`` : dict label -> list of price-ticks (same length as ohlc; None entries skipped),
                   e.g. brokerage average / theoretical average / executable break-even / trailing.
    Dollar Y-axis + bar-index X-axis are labeled.
    """
    markers = markers or []
    overlays = overlays or {}
    if not ohlc:
        return _wrap(width, height, '<text x="40" y="40" class="t">no bars</text>')
    highs = [b[1] for b in ohlc]
    lows = [b[2] for b in ohlc]
    series_vals = [v for s in overlays.values() for v in s if v is not None]
    lo = min(lows + series_vals)
    hi = max(highs + series_vals)
    span = (hi - lo) or 1.0
    n = len(ohlc)
    plot_w = width - 2 * pad
    step = plot_w / max(1, n)
    cw = max(1.0, step * 0.6)

    def y(v):
        return height - pad - (v - lo) / span * (height - 2 * pad)

    def x(i):
        return pad + i * step + step / 2

    body = [f'<text x="{pad}" y="18" class="t">{title}</text>']
    # Y dollar grid (4 ticks)
    for k in range(5):
        v = lo + span * k / 4
        yy = y(v)
        body.append(f'<line x1="{pad}" y1="{yy:.1f}" x2="{width - pad}" y2="{yy:.1f}" '
                    f'class="grid"/>')
        body.append(f'<text x="4" y="{yy + 3:.1f}" class="s">${v / money_scale:,.2f}</text>')
    # candles
    for i, (o, h, lo_, c) in enumerate(ohlc):
        cx = x(i)
        up = c >= o
        cls = "up" if up else "dn"
        body.append(f'<line x1="{cx:.1f}" y1="{y(h):.1f}" x2="{cx:.1f}" y2="{y(lo_):.1f}" '
                    f'class="wick {cls}"/>')
        top, bot = (c, o) if up else (o, c)
        bh = max(1.0, y(bot) - y(top))
        body.append(f'<rect x="{cx - cw / 2:.1f}" y="{y(top):.1f}" width="{cw:.1f}" '
                    f'height="{bh:.1f}" class="body {cls}"/>')
    # overlay lines
    ocolors = {"brokerage_average": "#0ea5e9", "theoretical_average": "#f59e0b",
               "executable_break_even": "#10b981", "trailing_protection": "#ef4444"}
    for label, series in overlays.items():
        pts = [f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(series) if v is not None]
        if len(pts) >= 2:
            col = ocolors.get(label, "#6b7280")
            body.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{col}" '
                        f'stroke-width="1.3" stroke-dasharray="3 2"/>')
    # markers (reconciled to fills)
    for m in markers:
        col, glyph = _MARKER_STYLE.get(m["stage"], ("#374151", "?"))
        mx, my = x(m["i"]), y(m["price_ticks"])
        body.append(f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="6" fill="{col}" '
                    f'fill-opacity="0.85"/>')
        body.append(f'<text x="{mx:.1f}" y="{my + 3:.1f}" class="m">{glyph}</text>')
    body.append(f'<text x="{pad}" y="{height - 6}" class="s">bars 0..{n - 1}</text>')
    css = (".up{stroke:#16a34a}.dn{stroke:#dc2626}.body.up{fill:#16a34a}.body.dn{fill:#dc2626}"
           ".wick{stroke-width:1}.grid{stroke:#eef2f7;stroke-width:1}"
           ".m{font:700 8px system-ui;fill:#fff;text-anchor:middle}")
    return _wrap(width, height, "\n".join(body), extra_css=css)


def _wrap(width, height, body, extra_css="") -> str:
    css = (".t{font:600 13px system-ui;fill:#111}.s{font:11px system-ui;fill:#6b7280}"
           "svg{background:#fff}" + extra_css)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="{width}" height="{height}" role="img"><style>{css}</style>{body}</svg>')
