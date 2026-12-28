"""Multi-equity simulation laboratory (PEAO-M3, directive §6).

Wraps the mature, already-tested ``cengine.alpha.portfolio_replay.replay_portfolio`` across an
initial-equity grid and runs the directive's mandatory A/B/C/D controlled experiment
($821/$10,000 x paper/live). It modifies nothing in the replay harness — it only *drives* it,
once per (equity, execution-profile, config) cell, over identical market data.

Two configurations per cell:

* **baseline** — the engine's current reality: whole-share sizing, 10%-of-equity per position,
  10 concurrent cap. This is what both accounts run today.
* **optimized** — the config the M2 :class:`EquityConditionedPolicy` resolves at that equity:
  equity-conditioned per-position weight / concurrency / utilization, and fractional execution
  where the verified M1 whole-share mechanism makes it necessary.

Honesty: all results carry the replay harness's ``historical_replay`` character — simulated,
not live, never a profitability claim. The paper/live distinction is a **cost calibration**
(``cost_frac``) only; partial-fill, rejection, and latency realism are NOT yet modeled and are
named in each profile's ``modeled`` field so no reader mistakes a calibration knob for measured
live execution. Supplying measured live slippage/partial-fill distributions (directive §6)
upgrades these profiles later.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from cengine.alpha.portfolio_replay import PortfolioReplayConfig, replay_portfolio
from cengine.peao.policy import EquityConditionedPolicy


@dataclass(frozen=True)
class ExecutionProfile:
    """A named execution-calibration overlay. ``cost_frac`` is per-side cost in fraction."""

    name: str
    cost_frac: float
    modeled: tuple = ()
    note: str = ""


# Paper: the replay harness default per-side cost. Live-small: a wider effective cost assumption
# for the ~$821 live account (a CALIBRATION, not a measurement — see module docstring).
PAPER_PROFILE = ExecutionProfile(
    name="paper",
    cost_frac=0.0004,
    modeled=("per_side_cost", "conservative_exit_fill"),
    note="Paper-calibrated: replay default cost; no live slippage/partial-fill/rejection modeled.",
)
LIVE_SMALL_PROFILE = ExecutionProfile(
    name="live",
    cost_frac=0.0010,
    modeled=("per_side_cost", "conservative_exit_fill"),
    note=(
        "Live-calibrated COST ASSUMPTION only (wider effective spread at small scale); "
        "partial-fill/rejection/latency NOT modeled. Replace with measured live distributions."
    ),
)

_BASELINE_FRACTION = 0.10        # engine default capital_fraction_per_position
_BASELINE_MAX_POSITIONS = 10     # engine default max_concurrent_positions


@dataclass(frozen=True)
class SweepPoint:
    """One cell of the equity-to-performance surface."""

    equity: float
    execution_profile: str
    label: str
    config_initial_capital: float
    allow_fractional: bool
    capital_fraction_per_position: float
    max_concurrent_positions: int
    n_entry_signals: int
    n_trades_taken: int
    n_skipped_no_capital: int
    final_equity: float
    total_return: float
    cagr: float
    max_drawdown: float
    sharpe_annualized: float
    avg_capital_utilization: float
    turnover: float


def _baseline_config(equity: float, profile: ExecutionProfile) -> PortfolioReplayConfig:
    return PortfolioReplayConfig(
        initial_capital=equity,
        capital_fraction_per_position=_BASELINE_FRACTION,
        max_concurrent_positions=_BASELINE_MAX_POSITIONS,
        cost_frac=profile.cost_frac,
        allow_fractional_shares=False,  # the engine's current whole-share reality
    )


def _policy_config(
    equity: float,
    profile: ExecutionProfile,
    policy: EquityConditionedPolicy,
    typical_price: float,
) -> PortfolioReplayConfig:
    resolved = policy.resolve(equity)
    return PortfolioReplayConfig(
        initial_capital=equity,
        capital_fraction_per_position=resolved.max_position_weight,
        max_concurrent_positions=resolved.max_concurrent_positions,
        max_gross_exposure=max(resolved.target_capital_utilization, resolved.max_position_weight),
        cost_frac=profile.cost_frac,
        allow_fractional_shares=policy.recommends_fractional(equity, typical_price),
    )


def _run(symbol_bars: dict, symbol_entries: dict, equity: float, profile: ExecutionProfile,
         cfg: PortfolioReplayConfig, label: str) -> SweepPoint:
    r = replay_portfolio(symbol_bars, symbol_entries, config=cfg)
    return SweepPoint(
        equity=equity,
        execution_profile=profile.name,
        label=label,
        config_initial_capital=cfg.initial_capital,
        allow_fractional=cfg.allow_fractional_shares,
        capital_fraction_per_position=cfg.capital_fraction_per_position,
        max_concurrent_positions=cfg.max_concurrent_positions,
        n_entry_signals=r.n_entry_signals,
        n_trades_taken=r.n_trades_taken,
        n_skipped_no_capital=r.n_skipped_no_capital,
        final_equity=r.final_equity,
        total_return=r.total_return,
        cagr=r.cagr,
        max_drawdown=r.max_drawdown,
        sharpe_annualized=r.sharpe_annualized,
        avg_capital_utilization=r.avg_capital_utilization,
        turnover=r.turnover,
    )


def run_equity_sweep(
    symbol_bars: dict,
    symbol_entries: dict,
    equities: Sequence[float],
    profile: ExecutionProfile,
    *,
    policy: Optional[EquityConditionedPolicy] = None,
    typical_price: float = 100.0,
) -> List[SweepPoint]:
    """Run the replay once per initial-equity level under one execution profile."""
    points: List[SweepPoint] = []
    for equity in equities:
        if policy is None:
            cfg = _baseline_config(equity, profile)
            label = f"baseline:{profile.name}:{equity:g}"
        else:
            cfg = _policy_config(equity, profile, policy, typical_price)
            label = f"optimized:{profile.name}:{equity:g}"
        points.append(_run(symbol_bars, symbol_entries, equity, profile, cfg, label))
    return points


def run_controlled_experiment(
    symbol_bars: dict,
    symbol_entries: dict,
    *,
    policy: Optional[EquityConditionedPolicy] = None,
    typical_price: float = 100.0,
) -> Dict[str, Dict[str, SweepPoint]]:
    """The mandatory A/B/C/D controlled experiment over identical market data.

    | cell | equity  | execution |
    |------|---------|-----------|
    | A    | $821    | paper     |
    | B    | $821    | live      |
    | C    | $10,000 | paper     |
    | D    | $10,000 | live      |

    Each cell carries a ``baseline`` and an independently-``optimized`` result (the latter equals
    the baseline when no policy is supplied).
    """
    cells = {
        "A": (821.0, PAPER_PROFILE),
        "B": (821.0, LIVE_SMALL_PROFILE),
        "C": (10_000.0, PAPER_PROFILE),
        "D": (10_000.0, LIVE_SMALL_PROFILE),
    }
    out: Dict[str, Dict[str, SweepPoint]] = {}
    for key, (equity, profile) in cells.items():
        baseline = _run(symbol_bars, symbol_entries, equity, profile,
                        _baseline_config(equity, profile), f"baseline:{key}")
        if policy is None:
            optimized = baseline
        else:
            optimized = _run(symbol_bars, symbol_entries, equity, profile,
                             _policy_config(equity, profile, policy, typical_price),
                             f"optimized:{key}")
        out[key] = {"baseline": baseline, "optimized": optimized}
    return out
