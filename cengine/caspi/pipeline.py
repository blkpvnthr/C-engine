"""CASPI §8 — integrated analytical vertical slice.

A single, analytical-only pipeline that wires the CASPI contracts, the causal Gaussian HMM,
and the Monte Carlo scenario engine into one reproducible flow and persists the result through
the canonical account database. It has NO execution surface — no OrderManager, venue, or order
path — so it can never submit a brokerage order. Each stage is failure-isolated: a component
error degrades that stage (recorded) without crashing the pipeline or the other stages.

Causality: all inputs are first filtered to those available at or before ``as_of_ns``; the
derived result's ``available_ts_ns`` is ``as_of_ns`` (no future leakage).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

import numpy as np

from cengine.caspi.contracts import (
    FeatureVector,
    ObservationMeta,
    QuantityKind,
    RegimePosterior,
    SimulationResult,
    point_in_time,
    regime_posterior_from_hmm,
    simulation_result_from_summary,
)


@dataclass(frozen=True)
class AnalyticalResult:
    meta: ObservationMeta
    features: FeatureVector
    regime: Optional[RegimePosterior]
    scenario: Optional[SimulationResult]
    sentiment_available: bool
    n_observations_used: int
    degraded: tuple[str, ...]
    sentiment_feature_used: bool = False
    sentiment_missing: bool = False
    sentiment_disagreement: float = 0.0
    sentiment_abstained: bool = False

    def to_dict(self) -> dict:
        return {
            "meta": self.meta.to_dict(),
            "features": self.features.to_dict(),
            "regime": self.regime.to_dict() if self.regime is not None else None,
            "scenario": self.scenario.to_dict() if self.scenario is not None else None,
            "sentiment_available": self.sentiment_available,
            "n_observations_used": self.n_observations_used,
            "degraded": list(self.degraded),
            "sentiment_feature_used": self.sentiment_feature_used,
            "sentiment_missing": self.sentiment_missing,
            "sentiment_disagreement": self.sentiment_disagreement,
            "sentiment_abstained": self.sentiment_abstained,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "AnalyticalResult":
        return cls(
            meta=ObservationMeta.from_dict(d["meta"]),
            features=FeatureVector.from_dict(d["features"]),
            regime=RegimePosterior.from_dict(d["regime"]) if d.get("regime") else None,
            scenario=SimulationResult.from_dict(d["scenario"]) if d.get("scenario") else None,
            sentiment_available=bool(d["sentiment_available"]),
            n_observations_used=int(d["n_observations_used"]),
            degraded=tuple(d.get("degraded", [])),
            sentiment_feature_used=bool(d.get("sentiment_feature_used", False)),
            sentiment_missing=bool(d.get("sentiment_missing", False)),
            sentiment_disagreement=float(d.get("sentiment_disagreement", 0.0)),
            sentiment_abstained=bool(d.get("sentiment_abstained", False)),
        )


class AnalyticalPipeline:
    def __init__(self, hmm, mc_engine, *, model_version: str,
                 mc_horizon: int = 10, mc_paths: int = 1000) -> None:
        self.hmm = hmm
        self.mc = mc_engine
        self.model_version = model_version
        self.mc_horizon = int(mc_horizon)
        self.mc_paths = int(mc_paths)

    def run(self, market_obs, *, as_of_ns: int, sentiment_obs=None,
            instrument_id: Optional[str] = None, account_scope: Optional[str] = None
            ) -> AnalyticalResult:
        visible = point_in_time(market_obs, as_of_ns)
        vis_sent = point_in_time(sentiment_obs or [], as_of_ns)
        prices = [float(o.price_ticks) for o in visible if o.price_ticks is not None]
        degraded: list[str] = []
        arr = np.asarray(prices, dtype=float)
        rets = np.diff(np.log(arr)) if arr.size >= 2 else np.array([])
        n_feat = int(self.hmm.n_features)

        # Feature assembly: log-return + abs, plus a causal point-in-time sentiment column
        # when the fitted model expects it. The sentiment join is per-row causal (a later or
        # revised observation cannot affect an earlier row); missing sentiment is imputed but
        # FLAGGED (never silently neutral); independent conflicting evidence is quantified
        # (disagreement) and may abstain rather than apply last-write-wins.
        all_cols = [rets, np.abs(rets)]
        all_names = ["log_return", "abs_log_return"]
        sentiment_feature_used = False
        sentiment_missing = False
        disagreement = 0.0
        abstained = False
        if n_feat >= 3 and rets.size:
            scol, smask, disagreement, abstained = self._resolve_sentiment_series(visible, vis_sent)
            all_cols.append(scol)
            all_names.append("sentiment")
            sentiment_feature_used = True
            sentiment_missing = bool(smask[-1]) if smask.size else True

        inst = instrument_id or (visible[-1].meta.instrument_id if visible else None)
        meta = ObservationMeta(
            event_ts_ns=(visible[-1].meta.event_ts_ns if visible else as_of_ns),
            available_ts_ns=as_of_ns,
            instrument_id=inst,
            asset_class=(visible[-1].meta.asset_class if visible else None),
            account_scope=account_scope,
            model_version=self.model_version,
            predictive_uncertainty=(disagreement if sentiment_feature_used else None),
        )

        cols = all_cols[:n_feat] if rets.size else []
        feature_matrix = np.column_stack(cols) if cols else np.empty((0, n_feat))
        latest = tuple(float(c[-1]) for c in cols) if rets.size else ()
        features = FeatureVector(meta=meta, names=tuple(all_names[:len(cols)] or all_names[:2]),
                                 values=latest, kind=QuantityKind.DETERMINISTIC)

        regime: Optional[RegimePosterior] = None
        if feature_matrix.shape[0] >= 1:
            try:
                regime = regime_posterior_from_hmm(self.hmm, feature_matrix, meta)
            except Exception:  # noqa: BLE001 - failure isolation
                degraded.append("regime")
        else:
            degraded.append("regime")

        scenario: Optional[SimulationResult] = None
        try:
            s0 = prices[-1] if prices else 100.0
            mu = float(np.mean(rets)) if rets.size else 0.0
            sigma = float(np.std(rets)) if rets.size > 1 else 0.02
            paths = self.mc.simulate_gbm(s0, mu, max(sigma, 1e-6), self.mc_horizon, self.mc_paths)
            scenario = simulation_result_from_summary(self.mc.summarize(paths), meta)
        except Exception:  # noqa: BLE001 - failure isolation
            degraded.append("scenario")

        return AnalyticalResult(
            meta=meta, features=features, regime=regime, scenario=scenario,
            sentiment_available=bool(vis_sent), n_observations_used=len(visible),
            degraded=tuple(degraded),
            sentiment_feature_used=sentiment_feature_used, sentiment_missing=sentiment_missing,
            sentiment_disagreement=disagreement, sentiment_abstained=abstained,
        )

    @staticmethod
    def _resolve_one(eligible, row_time):
        """Resolve the sentiment value for one row from its eligible observations.

        Revisions (same non-empty observation_id) collapse to the latest revision available
        (latest wins — not a contradiction). The remaining INDEPENDENT observations are
        combined by freshness weight; disagreement is the freshness-weighted dispersion, and a
        strong sign conflict abstains rather than applying last-write-wins.

        Returns (value, missing, disagreement, abstained).
        """
        groups: dict = {}
        for idx, s in enumerate(eligible):
            key = s.observation_id or f"__anon_{idx}"
            cur = groups.get(key)
            rank = (s.meta.available_ts_ns, s.revision)
            if cur is None or rank > (cur.meta.available_ts_ns, cur.revision):
                groups[key] = s
        effective = [s for s in groups.values() if s.score is not None]
        if not effective:
            return 0.0, True, 0.0, False
        if len(effective) == 1:
            return float(effective[0].score), False, 0.0, False
        weights = np.array([1.0 / (1.0 + max(0, row_time - s.meta.available_ts_ns))
                            for s in effective])
        scores = np.array([float(s.score) for s in effective])
        wsum = weights.sum()
        value = float((weights * scores).sum() / wsum)
        disagreement = float(np.sqrt((weights * (scores - value) ** 2).sum() / wsum))
        abstained = bool(np.any(scores > 0.2) and np.any(scores < -0.2))  # strong sign conflict
        return value, False, disagreement, abstained

    def _resolve_sentiment_series(self, visible, vis_sent):
        """Per-return-row causal resolution. Returns (col, missing_mask, last_disagreement,
        last_abstained). Row j sees only sentiment available at/<= visible[j+1]'s time."""
        row_times = [visible[j + 1].meta.available_ts_ns for j in range(len(visible) - 1)]
        ordered = sorted(vis_sent, key=lambda s: s.meta.available_ts_ns)
        col = np.zeros(len(row_times))
        mask = np.zeros(len(row_times), dtype=bool)
        last_dis = 0.0
        last_abs = False
        for i, rt in enumerate(row_times):
            eligible = [s for s in ordered if s.meta.available_ts_ns <= rt]
            value, missing, dis, abst = self._resolve_one(eligible, rt)
            col[i] = value
            mask[i] = missing
            last_dis, last_abs = dis, abst
        return col, mask, last_dis, last_abs

    # -- persistence via the canonical account database -----------------------
    @staticmethod
    def persist(result: AnalyticalResult, db, *, key: str) -> None:
        db.record("research_metadata", {
            "key": key,
            "ts_ns": int(result.meta.available_ts_ns),
            "value_json": json.dumps(result.to_dict(), sort_keys=True, default=str),
        })

    @staticmethod
    def load(db, *, account_key: str, key: str) -> Optional[AnalyticalResult]:
        rows = db.query(
            "SELECT value_json FROM research_metadata WHERE account_key = ? AND key = ?",
            [account_key, key],
        )
        if not rows:
            return None
        return AnalyticalResult.from_dict(json.loads(rows[0][0]))
