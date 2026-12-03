"""Decision attribution and ML/RL feedback persistence (M9 §13).

Persists the complete sentiment-conditioned decision context (sentiment, regime,
dimensions, NLP model versions, narratives, candidate opportunities, strategy
recommendations, actual engine decisions, feed coverage/quality, transition
events) and, when outcomes become known, realized returns/costs/excursions. This
is the training substrate for the governed learning platform; it never routes
orders and carries no execution authority.

It writes to the sentiment lakehouse gold ``decision_attribution`` /
``execution_outcomes`` datasets and, when an existing ``DecisionEventSink`` is
supplied, mirrors advisories through the repository's nonblocking decision-event
channel (the same channel the strategy bridge already uses), so no new plumbing
is introduced.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from .composite import CompositeSentiment
from .lakehouse import SentimentLakehouse
from .regime import RegimeState

LOGGER = logging.getLogger(__name__)


@dataclass
class SentimentDecisionContext:
    """The full context captured at an assessment (shadow-mode advisory)."""

    decision_id: str
    as_of_ns: int
    composite_score: float
    composite_confidence: float
    evidence_coverage: float
    regime: str
    previous_regime: str
    strategy_recommendation: str
    active_feed: str
    feed_coverage: float
    degraded_mode: bool
    dimension_scores: dict
    narratives: tuple[str, ...] = ()
    candidate_symbols: tuple[str, ...] = ()
    nlp_available_models: tuple[str, ...] = ()
    nlp_version: str = "ensemble-1.0.0"

    def as_row(self) -> dict:
        row = {
            "event_timestamp_ns": self.as_of_ns,
            "available_at_ns": self.as_of_ns,
            "decision_id": self.decision_id,
            "composite_sentiment": self.composite_score,
            "composite_confidence": self.composite_confidence,
            "evidence_coverage": self.evidence_coverage,
            "regime": self.regime,
            "previous_regime": self.previous_regime,
            "strategy_recommendation": self.strategy_recommendation,
            "active_feed": self.active_feed,
            "feed_coverage": self.feed_coverage,
            "degraded_mode": self.degraded_mode,
            "narratives": ",".join(self.narratives),
            "candidate_symbols": ",".join(self.candidate_symbols),
            "nlp_available_models": ",".join(self.nlp_available_models),
            "nlp_version": self.nlp_version,
            "source_feed": self.active_feed,
            "shadow_mode": True,
        }
        for name, val in self.dimension_scores.items():
            row[f"dim_{name}"] = val
        return row


class SentimentAttributionRecorder:
    """Persists decision context + realized outcomes for the learning platform."""

    def __init__(self, lakehouse: SentimentLakehouse, *, decision_sink=None) -> None:
        self._lh = lakehouse
        self._sink = decision_sink
        self._seq = 0

    def _next_id(self, now_ns: int) -> str:
        self._seq += 1
        return f"sent-{now_ns}-{self._seq:06d}"

    def record_assessment(
        self,
        composite: CompositeSentiment,
        regime: RegimeState,
        *,
        candidate_symbols: tuple[str, ...] = (),
        narratives: tuple[str, ...] = (),
        nlp_available_models: tuple[str, ...] = (),
    ) -> SentimentDecisionContext:
        """Capture + persist one sentiment-conditioned assessment (shadow)."""
        ctx = SentimentDecisionContext(
            decision_id=self._next_id(regime.as_of_ns),
            as_of_ns=regime.as_of_ns,
            composite_score=composite.score,
            composite_confidence=composite.confidence,
            evidence_coverage=composite.coverage,
            regime=regime.regime.value,
            previous_regime=regime.previous_regime.value,
            strategy_recommendation=regime.strategy_recommendation,
            active_feed=regime.active_feed,
            feed_coverage=regime.feed_coverage,
            degraded_mode=regime.degraded_mode,
            dimension_scores={k: v.value for k, v in composite.dimensions.items() if v.present},
            narratives=narratives,
            candidate_symbols=candidate_symbols,
            nlp_available_models=nlp_available_models,
        )
        try:
            self._lh.write_decision_attribution([ctx.as_row()], feed=regime.active_feed)
            self._lh.write_composite_sentiment(composite.as_row(), feed=composite.feed)
            self._lh.write_market_regime(regime.as_row(), feed=regime.active_feed)
            if regime.transitioned:
                self._lh.write_regime_transition(
                    {
                        "event_timestamp_ns": regime.as_of_ns,
                        "from_regime": regime.previous_regime.value,
                        "to_regime": regime.regime.value,
                        "transition_probability": regime.transition_probability,
                        "composite_sentiment": composite.score,
                        "confidence": regime.confidence,
                    },
                    feed=regime.active_feed,
                )
        except Exception as exc:  # noqa: BLE001 - persistence is never fatal
            LOGGER.warning("attribution persistence failed: %s", exc)

        # Mirror a regime transition through the existing decision-event channel.
        if self._sink is not None and regime.transitioned:
            try:
                emit = getattr(self._sink, "record_regime_transition", None)
                if emit is not None:
                    emit(regime, regime.as_of_ns)
            except Exception:  # noqa: BLE001
                pass
        return ctx

    def record_outcome(
        self,
        *,
        decision_id: str,
        symbol: str,
        realized_return: float,
        realized_pnl_ticks: float,
        holding_ns: int,
        transaction_cost: float,
        mfe: float,
        mae: float,
        exit_reason: str,
        active_feed: str,
        now_ns: int,
    ) -> None:
        """Persist a realized execution outcome tied to a sentiment decision."""
        row = {
            "event_timestamp_ns": now_ns,
            "available_at_ns": now_ns,
            "decision_id": decision_id,
            "symbol": symbol,
            "realized_return": realized_return,
            "realized_pnl_ticks": realized_pnl_ticks,
            "holding_ns": holding_ns,
            "transaction_cost": transaction_cost,
            "max_favorable_excursion": mfe,
            "max_adverse_excursion": mae,
            "exit_reason": exit_reason,
            "active_feed": active_feed,
            "source_feed": active_feed,
        }
        try:
            self._lh.write_execution_outcomes([row], feed=active_feed)
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("outcome persistence failed: %s", exc)
