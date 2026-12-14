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


def _wrap(width, height, body, extra_css="") -> str:
    css = (".t{font:600 13px system-ui;fill:#111}.s{font:11px system-ui;fill:#6b7280}"
           "svg{background:#fff}" + extra_css)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="{width}" height="{height}" role="img"><style>{css}</style>{body}</svg>')
