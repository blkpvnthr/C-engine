"""C-Engine Milestone 9: Financial NLP, Sentiment Intelligence & Adaptive Market
Regime Integration.

A fully local, GPU-first-capable financial sentiment intelligence subsystem that
evaluates market sentiment *before* determining market regime, selecting
strategies, ranking opportunities and recommending risk adjustments -- integrated
with the existing C-Engine execution, risk, lakehouse and learning infrastructure.

Key entry points:
  * :class:`~cengine.sentiment.service.SentimentIntelligenceService` -- orchestrator.
  * :class:`~cengine.sentiment.feed.FeedManager` -- SIP-primary / IEX-fallback.
  * :class:`~cengine.sentiment.regime.SentimentRegimeEngine` -- 8-regime classifier.
  * :class:`~cengine.sentiment.composite.CompositeSentimentEngine` -- quant fusion.
  * :class:`~cengine.sentiment.nlp.FinancialSentimentEnsemble` -- FinBERT/RoBERTa/FinVADER.
  * :class:`~cengine.sentiment.lakehouse.SentimentLakehouse` -- Parquet persistence.

The subsystem degrades gracefully: heavy transformer models and external sources
are optional; it always reports observed state honestly (never fabricated).
"""

from __future__ import annotations

from .config import SentimentConfig

__all__ = ["SentimentConfig", "build_service"]


def build_service(config: SentimentConfig | None = None, **kwargs):
    """Construct a fully-wired :class:`SentimentIntelligenceService`.

    Imports are deferred so that importing the package (e.g. for config only) does
    not require the optional NLP/source dependencies.
    """
    from .service import SentimentIntelligenceService
    from .sources.registry import default_registry

    config = config or SentimentConfig.from_env()
    registry = kwargs.pop("source_registry", None)
    if registry is None:
        try:
            registry = default_registry()
        except Exception:  # noqa: BLE001 - sources optional
            registry = None
    return SentimentIntelligenceService(config, source_registry=registry, **kwargs)
