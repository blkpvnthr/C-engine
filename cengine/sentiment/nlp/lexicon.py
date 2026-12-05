"""Lexicon sentiment baselines: VADER and FinVADER (M9 §2 fallback tier).

These are the *always-available* members of the ensemble. They require no model
downloads and no GPU, so they guarantee the subsystem can always produce a
sentiment score (in a degraded-confidence mode) even when the transformer tier
is unavailable. FinVADER augments VADER with finance-specific lexicons
(SentiBignomics + Henry), making it the preferred lightweight financial baseline.
"""

from __future__ import annotations

from .base import SentimentModel, SentimentScore, clamp, label_for


def _probs_from_compound(compound: float, neutral_mass: float) -> dict[str, float]:
    """Synthesize {positive, negative, neutral} from a VADER-style compound.

    ``neutral_mass`` is the share of neutral tokens in ``[0, 1]``. The remaining
    directional mass is split by the sign/strength of ``compound``.
    """
    neu = clamp(neutral_mass, 0.0, 1.0)
    directional = 1.0 - neu
    # Map compound [-1, 1] to a positive fraction [0, 1] of the directional mass.
    pos_frac = (compound + 1.0) / 2.0
    pos = directional * pos_frac
    neg = directional * (1.0 - pos_frac)
    return {"positive": pos, "negative": neg, "neutral": neu}


class VaderModel(SentimentModel):
    """General-purpose VADER sentiment (baseline)."""

    name = "vader"

    def __init__(self) -> None:
        self._analyzer = None
        try:
            from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

            self._analyzer = SentimentIntensityAnalyzer()
        except Exception:  # noqa: BLE001 - optional dependency; degrade cleanly
            self._analyzer = None

    @property
    def available(self) -> bool:
        return self._analyzer is not None

    def score_text(self, text: str) -> SentimentScore:
        if self._analyzer is None or not text or not text.strip():
            return SentimentScore.unavailable(self.name)
        s = self._analyzer.polarity_scores(text)
        compound = float(s.get("compound", 0.0))
        probs = {
            "positive": float(s.get("pos", 0.0)),
            "negative": float(s.get("neg", 0.0)),
            "neutral": float(s.get("neu", 1.0)),
        }
        score = clamp(100.0 * compound, -100.0, 100.0)
        confidence = clamp(abs(compound), 0.0, 1.0)
        return SentimentScore(
            score=score,
            confidence=confidence,
            label=label_for(score),
            probabilities=probs,
            model=self.name,
            available=True,
        )


class FinVaderModel(SentimentModel):
    """Finance-tuned VADER (SentiBignomics + Henry lexicons)."""

    name = "finvader"

    def __init__(self) -> None:
        self._fn = None
        try:
            from finvader import finvader

            self._fn = finvader
            # Smoke-test so an import that fails at call time still degrades.
            self._fn("test", use_sentibignomics=True, use_henry=True, indicator="compound")
        except Exception:  # noqa: BLE001 - optional dependency; degrade cleanly
            self._fn = None

    @property
    def available(self) -> bool:
        return self._fn is not None

    def score_text(self, text: str) -> SentimentScore:
        if self._fn is None or not text or not text.strip():
            return SentimentScore.unavailable(self.name)
        try:
            compound = float(
                self._fn(text, use_sentibignomics=True, use_henry=True, indicator="compound")
            )
        except Exception:  # noqa: BLE001 - per-text robustness
            return SentimentScore.unavailable(self.name)
        score = clamp(100.0 * compound, -100.0, 100.0)
        confidence = clamp(abs(compound), 0.0, 1.0)
        # Neutral mass inferred from how close the compound is to zero.
        neutral_mass = clamp(1.0 - abs(compound), 0.0, 1.0)
        return SentimentScore(
            score=score,
            confidence=confidence,
            label=label_for(score),
            probabilities=_probs_from_compound(compound, neutral_mass),
            model=self.name,
            available=True,
        )
