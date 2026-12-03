"""Configuration for the sentiment-intelligence / regime subsystem (Milestone 9).

Everything here is env-driven and reconciled with the repository's existing
``CENGINE_*`` conventions (see ``market_data/feed.py`` and ``trade.py``'s
``load_runtime_env``). Defaults are chosen so the subsystem degrades gracefully:

  * SIP is the *policy* default feed with automatic IEX fallback (M9 §4). The
    low-level :func:`market_data.feed.resolve_feed` default remains ``iex`` for
    backward compatibility; this policy layer is the authority that flips the
    engine to SIP-primary and owns the fallback/recovery pair.
  * Heavy NLP models (FinBERT / RoBERTa / spaCy / sentence-transformers) are
    *optional*. When their packages or weights are unavailable the ensemble
    degrades to the always-available lexicon baselines (VADER / FinVADER) and
    reports degraded confidence rather than fabricating a healthy state.

No secrets live here. Credentials are read from the existing ``.env`` by
``trade.load_runtime_env`` (ALPACA_* / APCA_*).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_bool(key: str, default: bool) -> bool:
    raw = os.environ.get(key)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(key: str, default: int) -> int:
    try:
        return int(os.environ.get(key, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(key: str, default: float) -> float:
    try:
        return float(os.environ.get(key, str(default)))
    except (TypeError, ValueError):
        return default


def _env_str(key: str, default: str) -> str:
    val = os.environ.get(key)
    return val.strip() if val and val.strip() else default


# --------------------------------------------------------------------------- feed
@dataclass(frozen=True)
class FeedPolicyConfig:
    """SIP-primary / IEX-fallback policy (M9 §4).

    These names mirror the milestone's suggested configuration and are read from
    the environment. ``primary``/``fallback`` are validated against the feed
    labels known to :mod:`market_data.feed`.
    """

    primary: str = "sip"
    fallback: str = "iex"
    auto_fallback: bool = True
    auto_failback: bool = True
    failure_threshold: int = 3
    stale_seconds: float = 15.0
    recovery_seconds: float = 120.0
    failback_cooldown_seconds: float = 300.0
    iex_max_symbols: int = 30

    @classmethod
    def from_env(cls) -> "FeedPolicyConfig":
        return cls(
            primary=_env_str("CENGINE_ALPACA_FEED", "sip").lower(),
            fallback=_env_str("CENGINE_ALPACA_FALLBACK_FEED", "iex").lower(),
            auto_fallback=_env_bool("CENGINE_ALPACA_AUTO_FALLBACK", True),
            auto_failback=_env_bool("CENGINE_ALPACA_AUTO_FAILBACK", True),
            failure_threshold=_env_int("CENGINE_FEED_FAILURE_THRESHOLD", 3),
            stale_seconds=_env_float("CENGINE_FEED_STALE_SECONDS", 15.0),
            recovery_seconds=_env_float("CENGINE_FEED_RECOVERY_SECONDS", 120.0),
            failback_cooldown_seconds=_env_float(
                "CENGINE_FEED_FAILBACK_COOLDOWN_SECONDS", 300.0
            ),
            iex_max_symbols=_env_int("CENGINE_IEX_MAX_SYMBOLS", 30),
        )


# ------------------------------------------------------------------ nlp ensemble
@dataclass(frozen=True)
class EnsembleConfig:
    """Financial NLP ensemble weights (M9 §6). Weights are *experimental* initial
    priors; learned replacements must come only through governed validation."""

    finbert_weight: float = 0.60
    roberta_weight: float = 0.25
    finvader_weight: float = 0.15
    # Below this calibrated confidence the ensemble abstains (returns neutral w/
    # an explicit abstained flag) rather than emitting a low-conviction score.
    abstain_below: float = 0.15
    # Model-disagreement (stddev of member scores, normalised) above which the
    # output is flagged as contested.
    disagreement_flag: float = 0.45
    enable_finbert: bool = True
    enable_roberta: bool = True

    @classmethod
    def from_env(cls) -> "EnsembleConfig":
        return cls(
            finbert_weight=_env_float("CENGINE_SENTIMENT_FINBERT_W", 0.60),
            roberta_weight=_env_float("CENGINE_SENTIMENT_ROBERTA_W", 0.25),
            finvader_weight=_env_float("CENGINE_SENTIMENT_FINVADER_W", 0.15),
            abstain_below=_env_float("CENGINE_SENTIMENT_ABSTAIN_BELOW", 0.15),
            disagreement_flag=_env_float("CENGINE_SENTIMENT_DISAGREE_FLAG", 0.45),
            enable_finbert=_env_bool("CENGINE_SENTIMENT_ENABLE_FINBERT", True),
            enable_roberta=_env_bool("CENGINE_SENTIMENT_ENABLE_ROBERTA", True),
        )


# ------------------------------------------------------- quant sentiment weights
# M9 §7. Independent quantitative sentiment dimensions. Missing data stays
# explicitly missing (never silently treated as neutral); weights are
# renormalised over the dimensions that actually have evidence.
DEFAULT_DIMENSION_WEIGHTS: dict[str, float] = {
    "technical": 0.25,
    "breadth": 0.15,
    "cross_asset": 0.15,
    "news": 0.15,
    "volatility": 0.10,
    "fixed_income": 0.10,
    "options": 0.05,
    "global_markets": 0.05,
}


@dataclass(frozen=True)
class CompositeConfig:
    dimension_weights: dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_DIMENSION_WEIGHTS)
    )
    # Minimum evidence coverage (sum of present weights) below which the composite
    # is flagged degraded-confidence.
    min_coverage: float = 0.40
    # Exponential time-decay half-life for news sentiment, in minutes.
    news_halflife_minutes: float = 90.0

    @classmethod
    def from_env(cls) -> "CompositeConfig":
        return cls(
            min_coverage=_env_float("CENGINE_SENTIMENT_MIN_COVERAGE", 0.40),
            news_halflife_minutes=_env_float(
                "CENGINE_SENTIMENT_NEWS_HALFLIFE_MIN", 90.0
            ),
        )


# ------------------------------------------------------------------- scheduler
# M9 §11. America/New_York assessment times (hour, minute, label).
INTELLIGENCE_SCHEDULE: tuple[tuple[int, int, str], ...] = (
    (4, 0, "overnight_international"),
    (8, 0, "premarket_macro"),
    (9, 15, "pre_open_regime"),
    (9, 30, "market_open"),
    (10, 30, "opening_trend_confirmation"),
    (12, 0, "midday"),
    (14, 0, "afternoon"),
    (15, 45, "closing_risk"),
    (16, 15, "post_market"),
    (20, 0, "daily_aggregation"),
)


# ---------------------------------------------------------------------- top-level
@dataclass(frozen=True)
class SentimentConfig:
    """Top-level subsystem configuration."""

    enabled: bool = True
    # Shadow mode: sentiment recommendations are evaluated and persisted but
    # never granted execution authority (M9 §12). This stays True until governed
    # validation promotes the subsystem.
    shadow_mode: bool = True
    # Quant sentiment refresh cadence (seconds) for the async loop.
    quant_refresh_seconds: float = 30.0
    # Lakehouse dataset root is reused from the existing lakehouse config.
    lakehouse_root: str = "data/lakehouse"

    feed: FeedPolicyConfig = field(default_factory=FeedPolicyConfig)
    ensemble: EnsembleConfig = field(default_factory=EnsembleConfig)
    composite: CompositeConfig = field(default_factory=CompositeConfig)

    @classmethod
    def from_env(cls) -> "SentimentConfig":
        return cls(
            enabled=_env_bool("CENGINE_SENTIMENT", True),
            shadow_mode=_env_bool("CENGINE_SENTIMENT_SHADOW", True),
            quant_refresh_seconds=_env_float("CENGINE_SENTIMENT_REFRESH_SECONDS", 30.0),
            lakehouse_root=_env_str("CENGINE_LAKEHOUSE_ROOT", "data/lakehouse"),
            feed=FeedPolicyConfig.from_env(),
            ensemble=EnsembleConfig.from_env(),
            composite=CompositeConfig.from_env(),
        )

    def sentiment_lakehouse_dir(self) -> Path:
        return Path(self.lakehouse_root)
