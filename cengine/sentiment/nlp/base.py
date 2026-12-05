"""Base contracts for financial sentiment models (M9 §5-§6).

Every model maps text to a :class:`SentimentScore` normalised to ``[-100, +100]``
with a ``[0, 1]`` confidence and an explicit availability flag. Heavy models
(FinBERT / RoBERTa) report ``available=False`` instead of raising when their
optional dependencies or weights are missing, so the ensemble can degrade to the
always-available lexicon baselines and report *degraded confidence* rather than
fabricating a healthy state (a core M9 integrity rule).
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def label_for(score: float, *, neutral_band: float = 10.0) -> str:
    """Three-way label from a ``[-100, +100]`` score."""
    if score > neutral_band:
        return "bullish"
    if score < -neutral_band:
        return "bearish"
    return "neutral"


@dataclass(frozen=True)
class SentimentScore:
    """A single model's assessment of one text.

    Attributes:
        score: Normalised sentiment in ``[-100, +100]`` (negative = bearish).
        confidence: Calibrated-ish confidence in ``[0, 1]``.
        label: ``bullish`` / ``bearish`` / ``neutral``.
        probabilities: Class probabilities ``{positive, negative, neutral}``.
        model: Model identifier (e.g. ``finbert``).
        available: False when the model could not run (dependency/weights
            missing); callers must treat an unavailable score as *no evidence*,
            never as neutral evidence.
    """

    score: float
    confidence: float
    label: str
    probabilities: dict[str, float] = field(default_factory=dict)
    model: str = "unknown"
    available: bool = True

    @classmethod
    def unavailable(cls, model: str) -> "SentimentScore":
        return cls(
            score=0.0,
            confidence=0.0,
            label="neutral",
            probabilities={},
            model=model,
            available=False,
        )

    @classmethod
    def from_probabilities(
        cls, pos: float, neg: float, neu: float, *, model: str
    ) -> "SentimentScore":
        """Build a score from class probabilities.

        Score = ``100 * (pos - neg)``; confidence = ``1 - neu`` tempered by the
        margin between the dominant directional class and its opposite.
        """
        total = pos + neg + neu
        if total <= 0:
            return cls.unavailable(model)
        pos, neg, neu = pos / total, neg / total, neu / total
        score = clamp(100.0 * (pos - neg), -100.0, 100.0)
        directional = pos + neg
        confidence = clamp(directional * (1.0 - min(pos, neg) / max(directional, 1e-9)), 0.0, 1.0)
        return cls(
            score=score,
            confidence=confidence,
            label=label_for(score),
            probabilities={"positive": pos, "negative": neg, "neutral": neu},
            model=model,
            available=True,
        )


class SentimentModel(abc.ABC):
    """Abstract base for a financial sentiment model."""

    name: str = "base"

    @property
    @abc.abstractmethod
    def available(self) -> bool:
        """Whether this model can actually run right now."""

    @abc.abstractmethod
    def score_text(self, text: str) -> SentimentScore:
        """Score a single text."""

    def score_batch(self, texts: list[str]) -> list[SentimentScore]:
        """Score many texts. Default is a loop; override for real batching."""
        return [self.score_text(t) for t in texts]
