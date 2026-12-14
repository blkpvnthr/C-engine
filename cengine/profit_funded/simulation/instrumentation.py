"""PF10 — performance instrumentation for the Python reference.

Profiles the hotspots the directive calls out BEFORE any native migration, so the native promotion
gates (>=3x component speedup or a material end-to-end win) are decided on measured data.
Measures ledger cloning, CTE evaluations, fill application and end-to-end episode throughput. Uses
``time.perf_counter`` (wall clock for throughput only; the simulation itself is deterministic).
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from cengine.quantity import Quantity

from ..counterfactual import ActionType, CounterfactualEvaluator, DecisionContext, ProposedAction
from ..events import MONEY_SCALE, Fill
from ..ledger import PositionLedger
from .contracts import BarEvent, SimConfig
from .episode import run_episode


@dataclass(frozen=True)
class InstrumentationReport:
    scale: int
    clone_per_sec: float
    snapshot_per_sec: float
    cte_eval_per_sec: float          # snapshot path (OPT1 default)
    cte_oracle_per_sec: float        # deepcopy clone+apply reference oracle
    fill_apply_per_sec: float
    episode_bars_per_sec: float
    clone_us: float                  # microseconds per deepcopy clone
    cte_eval_us: float               # microseconds per (snapshot) CTE evaluation
    cte_speedup: float               # snapshot CTE throughput / oracle CTE throughput

    def summary(self) -> str:
        return (f"PF10 instrumentation (scale={self.scale}): "
                f"snapshot-CTE {self.cte_eval_per_sec:,.0f}/s ({self.cte_eval_us:.1f}us) "
                f"vs oracle-CTE {self.cte_oracle_per_sec:,.0f}/s = {self.cte_speedup:.1f}x; "
                f"clone {self.clone_per_sec:,.0f}/s ({self.clone_us:.1f}us) vs "
                f"snapshot {self.snapshot_per_sec:,.0f}/s; "
                f"fill-apply {self.fill_apply_per_sec:,.0f}/s, "
                f"episode {self.episode_bars_per_sec:,.0f} bars/s")


def _t(d):
    return int(round(d * MONEY_SCALE))


def _seed_ledger(n_fills: int = 20) -> PositionLedger:
    led = PositionLedger("BENCH")
    seq = 0
    for i in range(n_fills):
        seq += 1
        side = "buy" if i % 3 != 2 or led.remaining_quantity.units < Quantity.from_shares(2).units \
            else "sell"
        qty = Quantity.from_shares(2)
        if side == "sell" and qty.units > led.remaining_quantity.units:
            side = "buy"
        led.apply(Fill(f"b{seq}", seq, side, qty, _t(10 + (i % 5))))
    return led


def _bars(n: int):
    out = []
    for i in range(n):
        base = 10 + (i % 7)
        out.append(BarEvent(ts_ns=i + 1, open_ticks=_t(base), high_ticks=_t(base + 1),
                            low_ticks=_t(base - 1), close_ticks=_t(base + 0.5), volume=1000))
    return out


def _policy(ledger, bar, cash_ticks, index, n_bars):
    if index == 0:
        return ProposedAction(ActionType.ADD, Quantity.from_shares(3))
    if index == n_bars - 1 and ledger.remaining_quantity.units > 0:
        return ProposedAction(ActionType.LIQUIDATE)
    return None


def run_default_instrumentation(scale: int = 2000) -> InstrumentationReport:
    led = _seed_ledger()
    cte = CounterfactualEvaluator(use_snapshot=True)
    cte_oracle = CounterfactualEvaluator(use_snapshot=False)
    ctx = DecisionContext(mark_price_ticks=_t(12), available_cash_ticks=_t(100_000),
                          expected_return_per_share_ticks=_t(0.1), tail_loss_fraction=0.1)
    add = ProposedAction(ActionType.ADD, Quantity.from_shares(1))

    # 1) ledger deepcopy clone (oracle substrate)
    t0 = time.perf_counter()
    for _ in range(scale):
        led.clone()
    dt_clone = time.perf_counter() - t0

    # 1b) economic snapshot (OPT1 substrate)
    t0 = time.perf_counter()
    for _ in range(scale):
        led.economic_snapshot()
    dt_snap = time.perf_counter() - t0

    # 2) CTE evaluation — snapshot path (default) and oracle path
    t0 = time.perf_counter()
    for _ in range(scale):
        cte.evaluate(led, ctx, add)
    dt_cte = time.perf_counter() - t0

    t0 = time.perf_counter()
    for _ in range(scale):
        cte_oracle.evaluate(led, ctx, add)
    dt_cte_oracle = time.perf_counter() - t0

    # 3) fill application on fresh ledgers
    t0 = time.perf_counter()
    for _ in range(scale):
        fresh = PositionLedger("B")
        fresh.apply(Fill("b1", 1, "buy", Quantity.from_shares(1), _t(10)))
    dt_fill = time.perf_counter() - t0

    # 4) end-to-end episodes
    bars = _bars(50)
    cfg = SimConfig(spread_ticks=_t(0.02))
    n_ep = max(1, scale // 50)
    t0 = time.perf_counter()
    for _ in range(n_ep):
        run_episode(bars, _policy, symbol="B", initial_cash_ticks=_t(100_000), config=cfg)
    dt_ep = time.perf_counter() - t0

    cte_ps = scale / dt_cte if dt_cte else 0.0
    cte_oracle_ps = scale / dt_cte_oracle if dt_cte_oracle else 0.0
    return InstrumentationReport(
        scale=scale,
        clone_per_sec=scale / dt_clone if dt_clone else 0.0,
        snapshot_per_sec=scale / dt_snap if dt_snap else 0.0,
        cte_eval_per_sec=cte_ps,
        cte_oracle_per_sec=cte_oracle_ps,
        fill_apply_per_sec=scale / dt_fill if dt_fill else 0.0,
        episode_bars_per_sec=(n_ep * len(bars)) / dt_ep if dt_ep else 0.0,
        clone_us=(dt_clone / scale) * 1e6 if scale else 0.0,
        cte_eval_us=(dt_cte / scale) * 1e6 if scale else 0.0,
        cte_speedup=(cte_ps / cte_oracle_ps) if cte_oracle_ps else 0.0,
    )
