"""Financial entity recognition and ticker mapping (M9 §5).

Primary path is a deterministic, always-available matcher: an explicit
company->ticker table plus a cashtag/uppercase-token scanner validated against a
known-symbol set. spaCy NER is an *optional* enrichment that adds ORG entities
when installed; it never gates the deterministic result.

Returning no tickers is a valid, honest outcome (market-wide news). We never
force-map ambiguous text to a ticker.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Minimal, extensible company-name -> ticker map for common large caps and the
# instruments in the monitoring universe. This is intentionally conservative;
# the scanner's canonical universe is the authority for tradable symbols.
_NAME_TO_TICKER: dict[str, str] = {
    "apple": "AAPL",
    "microsoft": "MSFT",
    "nvidia": "NVDA",
    "amazon": "AMZN",
    "alphabet": "GOOGL",
    "google": "GOOGL",
    "meta": "META",
    "facebook": "META",
    "tesla": "TSLA",
    "netflix": "NFLX",
    "broadcom": "AVGO",
    "jpmorgan": "JPM",
    "jp morgan": "JPM",
    "goldman sachs": "GS",
    "exxon": "XOM",
    "chevron": "CVX",
    "pfizer": "PFE",
    "boeing": "BA",
    "intel": "INTC",
    "amd": "AMD",
    "advanced micro devices": "AMD",
    "berkshire": "BRK.B",
    "walmart": "WMT",
    "bitcoin": "BTC/USD",
    "ethereum": "ETH/USD",
}

_CASHTAG_RE = re.compile(r"\$([A-Z]{1,5})(?:\.[A-Z])?\b")
_UPPER_TOKEN_RE = re.compile(r"\b([A-Z]{2,5})\b")

# Common all-caps words that are not tickers, to reduce false positives.
_STOPWORDS = {
    "CEO", "CFO", "USA", "GDP", "CPI", "PCE", "FED", "FOMC", "ETF", "IPO",
    "AI", "EPS", "USD", "EUR", "SEC", "ESG", "AND", "THE", "FOR", "NEW",
    "Q1", "Q2", "Q3", "Q4", "YOY", "EV",
}


@dataclass(frozen=True)
class EntityExtraction:
    tickers: tuple[str, ...] = ()
    organizations: tuple[str, ...] = ()
    cashtags: tuple[str, ...] = ()
    method: str = "deterministic"
    extras: dict = field(default_factory=dict)


class EntityExtractor:
    """Deterministic ticker/entity extraction with optional spaCy enrichment."""

    def __init__(self, *, known_symbols: set[str] | None = None, use_spacy: bool = True) -> None:
        self._known = {s.upper() for s in (known_symbols or set())}
        self._nlp = None
        if use_spacy:
            self._try_load_spacy()

    def _try_load_spacy(self) -> None:
        try:
            import spacy

            try:
                self._nlp = spacy.load("en_core_web_sm")
            except Exception:  # noqa: BLE001 - model not downloaded
                self._nlp = None
        except Exception:  # noqa: BLE001 - spacy not installed
            self._nlp = None

    @property
    def spacy_available(self) -> bool:
        return self._nlp is not None

    def _valid_ticker(self, token: str) -> bool:
        if token in _STOPWORDS:
            return False
        if self._known:
            return token in self._known
        # Without a known-symbol set, accept cashtags only (handled separately);
        # bare uppercase tokens are too noisy to accept blindly.
        return False

    def extract(self, text: str) -> EntityExtraction:
        if not text:
            return EntityExtraction()
        lowered = text.lower()
        tickers: set[str] = set()
        orgs: set[str] = set()

        # 1) Company-name table.
        for name, tick in _NAME_TO_TICKER.items():
            if name in lowered:
                tickers.add(tick)

        # 2) Cashtags ($AAPL).
        cashtags = tuple(sorted({m.group(1) for m in _CASHTAG_RE.finditer(text)}))
        for tag in cashtags:
            if not self._known or tag in self._known:
                tickers.add(tag)

        # 3) Bare uppercase tokens validated against known symbols.
        for m in _UPPER_TOKEN_RE.finditer(text):
            tok = m.group(1)
            if self._valid_ticker(tok):
                tickers.add(tok)

        method = "deterministic"
        # 4) Optional spaCy ORG enrichment.
        if self._nlp is not None:
            try:
                doc = self._nlp(text[:5000])
                for ent in doc.ents:
                    if ent.label_ == "ORG":
                        orgs.add(ent.text)
                        mapped = _NAME_TO_TICKER.get(ent.text.lower())
                        if mapped:
                            tickers.add(mapped)
                method = "spacy+deterministic"
            except Exception:  # noqa: BLE001
                pass

        return EntityExtraction(
            tickers=tuple(sorted(tickers)),
            organizations=tuple(sorted(orgs)),
            cashtags=cashtags,
            method=method,
        )
