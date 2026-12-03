"""Financial NLP layer: models, ensemble, entities, dedup (M9 §5-§6)."""

from __future__ import annotations

from .base import SentimentModel, SentimentScore, clamp, label_for
from .dedup import ClusterAssignment, EventDeduplicator
from .ensemble import EnsembleResult, FinancialSentimentEnsemble
from .entities import EntityExtraction, EntityExtractor
from .lexicon import FinVaderModel, VaderModel
from .transformer import FinancialRobertaModel, FinBertModel

__all__ = [
    "SentimentModel",
    "SentimentScore",
    "clamp",
    "label_for",
    "VaderModel",
    "FinVaderModel",
    "FinBertModel",
    "FinancialRobertaModel",
    "FinancialSentimentEnsemble",
    "EnsembleResult",
    "EntityExtractor",
    "EntityExtraction",
    "EventDeduplicator",
    "ClusterAssignment",
]
