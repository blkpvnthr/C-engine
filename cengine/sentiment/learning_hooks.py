"""Governed learning hooks for sentiment/regime parameters (M9 §13).

Defines bounded, versioned search spaces for the *only* sentiment parameters that
may be tuned -- NLP ensemble weights, quantitative-sentiment dimension weights,
and regime thresholds -- and registers them with the repository's existing
governed optimizer (``cengine.optimization``). No independent tuning platform is
created and no hard risk/exit parameter is ever placed in a search space.

Promotion remains gated by the existing machinery: the runner returns ``None``
(→ DEFERRED) until genuine, sufficient historical sentiment data exists; a
shadow-eligible candidate still has to pass the frozen economic gates and the
model-registry maturity ladder (certification) before it can influence anything.
Until then the experimental priors in :mod:`cengine.sentiment.config` stand.
"""

from __future__ import annotations

import logging

LOGGER = logging.getLogger(__name__)

# Space names (registered into the governed optimizer's registry).
NLP_ENSEMBLE_SPACE = "nlp_ensemble_weights"
QUANT_WEIGHTS_SPACE = "sentiment_quant_weights"
REGIME_THRESHOLDS_SPACE = "regime_thresholds"


def build_search_spaces() -> dict:
    """Return the sentiment search spaces keyed by name.

    All parameters are bounded ``FloatRange`` priors around the experimental
    defaults. Weights are normalised by the consumer; the optimizer only explores
    relative magnitudes within safe bounds.
    """
    from cengine.optimization.search import FloatRange, SearchSpace

    nlp = SearchSpace(
        name=NLP_ENSEMBLE_SPACE,
        params=(
            FloatRange("finbert_weight", 0.30, 0.80),
            FloatRange("roberta_weight", 0.10, 0.45),
            FloatRange("finvader_weight", 0.05, 0.35),
            FloatRange("abstain_below", 0.05, 0.35),
        ),
    )
    quant = SearchSpace(
        name=QUANT_WEIGHTS_SPACE,
        params=(
            FloatRange("technical", 0.10, 0.40),
            FloatRange("breadth", 0.05, 0.30),
            FloatRange("cross_asset", 0.05, 0.30),
            FloatRange("news", 0.05, 0.30),
            FloatRange("volatility", 0.02, 0.25),
            FloatRange("fixed_income", 0.02, 0.25),
            FloatRange("options", 0.0, 0.15),
            FloatRange("global_markets", 0.0, 0.15),
        ),
    )
    regime = SearchSpace(
        name=REGIME_THRESHOLDS_SPACE,
        params=(
            FloatRange("strong_threshold", 35.0, 70.0),
            FloatRange("weak_threshold", 8.0, 30.0),
            FloatRange("min_confidence", 0.15, 0.45),
            FloatRange("vol_shock_stress", 0.55, 0.85),
            FloatRange("temperature", 10.0, 40.0),
        ),
    )
    return {s.name: s for s in (nlp, quant, regime)}


def _deferred_runner(space, config: dict, now_ns: int):
    """A governed runner that declines until certified historical data exists.

    Returning ``None`` makes the optimizer record the hypothesis as DEFERRED
    (insufficient data) rather than fabricating an evaluation -- the honest
    behaviour until a historical sentiment dataset is collected and certified.
    """
    LOGGER.debug("sentiment runner for %s deferred (no certified historical data)", space)
    return None


def register_sentiment_search_spaces(optimizer, *, runner=None) -> list[str]:
    """Register the sentiment search spaces + runners with a ``MetaOptimizer``.

    Returns the list of registered space names. Safe to call once at startup; if
    the optimizer is unavailable the function degrades to a no-op and logs.
    """
    spaces = build_search_spaces()
    registered: list[str] = []
    run = runner or _deferred_runner
    for name in spaces:
        try:
            optimizer.register_runner(name, run)
            registered.append(name)
        except Exception as exc:  # noqa: BLE001 - governance layer optional at runtime
            LOGGER.warning("could not register sentiment space %s: %s", name, exc)
    if registered:
        LOGGER.info("registered sentiment search spaces: %s", registered)
    return registered
