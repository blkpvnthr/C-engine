"""Semantic deduplication and event clustering (M9 §5).

Primary path is a deterministic, always-available near-duplicate detector using
token-shingle Jaccard similarity (no model download). When sentence-transformers
is installed, cosine similarity over sentence embeddings is used instead for
higher-quality semantic clustering. Either way the public API is identical and a
stable ``cluster_id`` is assigned so the same story ingested from multiple
sources is counted once (avoids double-weighting correlated coverage).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

_WORD_RE = re.compile(r"[a-z0-9]+")


def _shingles(text: str, n: int = 3) -> set[str]:
    tokens = _WORD_RE.findall(text.lower())
    if len(tokens) < n:
        return set(tokens)
    return {" ".join(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _cluster_id(seed_text: str) -> str:
    return hashlib.sha1(seed_text.encode("utf-8", "ignore")).hexdigest()[:16]


@dataclass
class ClusterAssignment:
    cluster_id: str
    is_duplicate: bool
    similarity: float
    novelty: float  # 1 - similarity to nearest existing cluster
    method: str = "jaccard"
    extras: dict = field(default_factory=dict)


class EventDeduplicator:
    """Online near-duplicate detector / event clusterer."""

    def __init__(self, *, threshold: float = 0.6, use_embeddings: bool = True) -> None:
        self.threshold = threshold
        self._clusters: list[dict] = []  # each: {id, shingles, embedding, seed}
        self._embedder = None
        self._method = "jaccard"
        if use_embeddings:
            self._try_load_embedder()

    def _try_load_embedder(self) -> None:
        try:
            from sentence_transformers import SentenceTransformer

            self._embedder = SentenceTransformer("all-MiniLM-L6-v2")
            self._method = "embedding"
        except Exception:  # noqa: BLE001 - optional; fall back to shingles
            self._embedder = None
            self._method = "jaccard"

    @property
    def method(self) -> str:
        return self._method

    def _embed(self, text: str):
        vec = self._embedder.encode(text, normalize_embeddings=True)
        return vec

    @staticmethod
    def _cosine(a, b) -> float:
        import numpy as np

        a = np.asarray(a, dtype=float)
        b = np.asarray(b, dtype=float)
        denom = (np.linalg.norm(a) * np.linalg.norm(b)) or 1.0
        return float(np.dot(a, b) / denom)

    def assign(self, text: str) -> ClusterAssignment:
        """Assign ``text`` to an existing cluster or create a new one."""
        if not text or not text.strip():
            cid = _cluster_id("")
            return ClusterAssignment(cid, False, 0.0, 1.0, self._method)

        if self._embedder is not None:
            emb = self._embed(text)
            best_sim, best = 0.0, None
            for c in self._clusters:
                sim = self._cosine(emb, c["embedding"])
                if sim > best_sim:
                    best_sim, best = sim, c
            if best is not None and best_sim >= self.threshold:
                return ClusterAssignment(best["id"], True, best_sim, 1.0 - best_sim, "embedding")
            cid = _cluster_id(text)
            self._clusters.append({"id": cid, "embedding": emb, "seed": text})
            return ClusterAssignment(cid, False, best_sim, 1.0 - best_sim, "embedding")

        # Deterministic shingle fallback.
        sh = _shingles(text)
        best_sim, best = 0.0, None
        for c in self._clusters:
            sim = _jaccard(sh, c["shingles"])
            if sim > best_sim:
                best_sim, best = sim, c
        if best is not None and best_sim >= self.threshold:
            return ClusterAssignment(best["id"], True, best_sim, 1.0 - best_sim, "jaccard")
        cid = _cluster_id(text)
        self._clusters.append({"id": cid, "shingles": sh, "seed": text})
        return ClusterAssignment(cid, False, best_sim, 1.0 - best_sim, "jaccard")

    def reset(self) -> None:
        self._clusters.clear()
