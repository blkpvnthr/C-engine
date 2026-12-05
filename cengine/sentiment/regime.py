"""Sentiment-first market-regime engine (M9 §9).

Sentiment evaluation is an explicit *upstream* dependency of regime assessment:
the composite sentiment + confidence + coverage drive a probability distribution
over eight regimes. Volatility shock is represented BOTH as a regime and as a
separate ``vol_shock`` stress feature, so overlapping directional and volatility
conditions stay distinguishable (a strong-risk-off directional read during a vol
spike is not collapsed into a single label).

Causality: only causally-available observations are used (the composite is
computed from completed bars + already-ingested news). No full-sequence smoothing
is applied; an optional HMM refinement (if hmmlearn is present) must use forward
*filtering* only. The deterministic baseline is authoritative until a learned
classifier is independently certified (CLAUDE.md: OOS/holdout before authority).

A feed transition alone never produces a regime transition (M9 §9) -- feed state
is not an input to the classifier; only market/sentiment observations are.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

REGIME_ENGINE_VERSION = "sentiment-regime-1.0.0"


class Regime(str, Enum):
    STRONG_RISK_ON = "strong_risk_on"
    WEAK_RISK_ON = "weak_risk_on"
    NEUTRAL_RANGE = "neutral_range"
    WEAK_RISK_OFF = "weak_risk_off"
    STRONG_RISK_OFF = "strong_risk_off"
    VOLATILITY_SHOCK = "volatility_shock"
    RECOVERY_REVERSAL = "recovery_reversal"
    UNCERTAIN = "uncertain"


ALL_REGIMES = tuple(Regime)

# Strategy posture recommendation per regime (advisory only; never authority).
_STRATEGY_BY_REGIME: dict[Regime, str] = {
    Regime.STRONG_RISK_ON: "trend_following_full_participation",
    Regime.WEAK_RISK_ON: "trend_pullback_reduced_size",
    Regime.NEUTRAL_RANGE: "mean_reversion_range_scalps",
    Regime.WEAK_RISK_OFF: "defensive_reduced_exposure",
    Regime.STRONG_RISK_OFF: "capital_preservation_minimal_exposure",
    Regime.VOLATILITY_SHOCK: "stand_aside_protective_exits_only",
    Regime.RECOVERY_REVERSAL: "selective_reentry_confirmation_required",
    Regime.UNCERTAIN: "quantitative_baseline_degraded_confidence",
}


@dataclass(frozen=True)
class VolatilityEnvironment:
    """Volatility stress inputs, kept separate from directional sentiment."""

    vix_level: float | None = None
    term_structure: float | None = None  # (VIX3M - VIX)/VIX3M; negative = backwardation
    realized_vol: float | None = None
    shock: bool = False  # True when a vol shock is detected
    stress: float = 0.0  # 0..1 continuous stress intensity


@dataclass(frozen=True)
class RegimeState:
    """Published regime assessment (M9 §9 required fields)."""

    regime: Regime
    previous_regime: Regime
    probabilities: dict[str, float]
    composite_sentiment: float
    dimension_scores: dict[str, float]
    confidence: float
    evidence_coverage: float
    regime_duration_updates: int
    transition_probability: float
    sentiment_acceleration: float
    volatility_environment: VolatilityEnvironment
    vol_shock: bool
    supporting_evidence: tuple[str, ...]
    conflicting_evidence: tuple[str, ...]
    strategy_recommendation: str
    engine_version: str
    data_version: str
    active_feed: str
    feed_coverage: float
    degraded_mode: bool
    as_of_ns: int = 0
    transitioned: bool = False

    def as_row(self) -> dict:
        row = {
            "event_timestamp_ns": self.as_of_ns,
            "as_of_ns": self.as_of_ns,
            "regime": self.regime.value,
            "previous_regime": self.previous_regime.value,
            "composite_sentiment": self.composite_sentiment,
            "confidence": self.confidence,
            "evidence_coverage": self.evidence_coverage,
            "regime_duration_updates": self.regime_duration_updates,
            "transition_probability": self.transition_probability,
            "sentiment_acceleration": self.sentiment_acceleration,
            "vol_shock": self.vol_shock,
            "vol_stress": self.volatility_environment.stress,
            "strategy_recommendation": self.strategy_recommendation,
            "engine_version": self.engine_version,
            "data_version": self.data_version,
            "active_feed": self.active_feed,
            "feed_coverage": self.feed_coverage,
            "degraded_mode": self.degraded_mode,
            "transitioned": self.transitioned,
            "source_feed": self.active_feed,
        }
        for name, val in self.probabilities.items():
            row[f"p_{name}"] = val
        return row


@dataclass(frozen=True)
class RegimeConfig:
    strong_threshold: float = 50.0  # |sentiment| above this => strong
    weak_threshold: float = 15.0  # |sentiment| above this => weak directional
    min_confidence: float = 0.25  # below => UNCERTAIN
    min_coverage: float = 0.40  # below => degraded / UNCERTAIN
    min_persistence_updates: int = 2  # hysteresis
    vol_shock_stress: float = 0.70  # stress above this => volatility_shock regime
    recovery_accel: float = 25.0  # sentiment acceleration to call recovery
    temperature: float = 22.0  # softmax temperature for the distribution


def detect_vol_environment(
    *, vix_level: float | None, term_structure: float | None, realized_vol: float | None
) -> VolatilityEnvironment:
    """Compute a continuous volatility-stress intensity and a shock flag."""
    stresses: list[float] = []
    if vix_level is not None:
        # ~15 -> 0, ~30 -> ~0.6, ~45 -> ~1.0
        stresses.append(_clamp01((vix_level - 15.0) / 30.0))
    if term_structure is not None and term_structure < 0:
        # Backwardation is acute stress.
        stresses.append(_clamp01(-term_structure * 5.0))
    if realized_vol is not None:
        # realized_vol as a per-bar stdev; 0.004 was the engine's high-vol mark.
        stresses.append(_clamp01(realized_vol / 0.008))
    stress = max(stresses) if stresses else 0.0
    return VolatilityEnvironment(
        vix_level=vix_level,
        term_structure=term_structure,
        realized_vol=realized_vol,
        shock=stress >= 0.70,
        stress=stress,
    )


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


class SentimentRegimeEngine:
    """Deterministic sentiment-first regime classifier with hysteresis."""

    def __init__(self, config: RegimeConfig | None = None) -> None:
        self.config = config or RegimeConfig()
        self._current = Regime.UNCERTAIN
        self._prev = Regime.UNCERTAIN
        self._pending: Regime | None = None
        self._pending_count = 0
        self._duration = 0
        self._last_sentiment: float | None = None

    @property
    def current_regime(self) -> Regime:
        return self._current

    def _affinities(
        self, sentiment: float, accel: float, vol: VolatilityEnvironment, confidence: float
    ) -> dict[Regime, float]:
        c = self.config
        aff: dict[Regime, float] = {r: 0.0 for r in ALL_REGIMES}
        # Directional affinities centred on sentiment magnitude.
        aff[Regime.STRONG_RISK_ON] = sentiment - c.strong_threshold
        aff[Regime.WEAK_RISK_ON] = -abs(sentiment - (c.weak_threshold + c.strong_threshold) / 2)
        aff[Regime.NEUTRAL_RANGE] = -abs(sentiment) + c.weak_threshold
        aff[Regime.WEAK_RISK_OFF] = -abs(sentiment + (c.weak_threshold + c.strong_threshold) / 2)
        aff[Regime.STRONG_RISK_OFF] = -sentiment - c.strong_threshold
        # Volatility shock scales with stress (separate from direction).
        aff[Regime.VOLATILITY_SHOCK] = (vol.stress - c.vol_shock_stress) * 100.0
        # Recovery/reversal: positive acceleration out of a risk-off state.
        recov = 0.0
        if self._current in {Regime.STRONG_RISK_OFF, Regime.WEAK_RISK_OFF, Regime.VOLATILITY_SHOCK}:
            recov = accel - c.recovery_accel
        aff[Regime.RECOVERY_REVERSAL] = recov
        # Uncertainty rises as confidence falls.
        aff[Regime.UNCERTAIN] = (c.min_confidence - confidence) * 120.0
        return aff

    def _softmax(self, aff: dict[Regime, float]) -> dict[str, float]:
        t = max(1e-6, self.config.temperature)
        mx = max(aff.values())
        exps = {r: math.exp((v - mx) / t) for r, v in aff.items()}
        z = sum(exps.values()) or 1.0
        return {r.value: exps[r] / z for r in ALL_REGIMES}

    def assess(
        self,
        *,
        composite_sentiment: float,
        confidence: float,
        coverage: float,
        dimension_scores: dict[str, float],
        vol_env: VolatilityEnvironment,
        active_feed: str = "sip",
        feed_coverage: float = 1.0,
        now_ns: int = 0,
        existing_direction: str | None = None,
    ) -> RegimeState:
        """Produce a regime assessment from sentiment (+ volatility stress)."""
        c = self.config
        accel = (
            0.0 if self._last_sentiment is None
            else (composite_sentiment - self._last_sentiment)
        )

        degraded = (
            confidence < c.min_confidence
            or coverage < c.min_coverage
            or active_feed.lower() != "sip"
        )

        aff = self._affinities(composite_sentiment, accel, vol_env, confidence)
        probs = self._softmax(aff)

        # Raw classification = argmax affinity, with hard overrides.
        raw = max(aff, key=lambda r: aff[r])
        if vol_env.stress >= c.vol_shock_stress:
            raw = Regime.VOLATILITY_SHOCK
        if confidence < c.min_confidence or coverage < c.min_coverage:
            raw = Regime.UNCERTAIN

        transitioned = self._apply_hysteresis(raw, vol_env)

        supporting, conflicting = self._evidence(
            composite_sentiment, confidence, coverage, vol_env, accel, dimension_scores,
            existing_direction,
        )

        # Transition probability = 1 - P(staying), from the distribution.
        transition_probability = round(1.0 - probs.get(self._current.value, 0.0), 4)

        self._last_sentiment = composite_sentiment

        return RegimeState(
            regime=self._current,
            previous_regime=self._prev,
            probabilities=probs,
            composite_sentiment=composite_sentiment,
            dimension_scores=dict(dimension_scores),
            confidence=confidence,
            evidence_coverage=coverage,
            regime_duration_updates=self._duration,
            transition_probability=transition_probability,
            sentiment_acceleration=accel,
            volatility_environment=vol_env,
            vol_shock=vol_env.shock,
            supporting_evidence=supporting,
            conflicting_evidence=conflicting,
            strategy_recommendation=_STRATEGY_BY_REGIME[self._current],
            engine_version=REGIME_ENGINE_VERSION,
            data_version="composite-1.0.0",
            active_feed=active_feed,
            feed_coverage=feed_coverage,
            degraded_mode=degraded,
            as_of_ns=now_ns,
            transitioned=transitioned,
        )

    def _apply_hysteresis(self, raw: Regime, vol_env: VolatilityEnvironment) -> bool:
        """Confirm a regime only after min_persistence consecutive raw votes.

        Volatility shock is allowed to transition immediately (risk event), as is
        any move *into* UNCERTAIN (fail-safe)."""
        if raw == self._current:
            self._pending = None
            self._pending_count = 0
            self._duration += 1
            return False

        immediate = raw in {Regime.VOLATILITY_SHOCK, Regime.UNCERTAIN}
        if immediate:
            self._prev = self._current
            self._current = raw
            self._pending = None
            self._pending_count = 0
            self._duration = 0
            return True

        if self._pending == raw:
            self._pending_count += 1
        else:
            self._pending = raw
            self._pending_count = 1

        if self._pending_count >= self.config.min_persistence_updates:
            self._prev = self._current
            self._current = raw
            self._pending = None
            self._pending_count = 0
            self._duration = 0
            return True

        self._duration += 1
        return False

    def _evidence(
        self, sentiment, confidence, coverage, vol_env, accel, dims, existing_direction
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        support: list[str] = []
        conflict: list[str] = []
        if sentiment > self.config.weak_threshold:
            support.append(f"composite sentiment risk-on ({sentiment:+.0f})")
        elif sentiment < -self.config.weak_threshold:
            support.append(f"composite sentiment risk-off ({sentiment:+.0f})")
        if vol_env.shock:
            support.append(f"volatility shock (stress {vol_env.stress:.2f})")
        if accel > self.config.recovery_accel:
            support.append(f"positive sentiment acceleration ({accel:+.0f})")
        if confidence < self.config.min_confidence:
            conflict.append(f"low confidence ({confidence:.2f})")
        if coverage < self.config.min_coverage:
            conflict.append(f"low evidence coverage ({coverage:.2f})")
        # Cross-check against the existing multi-dim engine's direction, if given.
        if existing_direction:
            ed = existing_direction.lower()
            if ("bull" in ed and sentiment < -self.config.weak_threshold) or (
                "bear" in ed and sentiment > self.config.weak_threshold
            ):
                conflict.append(f"existing engine direction={existing_direction} disagrees")
            else:
                support.append(f"existing engine direction={existing_direction} agrees")
        # Per-dimension confirmation.
        agree = sum(
            1 for v in dims.values()
            if (v > 0) == (sentiment > 0) and abs(v) > self.config.weak_threshold
        )
        if agree:
            support.append(f"{agree} dimensions confirm direction")
        return tuple(support), tuple(conflict)
