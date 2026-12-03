"""Financial sentiment ensemble (M9 §6).

Fuses FinBERT (primary) + Financial RoBERTa + FinVADER using confidence-weighted
member scores over the configured experimental priors (0.60 / 0.25 / 0.15).

Design rules enforced here (from M9):
  * Unavailable members contribute *no evidence* (weight dropped, not treated as
    neutral); weights are renormalised over available members.
  * Model disagreement is measured and surfaced; correlated agreement is not
    mistaken for independent verification.
  * Below a calibrated-confidence floor the ensemble *abstains* (flagged), rather
    than emitting a low-conviction directional call.
  * VADER is kept as an extra lightweight baseline but is not a weighted member
    by default (FinVADER subsumes it for finance text); it is exposed for
    disagreement/telemetry.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from ..config import EnsembleConfig
from .base import SentimentModel, SentimentScore, clamp, label_for
from .lexicon import FinVaderModel, VaderModel
from .transformer import FinancialRobertaModel, FinBertModel


@dataclass(frozen=True)
class EnsembleResult:
    """Fused sentiment over one text (or aggregate)."""

    score: float  # -100..+100
    confidence: float  # 0..1 (calibrated-ish)
    label: str
    abstained: bool
    disagreement: float  # 0..1 normalised stddev across available members
    contested: bool
    coverage: float = 1.0  # share of configured member-priors actually present
    degraded: bool = False  # transformer tier unavailable -> lower-quality fallback
    members: dict[str, SentimentScore] = field(default_factory=dict)
    weights_used: dict[str, float] = field(default_factory=dict)
    available_models: tuple[str, ...] = ()

    def as_row(self) -> dict:
        return {
            "sentiment_score": self.score,
            "sentiment_confidence": self.confidence,
            "sentiment_label": self.label,
            "abstained": self.abstained,
            "model_disagreement": self.disagreement,
            "contested": self.contested,
            "model_coverage": self.coverage,
            "degraded": self.degraded,
            "available_models": ",".join(self.available_models),
            **{f"member_{m}": s.score for m, s in self.members.items() if s.available},
        }


class FinancialSentimentEnsemble:
    """Confidence-weighted FinBERT/RoBERTa/FinVADER ensemble."""

    def __init__(
        self,
        config: EnsembleConfig | None = None,
        *,
        finbert: SentimentModel | None = None,
        roberta: SentimentModel | None = None,
        finvader: SentimentModel | None = None,
        vader: SentimentModel | None = None,
    ) -> None:
        self.config = config or EnsembleConfig()
        self.finbert = finbert or (FinBertModel() if self.config.enable_finbert else None)
        self.roberta = roberta or (FinancialRobertaModel() if self.config.enable_roberta else None)
        self.finvader = finvader or FinVaderModel()
        self.vader = vader or VaderModel()

    # ------------------------------------------------------------------ members
    def _weighted_members(self) -> list[tuple[str, SentimentModel, float]]:
        out: list[tuple[str, SentimentModel, float]] = []
        if self.finbert is not None:
            out.append(("finbert", self.finbert, self.config.finbert_weight))
        if self.roberta is not None:
            out.append(("roberta", self.roberta, self.config.roberta_weight))
        out.append(("finvader", self.finvader, self.config.finvader_weight))
        return out

    def available_models(self) -> tuple[str, ...]:
        names = [name for name, m, _ in self._weighted_members() if m.available]
        if self.vader.available:
            names.append("vader")
        return tuple(names)

    # -------------------------------------------------------------------- score
    def score_text(self, text: str) -> EnsembleResult:
        triples = [(name, m.score_text(text), w) for name, m, w in self._weighted_members()]
        return self._fuse(triples, extra={"vader": self.vader.score_text(text)})

    def score_batch(self, texts: list[str]) -> list[EnsembleResult]:
        member_outputs = {
            name: (m.score_batch(texts), w) for name, m, w in self._weighted_members()
        }
        vader_scores = self.vader.score_batch(texts)
        results: list[EnsembleResult] = []
        for i in range(len(texts)):
            triples = [(name, scores[i], w) for name, (scores, w) in member_outputs.items()]
            results.append(self._fuse(triples, extra={"vader": vader_scores[i]}))
        return results

    # --------------------------------------------------------------------- fuse
    def _fuse(
        self,
        member_scores: list[tuple[str, SentimentScore, float]],
        *,
        extra: dict[str, SentimentScore] | None = None,
    ) -> EnsembleResult:
        extra = extra or {}
        members: dict[str, SentimentScore] = {name: s for name, s, _ in member_scores}
        members.update(extra)

        available = [(name, s, w) for name, s, w in member_scores if s.available and w > 0]
        available_names = tuple(
            [n for n, s, _ in member_scores if s.available]
            + [n for n, s in extra.items() if s.available]
        )

        if not available:
            return EnsembleResult(
                score=0.0,
                confidence=0.0,
                label="neutral",
                abstained=True,
                disagreement=0.0,
                contested=False,
                coverage=0.0,
                degraded=True,
                members=members,
                weights_used={},
                available_models=available_names,
            )

        # Effective weight = prior * member confidence. Renormalise over present.
        eff = {name: w * max(s.confidence, 1e-6) for name, s, w in available}
        total_w = sum(eff.values())
        weights_used = {name: (eff[name] / total_w) for name in eff}

        fused_score = sum(weights_used[name] * s.score for name, s, _ in available)
        fused_score = clamp(fused_score, -100.0, 100.0)

        # Coverage: share of the configured member-priors actually present. Used
        # to FLAG degraded mode and apply a *gentle* confidence discount -- not to
        # zero out the lexicon fallback. When the transformer tier is down the
        # ensemble still emits a (lower-confidence, degraded-flagged) score rather
        # than abstaining on everything.
        # prior_total is the FULL configured member-prior mass (FinBERT + RoBERTa +
        # FinVADER), independent of whether a member was constructed. This makes
        # coverage honest whether the transformer tier is disabled-by-config OR
        # unavailable-at-runtime: either way its prior mass is "missing".
        cfg = self.config
        prior_total = cfg.finbert_weight + cfg.roberta_weight + cfg.finvader_weight
        present_prior = sum(w for _, s, w in member_scores if s.available and w > 0)
        coverage = clamp(present_prior / prior_total, 0.0, 1.0) if prior_total else 0.0
        coverage_factor = 0.6 + 0.4 * coverage  # [0.6, 1.0]
        weighted_conf = sum(weights_used[name] * s.confidence for name, s, _ in available)

        # Disagreement: normalised stddev of member directional scores across ALL
        # available members (incl. the vader baseline) in [-100, 100] -> [0, 1].
        dir_scores = [s.score for _, s in members.items() if s.available]
        disagreement = 0.0
        if len(dir_scores) >= 2:
            disagreement = clamp(statistics.pstdev(dir_scores) / 100.0, 0.0, 1.0)
        contested = disagreement >= self.config.disagreement_flag

        confidence = clamp(
            weighted_conf * coverage_factor * (1.0 - 0.5 * disagreement), 0.0, 1.0
        )
        abstained = confidence < self.config.abstain_below
        # Degraded when the transformer tier (FinBERT/RoBERTa, the bulk of the
        # prior mass) is absent and we are running on the lexicon fallback.
        degraded = coverage < 0.6

        return EnsembleResult(
            score=0.0 if abstained else fused_score,
            confidence=confidence,
            label="neutral" if abstained else label_for(fused_score),
            abstained=abstained,
            disagreement=disagreement,
            contested=contested,
            coverage=coverage,
            degraded=degraded,
            members=members,
            weights_used=weights_used,
            available_models=available_names,
        )
