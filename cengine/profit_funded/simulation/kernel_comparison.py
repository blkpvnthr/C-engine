"""Kernel-decider comparison harness.

Runs each strategy DECIDER through the SAME persistent :class:`SimulationKernel` over IDENTICAL bars
/ benchmark / starting equity, so differences are attributable to the strategy, not the data or the
engine. Collects the canonical financial metrics per strategy into one comparative table. This is
the kernel-path analogue of the episode-runner ``run_comparison`` (B0-B7): here PBM, STV and the
baselines all compete over the persistent kernel with the native risk authority.

Economic CERTIFICATION is explicitly out of scope — daily-bar / baseline-signal fidelity limits this
to a comparative engineering view; §19 walk-forward / bootstrap / multiple-testing controls layer on
top. No economic superiority is claimed from this harness.
"""
from __future__ import annotations

import json
from pathlib import Path

from ...backtesting.reporting import metrics as _metrics
from ..baselines import make_baseline
from .kernel import SimulationKernel
from .kernel_lifecycle import make_lifecycle_decider

MONEY_SCALE = 10_000


def standard_decider_set(symbol_bars: dict, *, fractionable: bool = True) -> dict:
    """The standard kernel-decider comparison set: B0-B7 (baseline policies over the lifecycle),
    STV-003 and PBM-004 (SuperTrend / Pin-Bar-Magic gated lifecycle), plus the faithful PBM
    stop-entry path. Each value is a factory(symbol_bars) building a fresh decider."""
    from ..strategies.pbm_execution import make_pbm_stop_entry_decider
    from ..strategies.pbm_lifecycle import make_pbm004_decider
    from ..strategies.stv_lifecycle import make_stv003_decider

    deciders = {}
    for name in ("B0", "B1", "B2", "B3", "B4", "B5", "B6", "B7"):
        deciders[name] = (lambda sb, n=name: make_lifecycle_decider(
            sb, policy=make_baseline(n), fractionable=fractionable))
    deciders["STV-003"] = lambda sb: make_stv003_decider(sb, fractionable=fractionable)
    deciders["PBM-004"] = lambda sb: make_pbm004_decider(sb, fractionable=fractionable)
    deciders["PBM-stop"] = lambda sb: make_pbm_stop_entry_decider(sb, fractionable=fractionable)
    return deciders


def _benchmark_equity(benchmark_bars, starting_ticks) -> list[int]:
    if not benchmark_bars:
        return []
    b0 = benchmark_bars[0].close_ticks
    return [starting_ticks * b.close_ticks // b0 for b in benchmark_bars]


def run_kernel_comparison(symbol_bars: dict, *, starting_equity_dollars: float, deciders: dict,
                          benchmark_bars=None, risk_gate=None, allow_fractional: bool = True,
                          settle_sessions: int = 1, out_dir=None) -> dict:
    """Run each decider over an identical persistent kernel and return {name: metrics}. ``deciders``
    maps name -> factory(symbol_bars) -> decide_fn. Optionally writes ``comparison_kernel.json``."""
    starting_ticks = int(round(starting_equity_dollars * MONEY_SCALE))
    bench = _benchmark_equity(benchmark_bars, starting_ticks)
    n = max((len(b) for b in symbol_bars.values()), default=0)
    table: dict[str, dict] = {}
    for name, factory in deciders.items():
        kernel = SimulationKernel(starting_equity_dollars=starting_equity_dollars,
                                  settle_sessions=settle_sessions, risk_gate=risk_gate)
        fills: list[str] = []
        result = kernel.run(symbol_bars, factory(symbol_bars),
                            on_fill=lambda o, px, q, _f=fills: _f.append(o.side))
        equity = [e / MONEY_SCALE for e in result.equity_series]
        report = _metrics.compute_report(
            equity, periods_per_year=252, years=max(n / 252.0, 1e-9),
            benchmark_equity=[b / MONEY_SCALE for b in bench] if bench else None)
        table[name] = {
            "final_equity": result.final_equity_ticks / MONEY_SCALE,
            "realized_pnl": result.final_realized_ticks / MONEY_SCALE,
            "unrealized_pnl": result.final_unrealized_ticks / MONEY_SCALE,
            "open_position_value": result.final_position_value_ticks / MONEY_SCALE,
            "n_open_positions": result.n_open_positions,
            "n_closed_campaigns": result.n_closed_campaigns,
            "n_fills": result.n_fills,
            "n_buys": result.n_buys,
            "n_sells": result.n_sells,
            "mean_capital_deployed": result.mean_deployed_fraction,
            "max_capital_deployed": result.max_deployed_fraction,
            "total_return": report.total_return,
            "cagr": report.cagr,
            "sharpe": report.sharpe,
            "sortino": report.sortino,
            "max_drawdown": report.max_drawdown,
        }
    if bench:
        table["_benchmark_buy_hold"] = {"final_equity": bench[-1] / MONEY_SCALE,
                                        "total_return": (bench[-1] - bench[0]) / bench[0]}
    if out_dir is not None:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "comparison_kernel.json").write_text(json.dumps(
            {"starting_equity_dollars": starting_equity_dollars,
             "certification": "comparative-not-certification", "strategies": table}, indent=2))
    return table
