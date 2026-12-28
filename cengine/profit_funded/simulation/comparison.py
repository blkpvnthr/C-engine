"""§17/§18 — B0–B7 comparative harness.

Runs each ready baseline through the SAME ``run_lifecycle_episode`` over IDENTICAL bars, benchmark
and starting equity, so differences are attributable to position management, not selection or data.
Collects the shared financial metrics per baseline into one comparative table. Economic
CERTIFICATION is explicitly out of scope here (daily-bar / baseline-signal fidelity); this produces
a comparative view, with walk-forward / bootstrap / multiple-testing controls layered in §19.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..baselines import ALL_READY_BASELINES, make_baseline


def run_comparison(out_dir, *, symbol_bars: dict, benchmark_bars: list,
                   starting_equity_dollars: float, git_commit: str, created_ns: int,
                   baselines=ALL_READY_BASELINES, risk_gate=None, allow_fractional: bool = True,
                   peao_policy=None, data_label: str = "synthetic") -> dict:
    """Run each baseline and return {baseline: summary}. Writes one artifact dir per baseline plus
    a ``comparison.json`` table. Identical inputs across baselines isolate the management effect."""
    from .lifecycle_episode import run_lifecycle_episode
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    table: dict[str, dict] = {}
    for name in baselines:
        uses_peao = name in {"B4", "B5", "B6", "B7"} and peao_policy is not None
        policy = make_baseline(name, **({"peao_policy": peao_policy} if uses_peao else {}))
        run_dir = out / name
        result = run_lifecycle_episode(
            str(run_dir), account_id=name, starting_equity_dollars=starting_equity_dollars,
            symbol_bars=symbol_bars, benchmark_bars=benchmark_bars, git_commit=git_commit,
            created_ns=created_ns, policy=policy, risk_gate=risk_gate,
            allow_fractional=allow_fractional, data_label=data_label,
            notes=f"baseline {name}; comparative (not certification)")
        metrics = json.loads((run_dir / "metrics.json").read_text())
        table[name] = {
            "final_equity_ticks": result["final_equity_ticks"],
            "n_campaigns_closed": result["n_campaigns_closed"],
            "n_decisions": result["n_decisions"],
            "total_return": metrics.get("total_return"),
            "sharpe": metrics.get("sharpe"),
            "max_drawdown": metrics.get("max_drawdown"),
            "win_rate": metrics.get("win_rate"),
            "profit_factor": metrics.get("profit_factor"),
        }
    (out / "comparison.json").write_text(json.dumps(
        {"starting_equity_dollars": starting_equity_dollars, "data": data_label,
         "certification": "comparative-not-certification", "baselines": table}, indent=2))
    return table
