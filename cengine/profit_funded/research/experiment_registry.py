"""Persistent experiment registry + deduplication (AMRL-M25/M35; directive §2).

Records every attempted refinement experiment with full reproducible metadata and prevents the
controller from re-evaluating a configuration already tested under identical conditions. An
unchanged champion must not cause the same rejected challengers to be re-run forever: once every
bounded modification has been evaluated under the current (dataset, partitions) conditions, the
controller is EXHAUSTED and stops repeating. A previously-rejected configuration may be reconsidered
only under materially different conditions — a different ``condition_key`` — with that justification
recorded.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


def dataset_hash(symbol_bars: dict) -> str:
    """Deterministic content hash of a bar panel (symbols, counts, first/last closes). No wall
    clock, no randomness — reproducible across runs."""
    h = hashlib.sha256()
    for sym in sorted(symbol_bars):
        bars = symbol_bars[sym]
        h.update(sym.encode())
        h.update(str(len(bars)).encode())
        if bars:
            h.update(str(bars[0].close_ticks).encode())
            h.update(str(bars[-1].close_ticks).encode())
    return h.hexdigest()[:16]


@dataclass(frozen=True)
class ExperimentRecord:
    experiment_id: str
    config_hash: str
    parent_id: str
    modification: str
    dataset_hash: str
    train_partition: str
    eval_partition: str
    seed: int
    verdict: str
    rejection_reason: str
    metrics: dict = field(default_factory=dict)

    def condition_key(self) -> tuple:
        """The identity under which a config's result is cached: config + data + partitions +
        seed. A different condition_key legitimately justifies re-evaluation."""
        return (self.config_hash, self.dataset_hash, self.train_partition,
                self.eval_partition, self.seed)


class ExperimentRegistry:
    """In-memory (optionally file-backed) record of experiments with condition-aware dedup."""

    def __init__(self) -> None:
        self._records: list[ExperimentRecord] = []
        self._seen: set[tuple] = set()

    def seen(self, config_hash: str, dataset_hash: str, train_partition: str,
             eval_partition: str, seed: int) -> bool:
        return (config_hash, dataset_hash, train_partition, eval_partition, seed) in self._seen

    def record(self, rec: ExperimentRecord) -> None:
        self._records.append(rec)
        self._seen.add(rec.condition_key())

    def all(self) -> tuple[ExperimentRecord, ...]:
        return tuple(self._records)

    def __len__(self) -> int:
        return len(self._records)

    def save(self, path) -> None:
        Path(path).write_text(json.dumps([asdict(r) for r in self._records], indent=2))

    @classmethod
    def load(cls, path) -> "ExperimentRegistry":
        reg = cls()
        for d in json.loads(Path(path).read_text()):
            reg.record(ExperimentRecord(**d))
        return reg
