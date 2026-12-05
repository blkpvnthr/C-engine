"""CNN Fear & Greed index adapter (M9 §3).

Reads CNN's public Fear & Greed data endpoint and emits a single
:class:`RawDocument` whose ``extras`` carry the numeric index (0-100) and rating
label. This is a *quantitative* market-mood source that feeds the volatility /
fear dimension; it is clearly marked as such. If the endpoint is unavailable the
adapter reports unavailable honestly -- it never fabricates an index value.
"""

from __future__ import annotations

import logging

from .base import RawDocument, SourceAdapter

LOGGER = logging.getLogger(__name__)

# CNN's public Fear & Greed data endpoint (the same read-only JSON that powers
# CNN's own public markets page). No auth, no paywall, no anti-bot circumvention;
# the endpoint simply requires a browser-compatible User-Agent to serve JSON.
CNN_FEAR_GREED_DATA_URL = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
# Human-facing page the document links back to for provenance.
CNN_FEAR_GREED_URL = "https://www.cnn.com/markets/fear-and-greed"
# Browser-compatible UA required by CNN's data host to return JSON.
_CNN_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


class CnnFearGreedAdapter(SourceAdapter):
    """Fetches the CNN Fear & Greed index (0-100) from a public endpoint."""

    name = "cnn_fear_greed"

    def __init__(self, *, enabled: bool = True, ttl_seconds: float = 900.0,
                 timeout_s: float = 10.0) -> None:
        super().__init__(enabled=enabled, ttl_seconds=ttl_seconds)
        self.timeout_s = timeout_s

    def _get_json(self, url: str):
        import httpx

        resp = httpx.get(
            url,
            timeout=self.timeout_s,
            follow_redirects=True,
            headers={"User-Agent": _CNN_UA, "Accept": "application/json"},
        )
        if resp.status_code != 200:
            raise RuntimeError(f"CNN endpoint {url} returned {resp.status_code}")
        return resp.json()

    def fetch(self, now_ns: int) -> list[RawDocument]:
        try:
            import httpx  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"httpx unavailable: {exc}") from exc

        try:
            data = self._get_json(CNN_FEAR_GREED_DATA_URL)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"CNN fear&greed unavailable: {exc}") from exc

        fg = data.get("fear_and_greed") if isinstance(data, dict) else None
        if not isinstance(fg, dict) or "score" not in fg:
            raise RuntimeError("CNN fear&greed payload missing score")
        score = float(fg.get("score"))
        rating = str(fg.get("rating", "")).strip()
        text = (
            f"CNN Fear & Greed index is {score:.0f} ({rating}). "
            "Market-mood gauge of investor sentiment."
        )
        return [
            RawDocument(
                source=self.name,
                url=CNN_FEAR_GREED_URL,
                title="CNN Fear & Greed Index",
                text=text,
                published_at_ns=0,
                fetched_at_ns=now_ns,
                extras={"fear_greed": score, "rating": rating, "kind": "quantitative"},
            )
        ]
