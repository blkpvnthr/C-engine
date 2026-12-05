"""Lawful article text extraction (M9 §3).

Enriches RSS entries (which often carry only a summary) with the main article
text using ``httpx`` to fetch and ``trafilatura`` to extract. Only public,
non-paywalled pages are processed: if the fetch is blocked, requires auth, or
trafilatura extracts nothing, the extractor returns ``None`` rather than
attempting any circumvention. Degrades cleanly when the optional dependencies
are missing.
"""

from __future__ import annotations

import logging

from .base import USER_AGENT

LOGGER = logging.getLogger(__name__)


class ArticleExtractor:
    """Fetch + extract main text from a public article URL."""

    def __init__(self, *, timeout_s: float = 10.0, max_bytes: int = 2_000_000) -> None:
        self.timeout_s = timeout_s
        self.max_bytes = max_bytes
        self._httpx = None
        self._trafilatura = None
        try:
            import httpx

            self._httpx = httpx
        except Exception:  # noqa: BLE001 - optional
            self._httpx = None
        try:
            import trafilatura

            self._trafilatura = trafilatura
        except Exception:  # noqa: BLE001 - optional
            self._trafilatura = None

    @property
    def available(self) -> bool:
        return self._httpx is not None and self._trafilatura is not None

    def extract(self, url: str) -> str | None:
        """Return extracted main text, or None if unavailable/blocked/empty."""
        if not self.available or not url:
            return None
        try:
            resp = self._httpx.get(
                url,
                timeout=self.timeout_s,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
            )
        except Exception as exc:  # noqa: BLE001 - network robustness
            LOGGER.debug("article fetch failed %s: %s", url, exc)
            return None
        # Respect access controls: do not treat auth/paywall/blocked as success.
        if resp.status_code in (401, 402, 403, 451) or resp.status_code >= 500:
            LOGGER.debug("article %s not publicly accessible (%s)", url, resp.status_code)
            return None
        if resp.status_code != 200:
            return None
        html = resp.text[: self.max_bytes]
        try:
            text = self._trafilatura.extract(html, include_comments=False, favor_recall=False)
        except Exception as exc:  # noqa: BLE001
            LOGGER.debug("article extract failed %s: %s", url, exc)
            return None
        if not text or not text.strip():
            return None
        return text.strip()

    async def extract_async(self, url: str) -> str | None:
        """Async variant for use inside the ingestion loop."""
        if not self.available or not url:
            return None
        try:
            async with self._httpx.AsyncClient(
                timeout=self.timeout_s, follow_redirects=True
            ) as client:
                resp = await client.get(url, headers={"User-Agent": USER_AGENT})
        except Exception as exc:  # noqa: BLE001
            LOGGER.debug("async article fetch failed %s: %s", url, exc)
            return None
        if resp.status_code != 200:
            return None
        try:
            text = self._trafilatura.extract(resp.text[: self.max_bytes], include_comments=False)
        except Exception:  # noqa: BLE001
            return None
        return text.strip() if text and text.strip() else None
