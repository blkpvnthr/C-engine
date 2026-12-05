"""Financial-intelligence source adapters: base contracts (M9 §3).

All adapters access only lawful, public endpoints -- public RSS feeds and
documented public JSON/data endpoints. They never bypass paywalls, never defeat
anti-bot protections, and always identify themselves with a descriptive
User-Agent. When a provider is unavailable the adapter reports it honestly
(``available=False``) rather than fabricating a healthy state or synthetic data.

The layer is resilient by construction: each adapter is wrapped by a
:class:`CircuitBreaker`, a TTL cache (to respect provider rate limits), and a
``safe_fetch`` shell that converts any failure into an empty result + a health
update, so a single bad source can never take down ingestion.
"""

from __future__ import annotations

import abc
import hashlib
import logging
from dataclasses import dataclass, field

LOGGER = logging.getLogger(__name__)

NS_PER_S = 1_000_000_000

# A descriptive, honest User-Agent. Adapters identify the engine and purpose.
USER_AGENT = "C-Engine-Sentiment/1.0 (+research; contact via repository)"


def content_hash(text: str) -> str:
    """Stable SHA-1 content hash used for idempotent ingestion + dedup."""
    return hashlib.sha1((text or "").encode("utf-8", "ignore")).hexdigest()


@dataclass(frozen=True)
class RawDocument:
    """A single raw observation from a financial-intelligence source (M9 §5).

    Carries the independent timestamps the lakehouse needs for point-in-time
    reconstruction: ``published_at_ns`` (when the source published it, 0 if
    unknown) and ``fetched_at_ns`` (when C-Engine ingested it). The lakehouse
    maps publish -> ``event_timestamp_ns`` and ingest -> ``available_at_ns``.
    """

    source: str
    url: str
    title: str
    text: str
    published_at_ns: int = 0
    fetched_at_ns: int = 0
    content_hash: str = ""
    extras: dict = field(default_factory=dict)

    def __post_init__(self) -> None:  # fill the hash if not provided
        if not self.content_hash:
            object.__setattr__(
                self, "content_hash", content_hash(f"{self.title}\n{self.text}")
            )

    @property
    def event_timestamp_ns(self) -> int:
        """Market-event time: publish time when known, else fetch time."""
        return self.published_at_ns or self.fetched_at_ns

    @property
    def available_at_ns(self) -> int:
        """When the document became usable for a decision (ingest time)."""
        return self.fetched_at_ns


@dataclass
class SourceHealth:
    """Observable health of one source adapter (never fabricated)."""

    name: str
    available: bool = True
    last_success_ns: int = 0
    last_error: str = ""
    consecutive_failures: int = 0
    total_fetched: int = 0
    circuit_open: bool = False

    def as_row(self) -> dict:
        return {
            "source": self.name,
            "available": self.available,
            "last_success_ns": self.last_success_ns,
            "last_error": self.last_error,
            "consecutive_failures": self.consecutive_failures,
            "total_fetched": self.total_fetched,
            "circuit_open": self.circuit_open,
        }


class CircuitBreaker:
    """Opens after ``threshold`` consecutive failures; half-opens after cooldown.

    Time is injected via ``now_ns`` so the breaker is deterministic and testable
    offline. States: closed (allow), open (deny until cooldown elapses), then a
    single half-open trial is allowed; a success closes it, a failure re-opens it.
    """

    def __init__(self, *, threshold: int = 3, cooldown_s: float = 60.0) -> None:
        self.threshold = threshold
        self.cooldown_s = cooldown_s
        self._failures = 0
        self._opened_ns = 0
        self._open = False

    @property
    def is_open(self) -> bool:
        return self._open

    def allow(self, now_ns: int) -> bool:
        if not self._open:
            return True
        # Allow a single half-open trial once the cooldown has elapsed.
        if (now_ns - self._opened_ns) >= self.cooldown_s * NS_PER_S:
            return True
        return False

    def record_success(self, now_ns: int) -> None:
        self._failures = 0
        self._open = False
        self._opened_ns = 0

    def record_failure(self, now_ns: int) -> None:
        self._failures += 1
        if self._failures >= self.threshold:
            self._open = True
            self._opened_ns = now_ns


class _TTLCache:
    """Minimal in-memory TTL cache keyed by url; time injected via now_ns."""

    def __init__(self, ttl_s: float) -> None:
        self.ttl_s = ttl_s
        self._store: dict[str, tuple[int, list[RawDocument]]] = {}

    def get(self, key: str, now_ns: int) -> list[RawDocument] | None:
        entry = self._store.get(key)
        if entry is None:
            return None
        stamp, docs = entry
        if (now_ns - stamp) <= self.ttl_s * NS_PER_S:
            return docs
        return None

    def put(self, key: str, now_ns: int, docs: list[RawDocument]) -> None:
        self._store[key] = (now_ns, docs)


class SourceAdapter(abc.ABC):
    """Abstract financial-intelligence source adapter."""

    name: str = "base"

    def __init__(
        self,
        *,
        enabled: bool = True,
        ttl_seconds: float = 300.0,
        failure_threshold: int = 3,
        cooldown_s: float = 60.0,
    ) -> None:
        self.enabled = enabled
        self._cache = _TTLCache(ttl_seconds)
        self._breaker = CircuitBreaker(threshold=failure_threshold, cooldown_s=cooldown_s)
        self._health = SourceHealth(name=self.name)

    @abc.abstractmethod
    def fetch(self, now_ns: int) -> list[RawDocument]:
        """Fetch raw documents from the source. May raise; callers use safe_fetch."""

    def safe_fetch(self, now_ns: int) -> list[RawDocument]:
        """Fetch with circuit-breaker + cache + health update. Never raises."""
        if not self.enabled:
            self._health.available = False
            return []
        cached = self._cache.get(self.name, now_ns)
        if cached is not None:
            return cached
        if not self._breaker.allow(now_ns):
            self._health.circuit_open = True
            self._health.available = False
            return []
        try:
            docs = self.fetch(now_ns)
        except Exception as exc:  # noqa: BLE001 - one bad source must not break ingestion
            self._breaker.record_failure(now_ns)
            self._health.consecutive_failures += 1
            self._health.last_error = f"{type(exc).__name__}: {exc}"[:300]
            self._health.available = False
            self._health.circuit_open = self._breaker.is_open
            LOGGER.warning("source %s fetch failed: %s", self.name, self._health.last_error)
            return []
        self._breaker.record_success(now_ns)
        self._cache.put(self.name, now_ns, docs)
        self._health.available = True
        self._health.circuit_open = False
        self._health.consecutive_failures = 0
        self._health.last_error = ""
        self._health.last_success_ns = now_ns
        self._health.total_fetched += len(docs)
        return docs

    def health(self) -> SourceHealth:
        self._health.circuit_open = self._breaker.is_open
        return self._health
