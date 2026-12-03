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

    def to_dict(self) -> dict:
        return {
            "meta": self.meta.to_dict(),
            "features": self.features.to_dict(),
            "regime": self.regime.to_dict() if self.regime is not None else None,
            "scenario": self.scenario.to_dict() if self.scenario is not None else None,
            "sentiment_available": self.sentiment_available,
            "n_observations_used": self.n_observations_used,
            "degraded": list(self.degraded),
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
        inst = instrument_id or (visible[-1].meta.instrument_id if visible else None)
        meta = ObservationMeta(
            event_ts_ns=(visible[-1].meta.event_ts_ns if visible else as_of_ns),
            available_ts_ns=as_of_ns,
            instrument_id=inst,
            asset_class=(visible[-1].meta.asset_class if visible else None),
            account_scope=account_scope,
            model_version=self.model_version,
        )
        degraded: list[str] = []

        arr = np.asarray(prices, dtype=float)
        rets = np.diff(np.log(arr)) if arr.size >= 2 else np.array([])
        feature_matrix = (np.column_stack([rets, np.abs(rets)]) if rets.size
                          else np.empty((0, 2)))
        latest = ((float(rets[-1]), float(abs(rets[-1]))) if rets.size else ())
        features = FeatureVector(meta=meta, names=("log_return", "abs_log_return"),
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
        )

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
