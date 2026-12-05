"""Tests for the financial NLP layer (M9 §5-§6): lexicon models, ensemble
degraded-mode behaviour, entity extraction and semantic deduplication.

All offline/deterministic: the transformer tier (FinBERT/RoBERTa) is unavailable
in CI, so the ensemble runs on the always-available lexicon fallback. Dedup uses
the jaccard fallback (``use_embeddings=False``) to avoid model downloads.
"""

from __future__ import annotations

from cengine.sentiment.config import EnsembleConfig
from cengine.sentiment.nlp.dedup import EventDeduplicator
from cengine.sentiment.nlp.ensemble import FinancialSentimentEnsemble
from cengine.sentiment.nlp.entities import EntityExtractor
from cengine.sentiment.nlp.lexicon import FinVaderModel, VaderModel

BULLISH = "Stocks surged to record highs as earnings beat and guidance was raised sharply"
BEARISH = "The company posted a surprise loss and slashed its full-year outlook amid weak demand"
NEUTRAL = "Markets were little changed in quiet holiday trading"


def test_lexicon_models_available_and_bounded():
    for model in (VaderModel(), FinVaderModel()):
        assert model.available is True
        s = model.score_text(BULLISH)
        assert -100.0 <= s.score <= 100.0
        assert 0.0 <= s.confidence <= 1.0
        assert s.available is True


def test_lexicon_empty_text_unavailable():
    v = VaderModel()
    s = v.score_text("")
    assert s.available is False


def test_ensemble_degraded_mode_without_transformers():
    from cengine.sentiment.config import EnsembleConfig

    # Deterministically disable the transformer tier so this exercises the
    # lexicon-only degraded path regardless of whether torch/transformers and
    # FinBERT weights happen to be installed in the environment.
    ens = FinancialSentimentEnsemble(EnsembleConfig(enable_finbert=False, enable_roberta=False))
    avail = ens.available_models()
    assert "finvader" in avail
    assert "finbert" not in avail and "roberta" not in avail
    r = ens.score_text(BULLISH)
    assert r.degraded is True  # transformer tier missing
    assert r.coverage < 0.6  # only the lexicon prior share is present
    # A strongly-worded headline should still produce a (degraded) score, not a
    # blanket abstention.
    assert r.abstained is False
    assert -100.0 <= r.score <= 100.0


def test_ensemble_abstains_on_empty_text():
    ens = FinancialSentimentEnsemble()
    r = ens.score_text("")
    assert r.abstained is True
    assert r.score == 0.0
    assert r.coverage == 0.0


def test_ensemble_batch_matches_length():
    ens = FinancialSentimentEnsemble()
    out = ens.score_batch([BULLISH, BEARISH, NEUTRAL])
    assert len(out) == 3
    for r in out:
        assert -100.0 <= r.score <= 100.0
        assert 0.0 <= r.disagreement <= 1.0


def test_ensemble_disagreement_is_bounded():
    ens = FinancialSentimentEnsemble()
    r = ens.score_text(BEARISH)
    assert 0.0 <= r.disagreement <= 1.0


def test_ensemble_respects_abstain_threshold_config():
    # A very high abstain floor forces abstention even on strong text.
    ens = FinancialSentimentEnsemble(EnsembleConfig(abstain_below=0.99))
    r = ens.score_text(BULLISH)
    assert r.abstained is True


def test_entity_extraction_cashtags_and_names():
    ex = EntityExtractor(known_symbols={"AAPL", "NVDA", "TSLA"}, use_spacy=False)
    out = ex.extract("Apple rallied while $NVDA jumped and TSLA fell on guidance")
    assert "AAPL" in out.tickers  # company name -> ticker
    assert "NVDA" in out.tickers  # cashtag
    assert "TSLA" in out.tickers  # bare uppercase validated against known set
    assert "NVDA" in out.cashtags


def test_entity_extraction_rejects_stopwords():
    ex = EntityExtractor(known_symbols={"AAPL"}, use_spacy=False)
    out = ex.extract("The CEO said GDP and CPI data beat estimates")
    assert "CEO" not in out.tickers
    assert "GDP" not in out.tickers
    assert "CPI" not in out.tickers


def test_entity_extraction_market_wide_no_tickers():
    ex = EntityExtractor(known_symbols={"AAPL"}, use_spacy=False)
    out = ex.extract("Broad market sentiment improved on rate-cut hopes")
    assert out.tickers == ()


def test_dedup_near_duplicates_share_cluster():
    d = EventDeduplicator(use_embeddings=False, threshold=0.5)
    a1 = d.assign("Fed holds interest rates steady amid inflation concerns")
    a2 = d.assign("Fed holds interest rates steady amid inflation concerns today")
    assert a1.is_duplicate is False
    assert a2.is_duplicate is True
    assert a1.cluster_id == a2.cluster_id


def test_dedup_novel_text_new_cluster():
    d = EventDeduplicator(use_embeddings=False, threshold=0.5)
    d.assign("Fed holds interest rates steady amid inflation concerns")
    a3 = d.assign("Oil prices spike on an unexpected supply disruption in the Gulf")
    assert a3.is_duplicate is False
    assert 0.0 <= a3.novelty <= 1.0


def test_dedup_reset_clears_state():
    d = EventDeduplicator(use_embeddings=False, threshold=0.5)
    d.assign("Some financial headline about earnings")
    d.reset()
    a = d.assign("Some financial headline about earnings")
    assert a.is_duplicate is False
