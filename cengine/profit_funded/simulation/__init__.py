"""PF10 — deterministic hybrid backtesting harness (interface + Python Tier-2 oracle).

Strictly additive, research/simulation only. Exposes the versioned simulation contracts, the
conservative Tier-2 fill model and event-driven episode runner (the parity oracle for any future
native kernel), and the performance instrumentation used to decide native promotion on measured
data.
"""
from __future__ import annotations

from .contracts import (
    NATIVE_CANDIDATES,
    SIMULATION_CONTRACT_VERSION,
    BarEvent,
    CounterfactualBatchEngine,
    EpisodeResult,
    FillEngine,
    ReplayKernel,
    SimConfig,
)
from .episode import run_episode
from .fill_model import ConservativeFillModel
from .instrumentation import InstrumentationReport, run_default_instrumentation

__all__ = [
    "SIMULATION_CONTRACT_VERSION",
    "NATIVE_CANDIDATES",
    "BarEvent",
    "SimConfig",
    "EpisodeResult",
    "ConservativeFillModel",
    "run_episode",
    "FillEngine",
    "ReplayKernel",
    "CounterfactualBatchEngine",
    "InstrumentationReport",
    "run_default_instrumentation",
]
