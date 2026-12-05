"""Sentiment-intelligence service: orchestrates the M9 §5 pipeline.

Ties together ingestion -> NLP ensemble -> entity mapping -> semantic dedup/
clustering -> time-decayed market/sector/ticker aggregation -> SIP-primary quant
fusion -> sentiment-first regime classification -> attribution. It is the single
object the engine constructs and drives; all heavy work is pure/synchronous so
the engine can offload it with ``asyncio.to_thread`` and never block execution.

Integrity rules enforced:
  * Correlated coverage is de-duplicated (one representative per event cluster)
    before weighting, so agreement among copies of the same story is not counted
    as independent confirmation.
  * Market-wide, sector and ticker sentiment are kept distinct; positive article
    language is not treated as bullish for the whole market.
  * Missing inputs stay missing; coverage + degraded flags are reported honestly.
  * A feed transition is persisted as feed provenance only -- never as a regime
    transition.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field

from .attribution import SentimentAttributionRecorder
from .composite import CompositeSentiment, CompositeSentimentEngine
from .config import SentimentConfig
from .feed.manager import FeedManager
from .lakehouse import SentimentLakehouse
from .nlp.dedup import EventDeduplicator
from .nlp.ensemble import FinancialSentimentEnsemble
from .nlp.entities import EntityExtractor
from .quant.dimensions import MarketSnapshot
from .regime import (
    RegimeState,
    SentimentRegimeEngine,
    VolatilityEnvironment,
    detect_vol_environment,
)

LOGGER = logging.getLogger(__name__)
NS_PER_MIN = 60 * 1_000_000_000

# Source reliability priors (experimental; learnable via governed validation).
SOURCE_RELIABILITY: dict[str, float] = {
    "cnbc": 0.9,
    "marketwatch": 0.85,
    "yahoo_finance": 0.8,
    "nyt_markets": 0.9,
    "business_insider": 0.7,
    "cnn_fear_greed": 1.0,  # quantitative
}


@dataclass
class NewsAggregate:
    """Market-level news sentiment after dedup + time-decay weighting."""

    score: float  # -100..+100
    confidence: float  # 0..1
    n_documents: int
    n_clusters: int
    ticker_sentiment: dict[str, float] = field(default_factory=dict)
    fear_greed: float | None = None

    @property
    def present(self) -> bool:
        return self.n_clusters > 0


@dataclass
class AssessmentResult:
    composite: CompositeSentiment
    regime: RegimeState
    news: NewsAggregate
    label: str
    now_ns: int


class SentimentIntelligenceService:
    """Stateful orchestrator for the sentiment/regime subsystem."""

    def __init__(
        self,
        config: SentimentConfig | None = None,
        *,
        lakehouse: SentimentLakehouse | None = None,
        source_registry=None,
        ensemble: FinancialSentimentEnsemble | None = None,
        decision_sink=None,
        known_symbols: set[str] | None = None,
    ) -> None:
        self.config = config or SentimentConfig()
        self.ensemble = ensemble or FinancialSentimentEnsemble(self.config.ensemble)
        self.entities = EntityExtractor(known_symbols=known_symbols)
        self.dedup = EventDeduplicator()
        self.composite_engine = CompositeSentimentEngine(self.config.composite)
        self.regime_engine = SentimentRegimeEngine()
        # Non-authoritative learned regime candidates (HMM/GBM). Research-only until
        # certified; exposed for observability. Construction never raises.
        try:
            from .regime_candidates import RegimeCandidateEnsemble

            self.regime_candidates = RegimeCandidateEnsemble()
        except Exception:  # noqa: BLE001
            self.regime_candidates = None
        self.feed_manager = FeedManager(self.config.feed)
        self.lakehouse = lakehouse or SentimentLakehouse(root=self.config.lakehouse_root)
        self.attribution = SentimentAttributionRecorder(self.lakehouse, decision_sink=decision_sink)
        self._registry = source_registry
        self._last_assessment: AssessmentResult | None = None
        self._last_news: NewsAggregate | None = None

    # ------------------------------------------------------------- news pipeline
    def ingest_and_score(self, now_ns: int | None = None) -> NewsAggregate:
        """Fetch sources, score + dedup + time-decay aggregate (synchronous)."""
        now_ns = now_ns or time.time_ns()
        if self._registry is None:
            return NewsAggregate(0.0, 0.0, 0, 0)
        try:
            docs = self._registry.fetch_all(now_ns)
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("source fetch failed: %s", exc)
            docs = []
        fear_greed = self._extract_fear_greed(docs)
        text_docs = [
            d for d in docs
            if getattr(d, "text", "") and "fear_greed" not in getattr(d, "extras", {})
        ]
        agg = self._aggregate_news(text_docs, now_ns, fear_greed=fear_greed)
        self._persist_news(text_docs, now_ns)
        self._last_news = agg
        return agg

    def _extract_fear_greed(self, docs) -> float | None:
        for d in docs:
            fg = getattr(d, "extras", {}).get("fear_greed")
            if fg is not None:
                try:
                    return float(fg)
                except (TypeError, ValueError):
                    return None
        return None

    def _aggregate_news(self, docs, now_ns: int, *, fear_greed: float | None) -> NewsAggregate:
        if not docs:
            return NewsAggregate(0.0, 0.0, 0, 0, fear_greed=fear_greed)
        texts = [f"{getattr(d, 'title', '')}. {getattr(d, 'text', '')}".strip() for d in docs]
        scores = self.ensemble.score_batch(texts)

        # One representative per event cluster (highest confidence) to avoid
        # double-weighting correlated coverage.
        self.dedup.reset()
        clusters: dict[str, dict] = {}
        ticker_acc: dict[str, list[tuple[float, float]]] = {}
        for doc, text, sc in zip(docs, texts, scores, strict=True):
            if sc.abstained:  # no available models or sub-threshold conviction
                continue
            cid = self.dedup.assign(text).cluster_id
            reliability = SOURCE_RELIABILITY.get(getattr(doc, "source", ""), 0.6)
            recency = self._recency_weight(getattr(doc, "event_timestamp_ns", now_ns), now_ns)
            weight = max(sc.confidence, 1e-3) * reliability * recency
            rep = clusters.get(cid)
            if rep is None or sc.confidence > rep["conf"]:
                clusters[cid] = {"score": sc.score, "weight": weight, "conf": sc.confidence}
            # Ticker-level attribution (distinct from market-wide).
            for tick in self.entities.extract(text).tickers:
                ticker_acc.setdefault(tick, []).append((sc.score, weight))

        if not clusters:
            return NewsAggregate(0.0, 0.0, len(docs), 0, fear_greed=fear_greed)

        tot_w = sum(c["weight"] for c in clusters.values()) or 1.0
        market_score = sum(c["score"] * c["weight"] for c in clusters.values()) / tot_w
        avg_conf = sum(c["conf"] for c in clusters.values()) / len(clusters)
        # Confidence grows with distinct corroborating clusters (log-damped).
        breadth = min(1.0, math.log1p(len(clusters)) / math.log1p(10))
        confidence = max(0.0, min(1.0, avg_conf * (0.5 + 0.5 * breadth)))

        ticker_sentiment = {
            t: sum(s * w for s, w in lst) / (sum(w for _, w in lst) or 1.0)
            for t, lst in ticker_acc.items()
        }
        return NewsAggregate(
            score=market_score,
            confidence=confidence,
            n_documents=len(docs),
            n_clusters=len(clusters),
            ticker_sentiment=ticker_sentiment,
            fear_greed=fear_greed,
        )

    def _recency_weight(self, event_ns: int, now_ns: int) -> float:
        if not event_ns or event_ns <= 0:
            return 0.5
        age_min = max(0.0, (now_ns - event_ns) / NS_PER_MIN)
        hl = max(1.0, self.config.composite.news_halflife_minutes)
        return math.exp(-math.log(2) * age_min / hl)

    def _persist_news(self, docs, now_ns: int) -> None:
        if not docs:
            return
        rows = []
        for d in docs:
            rows.append(
                {
                    "source": getattr(d, "source", ""),
                    "url": getattr(d, "url", ""),
                    "title": getattr(d, "title", ""),
                    "content_hash": getattr(d, "content_hash", ""),
                    "published_at_ns": getattr(d, "published_at_ns", 0),
                    "observed_at_ns": getattr(d, "fetched_at_ns", now_ns),
                    "event_timestamp_ns": getattr(d, "event_timestamp_ns", now_ns),
                }
            )
        try:
            self.lakehouse.ingest_news(rows)
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("news persistence failed: %s", exc)

    # ---------------------------------------------------------------- assessment
    def assess(
        self,
        snapshot: MarketSnapshot,
        *,
        label: str = "scheduled",
        now_ns: int | None = None,
        active_feed: str | None = None,
        feed_coverage: float = 1.0,
        news: NewsAggregate | None = None,
        existing_direction: str | None = None,
    ) -> AssessmentResult:
        """Run the sentiment-first assessment: quant+news -> composite -> regime."""
        now_ns = now_ns or time.time_ns()
        feed = active_feed or self.feed_manager.active_feed
        news = news if news is not None else (self._last_news or NewsAggregate(0.0, 0.0, 0, 0))

        composite = self.composite_engine.compute(
            snapshot,
            news_score=news.score if news.present else None,
            news_confidence=news.confidence if news.present else None,
            feed=feed,
            now_ns=now_ns,
        )

        vol_env = self._vol_env(snapshot, news)
        regime = self.regime_engine.assess(
            composite_sentiment=composite.score,
            confidence=composite.confidence,
            coverage=composite.coverage,
            dimension_scores={k: v.value for k, v in composite.dimensions.items() if v.present},
            vol_env=vol_env,
            active_feed=feed,
            feed_coverage=feed_coverage,
            now_ns=now_ns,
            existing_direction=existing_direction,
        )

        self.attribution.record_assessment(
            composite,
            regime,
            candidate_symbols=tuple(news.ticker_sentiment.keys()),
            nlp_available_models=self.ensemble.available_models(),
        )

        result = AssessmentResult(
            composite=composite, regime=regime, news=news, label=label, now_ns=now_ns
        )
        self._last_assessment = result
        return result

    def _vol_env(self, snapshot: MarketSnapshot, news: NewsAggregate) -> VolatilityEnvironment:
        vix = (snapshot.get("VIX") or {}).get("price")
        vix3m = (snapshot.get("VIX3M") or {}).get("price")
        ts = None
        if vix is not None and vix3m:
            try:
                ts = (float(vix3m) - float(vix)) / float(vix3m)
            except (TypeError, ValueError, ZeroDivisionError):
                ts = None
        # Realized vol proxy from SPY if present.
        rv = (snapshot.get("SPY") or {}).get("realized_vol")
        env = detect_vol_environment(
            vix_level=float(vix) if vix is not None else None,
            term_structure=ts,
            realized_vol=float(rv) if rv is not None else None,
        )
        # Fear & greed can corroborate a shock when VIX is unavailable.
        if news.fear_greed is not None and vix is None:
            stress = max(env.stress, (max(0.0, 25.0 - news.fear_greed) / 25.0))
            env = VolatilityEnvironment(
                vix_level=None,
                term_structure=ts,
                realized_vol=env.realized_vol,
                shock=stress >= 0.70,
                stress=stress,
            )
        return env

    # ---------------------------------------------------------------- feed glue
    def observe_feed_event(self, feed: str, now_ns: int, *, latency_s: float = 0.0) -> None:
        self.feed_manager.observe_event(feed, now_ns, latency_s=latency_s)

    def observe_feed_failure(self, feed: str, now_ns: int, *, kind: str = "disconnect") -> None:
        self.feed_manager.observe_failure(feed, now_ns, kind=kind)

    def evaluate_feed(self, now_ns: int, *, market_active: bool = True):
        decision = self.feed_manager.evaluate(now_ns, market_active=market_active)
        if decision.should_switch and decision.transition is not None:
            try:
                self.lakehouse.record_feed_transition(decision.transition.as_row())
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("feed transition persistence failed: %s", exc)
        return decision

    # ---------------------------------------------------------------- telemetry
    def dashboard_stats(self) -> dict:
        """Return the dict consumed by the dashboard panels (§15). Never raises."""
        try:
            fs = self.feed_manager.status()
            a = self._last_assessment
            news = self._last_news
            stats = {
                "feed": {
                    "requested": fs.requested_feed,
                    "active": fs.active_feed,
                    "state": fs.state,
                    "failovers": fs.failover_count,
                    "degraded": fs.degraded,
                    "last_transition": fs.last_transition,
                    "sip_health": fs.sip_health,
                    "iex_health": fs.iex_health,
                },
                "models": {
                    "available": list(self.ensemble.available_models()),
                    "finbert": self.ensemble.finbert.available if self.ensemble.finbert else False,
                    "roberta": self.ensemble.roberta.available if self.ensemble.roberta else False,
                    "finvader": self.ensemble.finvader.available,
                    "regime_candidates": (
                        {s.name: {"available": s.available, "backend": s.backend}
                         for s in self.regime_candidates.statuses()}
                        if self.regime_candidates is not None else {}
                    ),
                },
                "sources": self._source_health(),
                "lakehouse": self.lakehouse.stats(),
            }
            if a is not None:
                stats["sentiment"] = {
                    "composite": round(a.composite.score, 1),
                    "confidence": round(a.composite.confidence, 2),
                    "coverage": round(a.composite.coverage, 2),
                    "label": a.composite.label,
                    "degraded": a.composite.degraded,
                    "dimensions": {
                        k: round(v.value, 1) for k, v in a.composite.dimensions.items() if v.present
                    },
                    "news_score": round(news.score, 1) if news and news.present else None,
                    "news_clusters": news.n_clusters if news else 0,
                }
                stats["regime"] = {
                    "current": a.regime.regime.value,
                    "previous": a.regime.previous_regime.value,
                    "confidence": round(a.regime.confidence, 2),
                    "coverage": round(a.regime.evidence_coverage, 2),
                    "duration": a.regime.regime_duration_updates,
                    "transition_prob": round(a.regime.transition_probability, 2),
                    "vol_shock": a.regime.vol_shock,
                    "strategy": a.regime.strategy_recommendation,
                    "degraded": a.regime.degraded_mode,
                }
            return stats
        except Exception as exc:  # noqa: BLE001 - dashboard stats never raise
            LOGGER.debug("dashboard_stats failed: %s", exc)
            return {}

    def _source_health(self) -> list[dict]:
        if self._registry is None:
            return []
        try:
            return [
                {
                    "name": h.name,
                    "available": h.available,
                    "total_fetched": h.total_fetched,
                    "consecutive_failures": h.consecutive_failures,
                    "circuit_open": h.circuit_open,
                }
                for h in self._registry.health()
            ]
        except Exception:  # noqa: BLE001
            return []

    @property
    def last_assessment(self) -> AssessmentResult | None:
        return self._last_assessment
