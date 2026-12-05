"""Source registry + health monitoring (M9 §3).

Manages the set of financial-intelligence adapters, fetches them resiliently
(one bad source never breaks the batch), and deduplicates documents by content
hash so the same story syndicated to multiple feeds is not double-counted.
"""

from __future__ import annotations

import logging
import os

from .base import RawDocument, SourceAdapter, SourceHealth
from .cnn import CnnFearGreedAdapter
from .rss import default_rss_adapters

LOGGER = logging.getLogger(__name__)


class SourceRegistry:
    """Holds and orchestrates financial-intelligence source adapters."""

    def __init__(self, adapters: list[SourceAdapter] | None = None) -> None:
        self._adapters: list[SourceAdapter] = list(adapters or [])

    def add(self, adapter: SourceAdapter) -> None:
        self._adapters.append(adapter)

    @property
    def adapters(self) -> tuple[SourceAdapter, ...]:
        return tuple(self._adapters)

    def fetch_all(self, now_ns: int) -> list[RawDocument]:
        """Fetch every enabled adapter; dedup by content hash. Never raises."""
        seen: set[str] = set()
        out: list[RawDocument] = []
        for adapter in self._adapters:
            if not adapter.enabled:
                continue
            for doc in adapter.safe_fetch(now_ns):
                if doc.content_hash in seen:
                    continue
                seen.add(doc.content_hash)
                out.append(doc)
        return out

    def health(self) -> list[SourceHealth]:
        return [a.health() for a in self._adapters]

    def available_count(self) -> int:
        return sum(1 for a in self._adapters if a.enabled and a.health().available)

    def enabled_count(self) -> int:
        return sum(1 for a in self._adapters if a.enabled)


def default_registry() -> SourceRegistry:
    """Assemble the default source registry (each adapter env-toggleable)."""
    adapters: list[SourceAdapter] = list(default_rss_adapters())
    cnn_enabled = os.environ.get(
        "CENGINE_SENTIMENT_SOURCE_CNN_FEAR_GREED", "1"
    ).strip().lower() not in {"0", "false", "no", "off"}
    adapters.append(CnnFearGreedAdapter(enabled=cnn_enabled))
    return SourceRegistry(adapters)
