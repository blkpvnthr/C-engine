"""Financial-intelligence source adapters (M9 §3).

Lawful, public-endpoint-only ingestion with circuit breakers, TTL caching, and
honest health reporting.
"""

from __future__ import annotations

from .article import ArticleExtractor
from .base import (
    CircuitBreaker,
    RawDocument,
    SourceAdapter,
    SourceHealth,
    content_hash,
)
from .cnn import CnnFearGreedAdapter
from .registry import SourceRegistry, default_registry
from .rss import RssAdapter, default_rss_adapters

__all__ = [
    "RawDocument",
    "SourceHealth",
    "SourceAdapter",
    "CircuitBreaker",
    "content_hash",
    "RssAdapter",
    "default_rss_adapters",
    "ArticleExtractor",
    "CnnFearGreedAdapter",
    "SourceRegistry",
    "default_registry",
]
