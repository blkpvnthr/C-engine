"""Tests for the governed learning hooks (M9 §13).

The sentiment parameters are tunable only through bounded, versioned search
spaces registered with the existing governed optimizer; no independent tuning
platform is created and the runner declines (DEFERRED) until certified historical
data exists.
"""

from __future__ import annotations

from cengine.sentiment.learning_hooks import (
    NLP_ENSEMBLE_SPACE,
    QUANT_WEIGHTS_SPACE,
    REGIME_THRESHOLDS_SPACE,
    build_search_spaces,
    register_sentiment_search_spaces,
)


class _FakeOptimizer:
    def __init__(self):
        self.registered = {}

    def register_runner(self, space, runner):
        self.registered[space] = runner


def test_build_search_spaces_returns_three():
    spaces = build_search_spaces()
    assert set(spaces) == {NLP_ENSEMBLE_SPACE, QUANT_WEIGHTS_SPACE, REGIME_THRESHOLDS_SPACE}


def test_search_space_params_bounded():
    spaces = build_search_spaces()
    for space in spaces.values():
        assert space.params
        for p in space.params:
            # FloatRange primitives expose lo/hi bounds.
            assert hasattr(p, "lo") and hasattr(p, "hi")
            assert p.lo <= p.hi


def test_spaces_validate_and_sample():
    import random

    spaces = build_search_spaces()
    rng = random.Random(7)
    for space in spaces.values():
        cfg = space.sample(rng)
        ok, reasons = space.validate(cfg)
        assert ok, reasons


def test_register_with_optimizer():
    opt = _FakeOptimizer()
    registered = register_sentiment_search_spaces(opt)
    assert set(registered) == {NLP_ENSEMBLE_SPACE, QUANT_WEIGHTS_SPACE, REGIME_THRESHOLDS_SPACE}
    assert set(opt.registered) == set(registered)


def test_default_runner_defers():
    opt = _FakeOptimizer()
    register_sentiment_search_spaces(opt)
    runner = opt.registered[NLP_ENSEMBLE_SPACE]
    # No certified historical data -> runner declines (returns None => DEFERRED).
    assert runner(NLP_ENSEMBLE_SPACE, {"finbert_weight": 0.6}, 0) is None


def test_register_degrades_without_optimizer():
    class _Broken:
        def register_runner(self, space, runner):
            raise RuntimeError("unavailable")

    # Must not raise; returns an empty registration list.
    assert register_sentiment_search_spaces(_Broken()) == []
