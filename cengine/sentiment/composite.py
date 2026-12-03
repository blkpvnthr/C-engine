"""Composite market sentiment (M9 §7).

Fuses the eight quantitative dimensions (plus the financial-news NLP dimension)
into a single composite score in ``[-100, +100]`` with an explicit evidence
coverage and confidence. Weights are renormalised over the dimensions that are
actually *present*; missing dimensions contribute nothing (never neutral). When
coverage falls below the configured floor -- or when the active market-data feed
has degraded from SIP to IEX -- the composite is flagged degraded-confidence.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import CompositeConfig
from .nlp.base import clamp
from .quant.dimensions import DimensionScore, MarketSnapshot, all_dimensions


@dataclass(frozen=True)
class CompositeSentiment:
    score: float  # -100..+100
    confidence: float  # 0..1
    coverage: float  # sum of present dimension weights (0..1)
    label: str
    degraded: bool
    feed: str  # active market-data feed at computation time
    dimensions: dict[str, DimensionScore] = field(default_factory=dict)
    weights_used: dict[str, float] = field(default_factory=dict)
    as_of_ns: int = 0

    def present_dimensions(self) -> dict[str, DimensionScore]:
        return {k: v for k, v in self.dimensions.items() if v.present}

    def as_row(self) -> dict:
        row = {
            "composite_sentiment": self.score,
            "composite_confidence": self.confidence,
            "evidence_coverage": self.coverage,
            "composite_label": self.label,
            "degraded": self.degraded,
            "active_feed": self.feed,
            "as_of_ns": self.as_of_ns,
        }
        for name, dim in self.dimensions.items():
            row[f"dim_{name}"] = dim.value if dim.present else None
            row[f"dim_{name}_present"] = dim.present
        return row


def _label(score: float) -> str:
    if score > 15:
        return "risk_on"
    if score < -15:
        return "risk_off"
    return "neutral"


class CompositeSentimentEngine:
    """Combines quantitative + news dimensions into one composite sentiment."""

    def __init__(self, config: CompositeConfig | None = None) -> None:
        self.config = config or CompositeConfig()

    def compute(
        self,
        snapshot: MarketSnapshot,
        *,
        news_score: float | None = None,
        news_confidence: float | None = None,
        feed: str = "sip",
        now_ns: int = 0,
    ) -> CompositeSentiment:
        dims = all_dimensions(snapshot, news_score=news_score, news_confidence=news_confidence)
        weights = self.config.dimension_weights

        present = {name: d for name, d in dims.items() if d.present}
        present_weight = sum(weights.get(name, 0.0) for name in present)

        if not present or present_weight <= 0:
            return CompositeSentiment(
                score=0.0,
                confidence=0.0,
                coverage=0.0,
                label="neutral",
                degraded=True,
                feed=feed,
                dimensions=dims,
                weights_used={},
                as_of_ns=now_ns,
            )

        weights_used = {name: weights.get(name, 0.0) / present_weight for name in present}
        score = clamp(
            sum(weights_used[name] * present[name].value for name in present), -100.0, 100.0
        )
        # Confidence: weighted dimension confidence, scaled by evidence coverage.
        weighted_conf = sum(weights_used[name] * present[name].confidence for name in present)
        coverage = present_weight  # fraction of total weight that is present
        confidence = clamp(weighted_conf * (0.5 + 0.5 * coverage), 0.0, 1.0)

        # Degraded if coverage below floor OR the active feed is not SIP (IEX
        # fallback => reduced breadth/volume fidelity; report honestly).
        degraded = coverage < self.config.min_coverage or feed.lower() != "sip"

        return CompositeSentiment(
            score=score,
            confidence=confidence,
            coverage=coverage,
            label=_label(score),
            degraded=degraded,
            feed=feed,
            dimensions=dims,
            weights_used=weights_used,
            as_of_ns=now_ns,
        )
