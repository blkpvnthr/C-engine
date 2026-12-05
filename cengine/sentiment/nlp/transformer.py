"""Transformer financial-sentiment models: FinBERT and Financial RoBERTa (M9 §2).

These wrap Hugging Face Transformers + PyTorch. They are *optional*: if torch or
transformers are not installed, or model weights cannot be fetched/loaded, the
model reports ``available=False`` and the ensemble degrades to the lexicon tier.

Device selection follows M9's "benchmark, don't assume" rule: we prefer Apple
MPS when torch reports it built and available, else CPU. No CUDA assumptions.
Inference is batched and the pipeline is cached per process.
"""

from __future__ import annotations

import logging
import os

from .base import SentimentModel, SentimentScore

LOGGER = logging.getLogger(__name__)

# Standard 3-class financial label vocabularies vary by checkpoint; we normalise
# any label text to one of positive/negative/neutral.
_LABEL_ALIASES = {
    "positive": "positive",
    "pos": "positive",
    "bullish": "positive",
    "negative": "negative",
    "neg": "negative",
    "bearish": "negative",
    "neutral": "neutral",
    "neu": "neutral",
    "none": "neutral",
}


def _select_device() -> str:
    """Return 'mps' if available (Apple Silicon), else 'cpu'. Never assumes CUDA."""
    try:
        import torch

        if getattr(torch.backends, "mps", None) is not None and torch.backends.mps.is_available():
            return "mps"
        if torch.cuda.is_available():  # pragma: no cover - no CUDA on target HW
            return "cuda"
    except Exception:  # noqa: BLE001
        pass
    return "cpu"


class _HFSequenceModel(SentimentModel):
    """Shared implementation for HF sequence-classification sentiment models."""

    name = "hf"
    default_model_id = ""

    def __init__(self, *, model_id: str | None = None, max_length: int = 256) -> None:
        self._model_id = model_id or self.default_model_id
        self._max_length = max_length
        self._pipeline = None
        self._device = "cpu"
        self._load_error: str | None = None

    # Loading is lazy so construction never blocks startup or forces a download.
    def _ensure_loaded(self) -> bool:
        if self._pipeline is not None:
            return True
        if self._load_error is not None:
            return False
        try:
            import torch  # noqa: F401
            from transformers import (
                AutoModelForSequenceClassification,
                AutoTokenizer,
                TextClassificationPipeline,
            )
        except Exception as exc:  # noqa: BLE001
            self._load_error = f"transformers/torch unavailable: {exc}"
            return False
        try:
            self._device = _select_device()
            local_only = os.environ.get("CENGINE_SENTIMENT_OFFLINE", "0") == "1"
            tok = AutoTokenizer.from_pretrained(self._model_id, local_files_only=local_only)
            mdl = AutoModelForSequenceClassification.from_pretrained(
                self._model_id, local_files_only=local_only
            )
            device_index = 0 if self._device in {"mps", "cuda"} else -1
            self._pipeline = TextClassificationPipeline(
                model=mdl,
                tokenizer=tok,
                top_k=None,  # return all class scores
                device=device_index,
                truncation=True,
                max_length=self._max_length,
            )
            LOGGER.info("loaded %s on device=%s", self._model_id, self._device)
            return True
        except Exception as exc:  # noqa: BLE001 - weights missing / offline
            self._load_error = f"load failed ({self._model_id}): {exc}"
            LOGGER.warning("%s", self._load_error)
            return False

    @property
    def available(self) -> bool:
        return self._ensure_loaded()

    @property
    def device(self) -> str:
        return self._device

    @property
    def load_error(self) -> str | None:
        return self._load_error

    def _to_score(self, raw: list[dict]) -> SentimentScore:
        probs = {"positive": 0.0, "negative": 0.0, "neutral": 0.0}
        for entry in raw:
            cls = _LABEL_ALIASES.get(str(entry.get("label", "")).strip().lower())
            if cls is not None:
                probs[cls] += float(entry.get("score", 0.0))
        return SentimentScore.from_probabilities(
            probs["positive"], probs["negative"], probs["neutral"], model=self.name
        )

    def score_text(self, text: str) -> SentimentScore:
        if not text or not text.strip() or not self._ensure_loaded():
            return SentimentScore.unavailable(self.name)
        try:
            out = self._pipeline(text, truncation=True, max_length=self._max_length)
            raw = out[0] if out and isinstance(out[0], list) else out
            return self._to_score(raw)
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("%s inference failed: %s", self.name, exc)
            return SentimentScore.unavailable(self.name)

    def score_batch(self, texts: list[str]) -> list[SentimentScore]:
        clean = [t for t in texts]
        if not self._ensure_loaded():
            return [SentimentScore.unavailable(self.name) for _ in clean]
        try:
            outs = self._pipeline(
                clean, truncation=True, max_length=self._max_length, batch_size=16
            )
            results: list[SentimentScore] = []
            for text, out in zip(clean, outs, strict=True):
                if not text or not text.strip():
                    results.append(SentimentScore.unavailable(self.name))
                    continue
                raw = out if isinstance(out, list) else [out]
                results.append(self._to_score(raw))
            return results
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("%s batch inference failed: %s", self.name, exc)
            return [SentimentScore.unavailable(self.name) for _ in clean]


class FinBertModel(_HFSequenceModel):
    """Primary financial sentiment classifier (ProsusAI/finbert)."""

    name = "finbert"
    default_model_id = "ProsusAI/finbert"


class FinancialRobertaModel(_HFSequenceModel):
    """Secondary financial sentiment classifier (RoBERTa-based)."""

    name = "roberta"
    # A widely-used finance-tuned RoBERTa checkpoint; override via env/config.
    default_model_id = "mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis"
