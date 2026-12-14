"""PF10 — versioned simulation interface contracts.

These are the stable, versioned seams for the deterministic hybrid backtesting harness. The Python
reference implementations (episode.py, fill_model.py) are the parity ORACLE; native (C++) kernels,
if profiling justifies them (see the native promotion gates in the directive), must reproduce these
contracts event-for-event and tick-for-tick. Coarse-grained interfaces (run_episode / run_batch /
evaluate_counterfactuals / step_vectorized) are the only Python/native boundary crossings — never
fine-grained per-event calls.

Three tiers: Tier 1 fast vectorized screening; Tier 2 deterministic event-driven portfolio sim (the
economic-validation tier, implemented here as the Python oracle); Tier 3 higher-fidelity quote/trade
execution sim (interface only for now). A strategy is NEVER certified from Tier 1.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol, runtime_checkable

from ..counterfactual import CounterfactualResult, ProposedAction
from ..lifecycle_state import LifecycleState

SIMULATION_CONTRACT_VERSION = "pf10.v1"


@dataclass(frozen=True)
class BarEvent:
    """One point-in-time OHLCV bar in integer money-ticks. An OHLC bar is NOT evidence of a known
    intrabar price path; fill models must handle that ambiguity conservatively."""

    ts_ns: int
    open_ticks: int
    high_ticks: int
    low_ticks: int
    close_ticks: int
    volume: int = 0


@dataclass(frozen=True)
class SimConfig:
    """Execution assumptions for a simulation run (all money in ticks / bps)."""

    entry_cost_bps: int = 0
    exit_cost_bps: int = 0
    spread_ticks: int = 0
    tail_loss_fraction: float = 0.0


@dataclass(frozen=True)
class EpisodeResult:
    final_equity_ticks: int
    realized_ticks: int
    n_trades: int
    equity_curve: tuple[int, ...]
    final_state: LifecycleState


# Policy callback for the Tier-2 reference: (ledger, bar, cash_ticks, index, n_bars) -> action|None.
PolicyFn = Callable[..., "ProposedAction | None"]


@runtime_checkable
class FillEngine(Protocol):
    """Maps an order + a bar to a conservative executable fill price (native candidate #3)."""

    def market_fill(self, side: str, bar: BarEvent, spread_ticks: int) -> int: ...


@runtime_checkable
class ReplayKernel(Protocol):
    """Deterministic event-driven episode runner (native candidate #1). Coarse boundary."""

    def run_episode(self, bars, policy: PolicyFn, *, symbol: str, initial_cash_ticks: int,
                    config: SimConfig) -> EpisodeResult: ...


@runtime_checkable
class CounterfactualBatchEngine(Protocol):
    """Batched counterfactual evaluation over many (ledger, context, action) triples (native
    candidate #5). Avoids per-evaluation Python/native boundary crossings."""

    def evaluate_counterfactuals(self, requests) -> list[CounterfactualResult]: ...


# Native-candidate components named in the PF10 directive, for reference / future parity targets:
#   1 ReplayKernel  2 SimulationClock  3 FillEngine  4 OrderLifecycle
#   5 CounterfactualBatchEngine  6 PortfolioTransitionKernel  7 ProfitFundedLedger (if profiled).
NATIVE_CANDIDATES = (
    "ReplayKernel", "SimulationClock", "FillEngine", "OrderLifecycle",
    "CounterfactualBatchEngine", "PortfolioTransitionKernel", "ProfitFundedLedger",
)

# ProposedAction is referenced by the PolicyFn type alias above.
_ = ProposedAction
