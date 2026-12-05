"""Tests for the sentiment-intelligence service orchestrator (M9 §5).

Uses an injected fake source registry (no network). Verifies dedup + time-decay,
market-wide vs ticker sentiment separation, fear&greed extraction, the full
quant+news->composite->regime assessment with lakehouse persistence, and that
dashboard_stats never raises.
"""

from __future__ import annotations

import tempfile

from cengine.sentiment.config import SentimentConfig
from cengine.sentiment.lakehouse import SentimentLakehouse
from cengine.sentiment.service import SentimentIntelligenceService

NS_PER_MIN = 60 * 1_000_000_000


class _FakeDoc:
    def __init__(self, source, title, text, published_at_ns, extras=None):
        self.source = source
        self.url = f"http://example/{title}"
        self.title = title
        self.text = text
        self.published_at_ns = published_at_ns
        self.fetched_at_ns = published_at_ns
        self.event_timestamp_ns = published_at_ns
        self.content_hash = str(hash((title, text)))
        self.extras = extras or {}


class _FakeRegistry:
    def __init__(self, docs):
        self._docs = docs

    def fetch_all(self, now_ns):
        return list(self._docs)

    def health(self):
        return []


def _snapshot():
    snap = {
        s: {"price": 100, "sma20": 98, "sma50": 96, "sma200": 90, "ret_5d": 0.01}
        for s in ("SPY", "QQQ", "DIA", "IWM", "RSP", "QQQE")
    }
    snap.update({"VIX": {"price": 14}, "VIX3M": {"price": 16}, "HYG": {"ret_5d": 0.003},
                 "LQD": {"ret_5d": 0.001}, "TLT": {"ret_5d": -0.004}})
    return snap


def _service(docs):
    reg = _FakeRegistry(docs)
    lake = SentimentLakehouse(root=tempfile.mkdtemp())
    return SentimentIntelligenceService(
        SentimentConfig(), lakehouse=lake, source_registry=reg,
        known_symbols={"AAPL", "NVDA", "TSLA"},
    )


def test_ingest_dedups_clusters():
    now = 1_764_000_000_000_000_000
    fed_text = "The Federal Reserve kept rates steady"
    docs = [
        _FakeDoc("cnbc", "Fed holds rates steady on inflation", fed_text, now),
        _FakeDoc("marketwatch", "Fed holds rates steady on inflation", fed_text + " today", now),
        _FakeDoc("nyt_markets", "Oil spikes on supply shock",
                 "Crude oil jumped sharply on a supply disruption", now),
    ]
    svc = _service(docs)
    agg = svc.ingest_and_score(now)
    assert agg.n_documents == 3
    # Two near-identical Fed stories collapse to one cluster.
    assert agg.n_clusters <= 2


def test_market_vs_ticker_sentiment_distinct():
    now = 1_764_000_000_000_000_000
    docs = [
        _FakeDoc("cnbc", "AAPL soars on blowout earnings",
                 "Apple shares surged after a record quarter and raised guidance", now),
        _FakeDoc("nyt_markets", "Broad market mixed",
                 "Stocks were mixed in cautious trading", now),
    ]
    svc = _service(docs)
    agg = svc.ingest_and_score(now)
    # Ticker-level attribution is captured distinctly from the market-wide score.
    assert isinstance(agg.ticker_sentiment, dict)
    assert "AAPL" in agg.ticker_sentiment


def test_time_decay_weights_recent_more():
    now = 1_764_000_000_000_000_000
    old = now - 600 * NS_PER_MIN  # 10 hours old
    svc = _service([
        _FakeDoc("cnbc", "Stocks rally hard on strong jobs",
                 "Equities surged broadly after a strong jobs report", now),
        _FakeDoc("cnbc", "Stocks slump on recession fears old",
                 "Equities fell sharply on recession fears", old),
    ])
    agg = svc.ingest_and_score(now)
    # The recent bullish story should dominate the stale bearish one.
    assert agg.score > 0


def test_fear_greed_extracted():
    now = 1_764_000_000_000_000_000
    docs = [_FakeDoc("cnn_fear_greed", "Fear and Greed", "Index at 12", now,
                     extras={"fear_greed": 12.0})]
    svc = _service(docs)
    agg = svc.ingest_and_score(now)
    assert agg.fear_greed == 12.0


def test_assess_runs_and_persists():
    now = 1_764_000_000_000_000_000
    svc = _service([_FakeDoc("cnbc", "Markets rise", "Stocks advanced on optimism", now)])
    svc.ingest_and_score(now)
    res = svc.assess(_snapshot(), label="test", now_ns=now, active_feed="sip")
    assert res.composite is not None
    assert res.regime is not None
    # Gold datasets were written.
    assert svc.lakehouse.count("gold", "composite_sentiment") >= 1
    assert svc.lakehouse.count("gold", "decision_attribution") >= 1


def test_dashboard_stats_before_assessment_never_raises():
    svc = _service([])
    stats = svc.dashboard_stats()
    assert isinstance(stats, dict)
    assert "feed" in stats
    assert "models" in stats


def test_dashboard_stats_after_assessment_has_panels():
    now = 1_764_000_000_000_000_000
    svc = _service([_FakeDoc("cnbc", "Markets rise", "Stocks advanced", now)])
    svc.ingest_and_score(now)
    svc.assess(_snapshot(), now_ns=now, active_feed="sip")
    stats = svc.dashboard_stats()
    assert "sentiment" in stats
    assert "regime" in stats


def test_shadow_mode_in_attribution():
    now = 1_764_000_000_000_000_000
    svc = _service([_FakeDoc("cnbc", "Markets rise", "Stocks advanced", now)])
    svc.ingest_and_score(now)
    ctx = svc.attribution.record_assessment(
        svc.assess(_snapshot(), now_ns=now).composite,
        svc.last_assessment.regime,
    )
    assert ctx.as_row()["shadow_mode"] is True
