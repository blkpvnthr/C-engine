"""PF10.5 / §16 — financial-performance metrics engine.

Pure, deterministic metric functions over an equity curve, a return series, a benchmark series and
completed-trade P&Ls. Conventions (documented, not silently assumed):

- Returns are SIMPLE per-period returns unless stated. ``periods_per_year`` (ppy) sets annualization
  (252 trading days by default); volatility and ratios scale by ``sqrt(ppy)``, drifts by ``ppy``.
- ``risk_free_annual`` / ``mar_annual`` are annual rates, converted to per-period by ``/ppy``.
- Sample statistics use ``ddof=1``. A metric that is statistically UNDEFINED (too few observations,
  zero dispersion, no losses, ...) returns ``None`` — never a silent ``0`` (§16 discipline).

Validated against independent hand-computed fixtures in ``tests/backtesting/test_metrics.py`` before
being wired to historical simulations. Richer §16 metrics (Omega, Ulcer, PSR/DSR, capture ratios)
build on these primitives and are added as needed.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np

UNDEFINED = None


# ------------------------------------------------------------------- returns
def simple_returns(equity) -> list[float]:
    eq = [float(x) for x in equity]
    out = []
    for a, b in zip(eq[:-1], eq[1:], strict=True):
        if a <= 0:
            raise ValueError("equity values must be positive to compute returns")
        out.append(b / a - 1.0)
    return out


def total_return(equity):
    eq = [float(x) for x in equity]
    if len(eq) < 2 or eq[0] <= 0:
        return UNDEFINED
    return eq[-1] / eq[0] - 1.0


def cagr(equity, years: float):
    eq = [float(x) for x in equity]
    if len(eq) < 2 or years <= 0 or eq[0] <= 0 or eq[-1] <= 0:
        return UNDEFINED
    return (eq[-1] / eq[0]) ** (1.0 / years) - 1.0


# ------------------------------------------------------------------ drawdown
def drawdown_series(equity) -> list[float]:
    eq = [float(x) for x in equity]
    out = []
    peak = eq[0] if eq else 0.0
    for x in eq:
        peak = max(peak, x)
        out.append((x - peak) / peak if peak > 0 else 0.0)
    return out


def max_drawdown(equity) -> float:
    dd = drawdown_series(equity)
    return float(-min(dd)) if dd else 0.0


def average_drawdown(equity) -> float:
    dd = [d for d in drawdown_series(equity) if d < 0]
    return float(-np.mean(dd)) if dd else 0.0


# ---------------------------------------------------------- volatility / risk
def volatility(returns, periods_per_year: int = 252):
    r = np.asarray(returns, dtype=float)
    if r.size < 2:
        return UNDEFINED
    return float(np.std(r, ddof=1) * math.sqrt(periods_per_year))


def downside_deviation(returns, mar_annual: float = 0.0, periods_per_year: int = 252):
    r = np.asarray(returns, dtype=float)
    if r.size == 0:
        return UNDEFINED
    mar = mar_annual / periods_per_year
    downside = np.minimum(0.0, r - mar)
    return float(math.sqrt(np.mean(downside ** 2)) * math.sqrt(periods_per_year))


def value_at_risk(returns, level: float = 0.05):
    r = np.asarray(returns, dtype=float)
    if r.size == 0:
        return UNDEFINED
    return float(np.quantile(r, level))


def expected_shortfall(returns, level: float = 0.05):
    r = np.sort(np.asarray(returns, dtype=float))
    if r.size == 0:
        return UNDEFINED
    k = max(1, math.ceil(level * r.size))
    return float(np.mean(r[:k]))


# ------------------------------------------------------ risk-adjusted ratios
def sharpe(returns, risk_free_annual: float = 0.0, periods_per_year: int = 252):
    r = np.asarray(returns, dtype=float)
    if r.size < 2:
        return UNDEFINED
    sd = np.std(r, ddof=1)
    if sd == 0:
        return UNDEFINED
    excess = np.mean(r) - risk_free_annual / periods_per_year
    return float(excess / sd * math.sqrt(periods_per_year))


def sortino(returns, mar_annual: float = 0.0, periods_per_year: int = 252):
    r = np.asarray(returns, dtype=float)
    if r.size < 1:
        return UNDEFINED
    mar = mar_annual / periods_per_year
    downside = np.minimum(0.0, r - mar)
    dd = math.sqrt(np.mean(downside ** 2))
    if dd == 0:
        return UNDEFINED
    return float((np.mean(r) - mar) / dd * math.sqrt(periods_per_year))


def calmar(equity, years: float):
    c = cagr(equity, years)
    mdd = max_drawdown(equity)
    if c is None or mdd == 0:
        return UNDEFINED
    return float(c / mdd)


# ------------------------------------------------------------ benchmark attr
def _aligned(a, b):
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    n = min(a.size, b.size)
    return a[:n], b[:n]


def beta(returns, benchmark_returns):
    r, b = _aligned(returns, benchmark_returns)
    if r.size < 2:
        return UNDEFINED
    var_b = np.var(b, ddof=1)
    if var_b == 0:
        return UNDEFINED
    return float(np.cov(r, b, ddof=1)[0, 1] / var_b)


def correlation(returns, benchmark_returns):
    r, b = _aligned(returns, benchmark_returns)
    if r.size < 2 or np.std(r) == 0 or np.std(b) == 0:
        return UNDEFINED
    return float(np.corrcoef(r, b)[0, 1])


def alpha(returns, benchmark_returns, risk_free_annual: float = 0.0, periods_per_year: int = 252):
    r, b = _aligned(returns, benchmark_returns)
    be = beta(r, b)
    if be is None:
        return UNDEFINED
    rf = risk_free_annual / periods_per_year
    per = (np.mean(r) - rf) - be * (np.mean(b) - rf)
    return float(per * periods_per_year)


def tracking_error(returns, benchmark_returns, periods_per_year: int = 252):
    r, b = _aligned(returns, benchmark_returns)
    if r.size < 2:
        return UNDEFINED
    return float(np.std(r - b, ddof=1) * math.sqrt(periods_per_year))


# ---------------------------------------------------------- trade statistics
def win_rate(pnls):
    p = [float(x) for x in pnls]
    if not p:
        return UNDEFINED
    return float(sum(1 for x in p if x > 0) / len(p))


def profit_factor(pnls):
    p = [float(x) for x in pnls]
    gross_profit = sum(x for x in p if x > 0)
    gross_loss = -sum(x for x in p if x < 0)
    if gross_loss == 0:
        return UNDEFINED
    return float(gross_profit / gross_loss)


def _avg(values):
    return float(np.mean(values)) if values else None


def payoff_ratio(pnls):
    p = [float(x) for x in pnls]
    wins = [x for x in p if x > 0]
    losses = [-x for x in p if x < 0]
    if not wins or not losses:
        return UNDEFINED
    return float(np.mean(wins) / np.mean(losses))


def expectancy(pnls):
    p = [float(x) for x in pnls]
    return float(np.mean(p)) if p else UNDEFINED


# ---------------------------------------------------------- report assembler
@dataclass(frozen=True)
class MetricsReport:
    total_return: float | None
    cagr: float | None
    max_drawdown: float
    average_drawdown: float
    volatility: float | None
    sharpe: float | None
    sortino: float | None
    calmar: float | None
    value_at_risk_95: float | None
    expected_shortfall_95: float | None
    beta: float | None
    alpha: float | None
    correlation: float | None
    tracking_error: float | None
    win_rate: float | None
    profit_factor: float | None
    payoff_ratio: float | None
    expectancy: float | None
    n_observations: int

    def to_dict(self) -> dict:
        return asdict(self)

    def to_certification_metrics(self) -> dict:
        """Map onto the metrics dict ``cengine.certification.gates.evaluate_gates`` consumes, so ONE
        analytics engine serves tear-sheet reporting AND the economic promotion gates (no second
        metrics math). ``max_drawdown`` is signed negative to match the gates' ``abs(...)``;
        ``net_expectancy`` is this engine's ``expectancy``. ``None`` passes through (the gate treats
        missing/None as 0.0 and fails that check rather than silently succeeding)."""
        return {
            "sharpe": self.sharpe,
            "sortino": self.sortino,
            "profit_factor": self.profit_factor,
            "win_rate": self.win_rate,
            "max_drawdown": -self.max_drawdown,
            "net_expectancy": self.expectancy,
            "total_return": self.total_return,
            "cagr": self.cagr,
        }


def compute_report(equity, *, periods_per_year: int = 252, risk_free_annual: float = 0.0,
                   years: float | None = None, benchmark_equity=None, trade_pnls=None):
    """Assemble a :class:`MetricsReport` from an equity curve (+ optional benchmark and trades)."""
    eq = [float(x) for x in equity]
    rets = simple_returns(eq) if len(eq) >= 2 else []
    bench_rets = (simple_returns([float(x) for x in benchmark_equity])
                  if benchmark_equity is not None and len(benchmark_equity) >= 2 else None)
    pnls = list(trade_pnls) if trade_pnls is not None else []
    return MetricsReport(
        total_return=total_return(eq),
        cagr=cagr(eq, years) if years else UNDEFINED,
        max_drawdown=max_drawdown(eq),
        average_drawdown=average_drawdown(eq),
        volatility=volatility(rets, periods_per_year),
        sharpe=sharpe(rets, risk_free_annual, periods_per_year),
        sortino=sortino(rets, risk_free_annual, periods_per_year),
        calmar=calmar(eq, years) if years else UNDEFINED,
        value_at_risk_95=value_at_risk(rets, 0.05) if rets else UNDEFINED,
        expected_shortfall_95=expected_shortfall(rets, 0.05) if rets else UNDEFINED,
        beta=beta(rets, bench_rets) if bench_rets is not None else UNDEFINED,
        alpha=alpha(rets, bench_rets, risk_free_annual, periods_per_year)
        if bench_rets is not None else UNDEFINED,
        correlation=correlation(rets, bench_rets) if bench_rets is not None else UNDEFINED,
        tracking_error=tracking_error(rets, bench_rets, periods_per_year)
        if bench_rets is not None else UNDEFINED,
        win_rate=win_rate(pnls) if pnls else UNDEFINED,
        profit_factor=profit_factor(pnls) if pnls else UNDEFINED,
        payoff_ratio=payoff_ratio(pnls) if pnls else UNDEFINED,
        expectancy=expectancy(pnls) if pnls else UNDEFINED,
        n_observations=len(rets),
    )
