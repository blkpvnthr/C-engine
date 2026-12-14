"""Typed, versioned, reproducible strategy genome for autonomous refinement (AMRL-M31).

A :class:`StrategyGenome` is a bounded, deterministic configuration of the Pin Bar Magic family
(the primary foundation). Every genome records its parent and the exact modification that produced
it, so the full genealogy is reconstructable and every strategy identifier maps to an independently
reproducible configuration. Bounded: a deterministic compiler clamps every parameter to a safe
range — the research controller can never produce risk/accounting/execution-infrastructure changes,
only tunable strategy parameters.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, replace

from ..strategies.pin_bar_magic import PBMConfig

# Bounded parameter ranges the research controller may explore (inclusive). Anything outside is
# clamped by the deterministic compiler — no unrestricted search.
BOUNDS = {
    "ema_fast": (2, 20),
    "ema_medm": (5, 60),
    "sma_slow": (20, 200),
    "atr_period": (5, 40),
    "atr_mult": (0.2, 3.0),
    "wick_threshold": (0.5, 0.9),
    "entry_cancel_bars": (1, 12),
    "risk_fraction": (0.005, 0.05),
}

_TUNABLE = tuple(BOUNDS)


def _clamp(name: str, value):
    lo, hi = BOUNDS[name]
    return min(hi, max(lo, value))


@dataclass(frozen=True)
class StrategyGenome:
    """A reproducible strategy configuration + lineage. ``params`` overrides PBMConfig defaults."""

    strategy_id: str
    parent_id: str | None
    generation: int
    params: dict = field(default_factory=dict)
    origin: str = "baseline"           # "baseline" | "modify:<param>:<delta>"

    def to_config(self) -> PBMConfig:
        """Compile to a bounded PBMConfig (every tunable clamped to BOUNDS)."""
        safe = {k: _clamp(k, v) for k, v in self.params.items() if k in BOUNDS}
        return PBMConfig(**safe)

    def _hash(self) -> str:
        cfg = self.to_config()
        payload = ",".join(f"{k}={getattr(cfg, k)}" for k in _TUNABLE)
        return hashlib.sha256(payload.encode()).hexdigest()[:12]

    @property
    def config_hash(self) -> str:
        return self._hash()

    def child(self, param: str, delta, *, generation: int | None = None) -> "StrategyGenome":
        """Produce a modified child genome (one bounded parameter change) from this parent."""
        if param not in BOUNDS:
            raise ValueError(f"{param!r} is not a tunable strategy parameter")
        cur = self.params.get(param, getattr(PBMConfig(), param))
        new_val = _clamp(param, cur + delta if isinstance(delta, (int, float)) else delta)
        new_params = {**self.params, param: new_val}
        child = StrategyGenome(
            strategy_id="pending", parent_id=self.strategy_id,
            generation=(generation if generation is not None else self.generation + 1),
            params=new_params, origin=f"modify:{param}:{delta:+g}")
        return replace(child, strategy_id=f"g{child.generation}-{child._hash()}")

    def mutate(self, deltas: dict, *, generation: int | None = None) -> "StrategyGenome":
        """Multi-parameter bounded modification (§5/§7). ``deltas`` maps param -> additive delta (or
        absolute value). Records the proposed params; :meth:`to_config` clamps to BOUNDS. Invalid
        cross-parameter configurations are surfaced by :meth:`is_valid`, never silently fixed."""
        new_params = dict(self.params)
        for param, delta in deltas.items():
            if param not in BOUNDS:
                raise ValueError(f"{param!r} is not a tunable strategy parameter")
            cur = new_params.get(param, getattr(PBMConfig(), param))
            new_params[param] = _clamp(
                param, cur + delta if isinstance(delta, (int, float)) else delta)
        mod = "mutate:" + ",".join(sorted(deltas))
        g = StrategyGenome(strategy_id="pending", parent_id=self.strategy_id,
                           generation=(generation if generation is not None
                                       else self.generation + 1),
                           params=new_params, origin=mod)
        return replace(g, strategy_id=f"g{g.generation}-{g._hash()}")

    def is_valid(self) -> bool:
        """Cross-parameter validity: the moving-average fan must be ordered fast < medium < slow for
        the Pin-Bar-Magic structure to be meaningful. Invalid configs are rejected explicitly."""
        c = self.to_config()
        return c.ema_fast < c.ema_medm < c.sma_slow

    @classmethod
    def baseline(cls, params: dict | None = None) -> "StrategyGenome":
        g = cls(strategy_id="pending", parent_id=None, generation=0,
                params=dict(params or {}), origin="baseline")
        return replace(g, strategy_id=f"g0-{g._hash()}")
