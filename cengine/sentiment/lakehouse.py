"""Local Parquet sentiment lakehouse (M9 §10).

Extends the existing lakehouse by rooting a dedicated medallion tree at
``data/lakehouse/sentiment/`` and reusing the repository's :class:`ParquetWriter`
(atomic publish, content-hash idempotency, zstd, manifests, quarantine, restart
recovery) rather than inventing a new storage abstraction.

Every row carries independent provenance timestamps -- ``published_at_ns``,
``observed_at_ns``, ``ingested_at_ns`` and ``available_at_ns`` -- plus feed
provenance (``requested_feed``, ``active_feed``, ``observation_feed``,
``feed_transition_id``, ``quality_flags``) where applicable. Market snapshots are
partitioned by feed (``sip`` / ``iex``) so SIP and IEX observations are never
silently combined. Historical reconstruction must exclude any observation whose
``available_at_ns`` is after the decision timestamp.

The writer is append-oriented, nonblocking and fail-safe: a persistence failure
returns a failed ``WriteResult`` and is never raised into the caller, so the
execution path is unaffected (M9 §12).
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from cengine.lakehouse.config import LakehouseConfig
from cengine.lakehouse.parquet_writer import ParquetWriter

LOGGER = logging.getLogger(__name__)

SENTIMENT_SCHEMA_VERSION = "sentiment-lakehouse-1.0.0"

# Dataset registry per layer (M9 §10 tree).
BRONZE_DATASETS = (
    "news",
    "market_snapshots",
    "fear_greed",
    "options",
    "source_health",
    "feed_transitions",
)
SILVER_DATASETS = (
    "normalized_news",
    "financial_entities",
    "event_clusters",
    "model_predictions",
    "technical_features",
    "feed_quality",
    "asset_sentiment",
    "market_narratives",
    "cross_asset_signals",
)
GOLD_DATASETS = (
    "composite_sentiment",
    "market_regimes",
    "regime_transitions",
    "strategy_recommendations",
    "decision_attribution",
    "execution_outcomes",
    "training_datasets",
    "model_evaluations",
)


class SentimentLakehouse:
    """Append-oriented writer + reader for the sentiment medallion tree."""

    def __init__(
        self, root: str | Path = "data/lakehouse", *, config: LakehouseConfig | None = None
    ) -> None:
        sentiment_root = Path(root) / "sentiment"
        if config is not None:
            # Re-root a supplied config at the sentiment subtree, preserving codec/limits.
            from dataclasses import replace

            self.config = replace(config, root=sentiment_root)
        else:
            self.config = LakehouseConfig(root=sentiment_root)
        self.writer = ParquetWriter(self.config)
        self.writer.recover_incomplete()

    # ------------------------------------------------------------------ helpers
    def _stamp(self, row: dict, *, feed: str | None) -> dict:
        now = time.time_ns()
        out = dict(row)
        out.setdefault("ingested_at_ns", now)
        out.setdefault("available_at_ns", out.get("ingested_at_ns", now))
        # The lakehouse partitioner keys on event_timestamp_ns + source_feed.
        if "event_timestamp_ns" not in out:
            out["event_timestamp_ns"] = (
                out.get("published_at_ns") or out.get("observed_at_ns") or now
            )
        if feed is not None:
            out.setdefault("source_feed", feed)
            out.setdefault("observation_feed", feed)
        else:
            out.setdefault("source_feed", "internal")
        out.setdefault("schema_version", SENTIMENT_SCHEMA_VERSION)
        return out

    def _append(
        self, layer: str, dataset: str, rows: list[dict], *, feed: str | None = None
    ) -> int:
        if not rows:
            return 0
        stamped = [self._stamp(r, feed=feed) for r in rows]
        results = self.writer.write_rows(layer, dataset, stamped)
        written = sum(r.rows for r in results if getattr(r, "ok", False))
        failed = [
            r for r in results
            if not getattr(r, "ok", False) and r.reason not in {"empty", "idempotent"}
        ]
        if failed:
            LOGGER.warning("sentiment lakehouse %s/%s: %d parts failed (%s)",
                           layer, dataset, len(failed), failed[0].reason)
        return written

    # ------------------------------------------------------------------- bronze
    def ingest_news(self, docs: list[dict]) -> int:
        return self._append("bronze", "news", docs, feed="external")

    def ingest_market_snapshot(self, rows: list[dict], *, feed: str) -> int:
        """Raw per-symbol market observations, partitioned by feed (sip/iex)."""
        return self._append("bronze", "market_snapshots", rows, feed=feed)

    def ingest_fear_greed(self, rows: list[dict]) -> int:
        return self._append("bronze", "fear_greed", rows, feed="external")

    def ingest_options(self, rows: list[dict]) -> int:
        return self._append("bronze", "options", rows, feed="external")

    def ingest_source_health(self, rows: list[dict]) -> int:
        return self._append("bronze", "source_health", rows, feed="internal")

    def record_feed_transition(self, transition_row: dict) -> int:
        return self._append("bronze", "feed_transitions", [transition_row],
                            feed=transition_row.get("to_feed", "internal"))

    # ------------------------------------------------------------------- silver
    def write_model_predictions(self, rows: list[dict]) -> int:
        return self._append("silver", "model_predictions", rows, feed="external")

    def write_asset_sentiment(self, rows: list[dict], *, feed: str = "sip") -> int:
        return self._append("silver", "asset_sentiment", rows, feed=feed)

    def write_technical_features(self, rows: list[dict], *, feed: str) -> int:
        return self._append("silver", "technical_features", rows, feed=feed)

    def write_feed_quality(self, rows: list[dict], *, feed: str) -> int:
        return self._append("silver", "feed_quality", rows, feed=feed)

    def write_cross_asset_signals(self, rows: list[dict], *, feed: str = "sip") -> int:
        return self._append("silver", "cross_asset_signals", rows, feed=feed)

    def write_market_narratives(self, rows: list[dict]) -> int:
        return self._append("silver", "market_narratives", rows, feed="external")

    def write_event_clusters(self, rows: list[dict]) -> int:
        return self._append("silver", "event_clusters", rows, feed="external")

    def write_financial_entities(self, rows: list[dict]) -> int:
        return self._append("silver", "financial_entities", rows, feed="external")

    def write_normalized_news(self, rows: list[dict]) -> int:
        return self._append("silver", "normalized_news", rows, feed="external")

    # --------------------------------------------------------------------- gold
    def write_composite_sentiment(self, row: dict, *, feed: str = "sip") -> int:
        return self._append("gold", "composite_sentiment", [row], feed=feed)

    def write_market_regime(self, row: dict, *, feed: str = "sip") -> int:
        return self._append("gold", "market_regimes", [row], feed=feed)

    def write_regime_transition(self, row: dict, *, feed: str = "sip") -> int:
        return self._append("gold", "regime_transitions", [row], feed=feed)

    def write_strategy_recommendation(self, rows: list[dict], *, feed: str = "sip") -> int:
        return self._append("gold", "strategy_recommendations", rows, feed=feed)

    def write_decision_attribution(self, rows: list[dict], *, feed: str = "sip") -> int:
        return self._append("gold", "decision_attribution", rows, feed=feed)

    def write_execution_outcomes(self, rows: list[dict], *, feed: str = "sip") -> int:
        return self._append("gold", "execution_outcomes", rows, feed=feed)

    def write_training_dataset(self, rows: list[dict], *, feed: str = "sip") -> int:
        return self._append("gold", "training_datasets", rows, feed=feed)

    def write_model_evaluation(self, rows: list[dict]) -> int:
        return self._append("gold", "model_evaluations", rows, feed="internal")

    # -------------------------------------------------------------------- reads
    def count(self, layer: str, dataset: str) -> int:
        """Row count for a dataset via DuckDB glob (0 if not yet materialised)."""
        path = self.config.dataset_path(layer, dataset)
        glob = str(path / "**" / "*.parquet")
        if not path.exists():
            return 0
        try:
            import duckdb

            con = duckdb.connect()
            try:
                res = con.execute(
                    f"SELECT COUNT(*) FROM read_parquet('{glob}', union_by_name=true)"
                ).fetchone()
                return int(res[0]) if res else 0
            finally:
                con.close()
        except Exception:  # noqa: BLE001 - reporting must never raise
            return 0

    def stats(self) -> dict:
        """Dataset statistics for the dashboard / report (record counts by feed)."""
        out: dict = {"root": str(self.config.root), "datasets": {}}
        for layer, names in (("bronze", BRONZE_DATASETS), ("silver", SILVER_DATASETS),
                             ("gold", GOLD_DATASETS)):
            for name in names:
                c = self.count(layer, name)
                if c:
                    out["datasets"][f"{layer}/{name}"] = c
        out["total_records"] = sum(out["datasets"].values())
        # Feed-split for market snapshots (SIP vs IEX Parquet record counts).
        out["sip_snapshot_records"] = self._count_feed("bronze", "market_snapshots", "sip")
        out["iex_snapshot_records"] = self._count_feed("bronze", "market_snapshots", "iex")
        return out

    def _count_feed(self, layer: str, dataset: str, feed: str) -> int:
        # Partition dirs are written feed-first (sorted): feed=<f>/trade_date=.../
        path = self.config.dataset_path(layer, dataset)
        glob = str(path / f"feed={feed}" / "**" / "*.parquet")
        try:
            import duckdb

            con = duckdb.connect()
            try:
                res = con.execute(
                    f"SELECT COUNT(*) FROM read_parquet('{glob}', union_by_name=true)"
                ).fetchone()
                return int(res[0]) if res else 0
            except Exception:  # noqa: BLE001 - glob may match nothing
                return 0
            finally:
                con.close()
        except Exception:  # noqa: BLE001
            return 0
