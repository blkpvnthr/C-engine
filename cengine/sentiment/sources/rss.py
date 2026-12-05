"""RSS financial-intelligence adapters (M9 §3).

Uses the ``feedparser`` library over PUBLIC RSS endpoints only. Each feed entry
becomes a :class:`RawDocument` (title + summary as text, publish time parsed to
nanoseconds). Degrades to an empty result if feedparser is missing or a feed is
unreachable -- never raises, never fabricates entries.
"""

from __future__ import annotations

import calendar
import logging
import os

from .base import NS_PER_S, USER_AGENT, RawDocument, SourceAdapter

LOGGER = logging.getLogger(__name__)

# Reputable financial PUBLIC RSS endpoints. These are the publishers' own
# syndication feeds (free, intended for aggregation); no paywalled content is
# accessed and no anti-bot protection is circumvented.
DEFAULT_FEEDS: dict[str, list[str]] = {
    "cnbc": [
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258",
    ],
    "marketwatch": [
        "https://feeds.content.dowjones.io/public/rss/mw_topstories",
        "https://feeds.content.dowjones.io/public/rss/mw_marketpulse",
    ],
    "yahoo_finance": [
        "https://feeds.finance.yahoo.com/rss/2.0/headline?s=^GSPC&region=US&lang=en-US",
        "https://feeds.finance.yahoo.com/rss/2.0/headline?s=^IXIC&region=US&lang=en-US",
    ],
    "nyt_markets": [
        "https://rss.nytimes.com/services/xml/rss/nyt/Economy.xml",
    ],
    "business_insider": [
        "https://markets.businessinsider.com/rss/news",
    ],
}


def _published_ns(entry) -> int:
    """Parse a feedparser entry's published/updated time to epoch nanoseconds."""
    for key in ("published_parsed", "updated_parsed"):
        tm = getattr(entry, key, None) or (entry.get(key) if hasattr(entry, "get") else None)
        if tm is not None:
            try:
                return int(calendar.timegm(tm)) * NS_PER_S
            except (TypeError, ValueError, OverflowError):
                continue
    return 0


class RssAdapter(SourceAdapter):
    """Generic RSS adapter over one or more public feed URLs."""

    def __init__(
        self,
        name: str,
        feed_urls: list[str],
        *,
        enabled: bool = True,
        ttl_seconds: float = 300.0,
        max_entries_per_feed: int = 50,
    ) -> None:
        self.name = name
        super().__init__(enabled=enabled, ttl_seconds=ttl_seconds)
        self.feed_urls = list(feed_urls)
        self.max_entries_per_feed = max_entries_per_feed

    def fetch(self, now_ns: int) -> list[RawDocument]:
        try:
            import feedparser
        except Exception as exc:  # noqa: BLE001 - optional dependency
            raise RuntimeError(f"feedparser unavailable: {exc}") from exc

        docs: list[RawDocument] = []
        reachable = False
        for url in self.feed_urls:
            parsed = feedparser.parse(url, request_headers={"User-Agent": USER_AGENT})
            # feedparser sets .bozo on malformed feeds but may still yield entries.
            entries = getattr(parsed, "entries", []) or []
            if entries:
                reachable = True
            for entry in entries[: self.max_entries_per_feed]:
                title = (entry.get("title") or "").strip()
                summary = (entry.get("summary") or entry.get("description") or "").strip()
                link = (entry.get("link") or url).strip()
                text = f"{title}. {summary}".strip(". ").strip()
                if not text:
                    continue
                docs.append(
                    RawDocument(
                        source=self.name,
                        url=link,
                        title=title,
                        text=text,
                        published_at_ns=_published_ns(entry),
                        fetched_at_ns=now_ns,
                        extras={"feed_url": url},
                    )
                )
        if not reachable and not docs:
            raise RuntimeError(f"no RSS feeds reachable for {self.name}")
        return docs


def default_rss_adapters() -> list[RssAdapter]:
    """Build the default set of financial RSS adapters (env-toggleable)."""
    adapters: list[RssAdapter] = []
    for name, urls in DEFAULT_FEEDS.items():
        env_key = f"CENGINE_SENTIMENT_SOURCE_{name.upper()}"
        enabled = os.environ.get(env_key, "1").strip().lower() not in {"0", "false", "no", "off"}
        adapters.append(RssAdapter(name, urls, enabled=enabled))
    return adapters
