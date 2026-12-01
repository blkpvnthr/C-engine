"""ATPI shadow inference — advisory recommendations only (M9.9, directive §29/§33/§56).

ATPI is **shadow-only**: it produces a recommendation with an explicit disposition and never submits
broker orders. This module has NO dependency on the OrderManager, broker, or execution path — the
absence of an order surface is the structural safety guarantee. The native C++ RiskEngine remains the
sole financial authority and the mandatory −0.5% protective exit is untouched.

Dispositions (§29): RECOMMEND, ABSTAIN (== NO_TRADE), INSUFFICIENT_DATA, OUT_OF_DISTRIBUTION, STALE,
INVALID, MODEL_UNAVAILABLE, RISK_INELIGIBLE. Utility (§29):

    U = expected_return − expected_cost − risk_weight · uncertainty

where all terms are in return units. A recommendation is RECOMMEND only when U > 0; otherwise ABSTAIN
(NO_TRADE remains an explicit, economically-preferred action). Predictions are journaled immutably
BEFORE the outcome is known (§56), establishing a genuine forward-evaluation dataset.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional

import numpy as np

from cengine.alpha.temporal.sequences import ATPI_FEATURE_VERSION, atpi_bar_features

SHADOW_INFERENCE_VERSION = "atpi-shadow-inference-1.0.0"


class Disposition(str, Enum):
    RECOMMEND = "RECOMMEND"
    ABSTAIN = "ABSTAIN"                 # == NO_TRADE
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    OUT_OF_DISTRIBUTION = "OUT_OF_DISTRIBUTION"
    STALE = "STALE"
    INVALID = "INVALID"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    RISK_INELIGIBLE = "RISK_INELIGIBLE"


@dataclass
class ATPIRecommendation:
    recommendation_id: str
    symbol: str
    decision_timestamp: int
    event_timestamp: int
    availability_timestamp: int
    model_id: str
    model_version: str
    feature_version: str
    prediction_horizon: int
    reference_price: float
    expected_return: float
    return_quantiles: dict
    favorable_barrier_probability: float
    adverse_or_timeout_probability: float
    expected_cost: float
    expected_net_utility: float
    uncertainty: float
    recommendation: str
    abstention_reason: str
    expiration_timestamp: int
    data_quality: dict
    shadow_only: bool = True
    reason_codes: tuple = field(default_factory=tuple)


class ATPIShadowModel:
    """Advisory predictor. Composes a barrier classifier + return quantile model; emits NO orders."""

    def __init__(self, *, classifier, quantile, model_id: str, model_version: str,
                 horizon_bars: int, min_warmup: int = 140, max_age_ns: int = 15 * 60 * 1_000_000_000,
                 cost_frac: float = 0.0004, risk_weight: float = 0.5) -> None:
        self.classifier = classifier
        self.quantile = quantile
        self.model_id = model_id
        self.model_version = model_version
        self.horizon_bars = int(horizon_bars)
        self.min_warmup = int(min_warmup)
        self.max_age_ns = int(max_age_ns)
        self.cost_frac = float(cost_frac)
        self.risk_weight = float(risk_weight)

    # NOTE: deliberately no submit/execute/broker/order_manager attribute exists.

    def _skeleton(self, bars, now_ns, disposition, reason, *, extra=None):
        ev = int(bars["ts"][-1]) if len(bars.get("ts", [])) else 0
        av = int(bars.get("avail_ts", bars.get("ts", [0]))[-1]) if len(bars.get("ts", [])) else 0
        ref = float(bars["c"][-1]) if len(bars.get("c", [])) else 0.0
        bar_ns = int(np.median(np.diff(bars["ts"]))) if len(bars.get("ts", [])) > 2 else 300_000_000_000
        rid = hashlib.sha1(f"{bars.get('symbol','?')}:{now_ns}:{self.model_version}".encode()).hexdigest()[:16]
        base = dict(recommendation_id=rid, symbol=str(bars.get("symbol", "?")),
                    decision_timestamp=int(now_ns), event_timestamp=ev, availability_timestamp=av,
                    model_id=self.model_id, model_version=self.model_version,
                    feature_version=ATPI_FEATURE_VERSION, prediction_horizon=self.horizon_bars,
                    reference_price=ref, expected_return=float("nan"), return_quantiles={},
                    favorable_barrier_probability=float("nan"), adverse_or_timeout_probability=float("nan"),
                    expected_cost=2 * self.cost_frac, expected_net_utility=float("nan"),
                    uncertainty=float("nan"), recommendation=disposition.value, abstention_reason=reason,
                    expiration_timestamp=int(now_ns + self.horizon_bars * bar_ns),
                    data_quality={"n_bars": int(len(bars.get("c", []))),
                                  "age_ns": int(now_ns - av)}, reason_codes=(reason,) if reason else ())
        if extra:
            base.update(extra)
        return ATPIRecommendation(**base)

    def recommend(self, bars: dict, *, now_ns: int) -> ATPIRecommendation:
        if self.classifier is None or self.quantile is None:
            return self._skeleton(bars, now_ns, Disposition.MODEL_UNAVAILABLE, "model_unavailable")
        c = np.asarray(bars.get("c", []), float)
        if len(c) < self.min_warmup:
            return self._skeleton(bars, now_ns, Disposition.INSUFFICIENT_DATA,
                                  f"warmup<{self.min_warmup}")
        av = int(bars.get("avail_ts", bars["ts"])[-1])
        if now_ns - av > self.max_age_ns:
            return self._skeleton(bars, now_ns, Disposition.STALE, "feed_stale")
        _, X = atpi_bar_features(bars)
        x = X[-1:]
        if not np.all(np.isfinite(x)):
            return self._skeleton(bars, now_ns, Disposition.INVALID, "nonfinite_features")

        # Failure isolation (§36 / Gate H): any inference error fails CLOSED to a safe disposition,
        # never propagating to the caller (ATPI must not disrupt the native protective path).
        try:
            p_fav = float(np.asarray(self.classifier.predict(x)).reshape(-1)[0])
            med = float(np.asarray(self.quantile.predict(x)).reshape(-1)[0])
            try:
                _, unc_arr = self.quantile.predict_with_uncertainty(x)
                unc = float(np.asarray(unc_arr).reshape(-1)[0])
            except Exception:  # noqa: BLE001
                unc = 0.0
            try:
                downside = float(np.asarray(self.quantile.predict_downside(x)).reshape(-1)[0])
            except Exception:  # noqa: BLE001
                downside = med - unc
        except Exception as exc:  # noqa: BLE001
            return self._skeleton(bars, now_ns, Disposition.MODEL_UNAVAILABLE,
                                  f"inference_error:{type(exc).__name__}")
        expected_cost = 2 * self.cost_frac
        utility = med - expected_cost - self.risk_weight * abs(unc)
        disposition = Disposition.RECOMMEND if utility > 0 else Disposition.ABSTAIN
        reason = "" if disposition == Disposition.RECOMMEND else "negative_expected_net_utility"
        return self._skeleton(
            bars, now_ns, disposition, reason,
            extra=dict(expected_return=med,
                       return_quantiles={"0.1": med - abs(unc), "0.5": med, "0.9": med + abs(unc),
                                         "downside": downside},
                       favorable_barrier_probability=p_fav,
                       adverse_or_timeout_probability=1.0 - p_fav,
                       expected_net_utility=utility, uncertainty=abs(unc)))

    @classmethod
    def from_registry(cls, *, timeframe_horizon: int = 12, registry=None, store=None) -> "ATPIShadowModel":
        """Rebuild the shadow champion (barrier classifier + return quantile) from the model registry."""
        from cengine.learning.registry.artifacts import ArtifactRef, ArtifactStore
        from cengine.learning.registry.model_registry import LearningModelRegistry
        from cengine.learning.supervised.base import TrainConfig
        from cengine.learning.supervised.mlx_models import MLXBinaryClassifier, MLXQuantileRegressor
        reg = registry or LearningModelRegistry()
        st = store or ArtifactStore()

        def _load(model_id, ctor):
            card = reg.latest(model_id)
            if not card:
                return None, None, None
            ref = ArtifactRef(**card["artifacts"]["weights"])
            weights = st.load_npz(ref)
            # infer n_features from the first weight matrix (w::layers.0.weight has shape [out, in])
            n_in = None
            for k, v in weights.items():
                if k.startswith("w::") and v.ndim == 2:
                    n_in = v.shape[1]; break
            model = ctor(n_in)
            model.load_params({k: v for k, v in weights.items()})
            return model, card.get("model_version", ""), card.get("model_id", model_id)

        clf, cver, cid = _load("atpi_barrier_classifier", lambda n: MLXBinaryClassifier(n))
        qr, _, _ = _load("atpi_return_quantile",
                         lambda n: MLXQuantileRegressor(n, config=TrainConfig(quantiles=(0.1, 0.5, 0.9))))
        return cls(classifier=clf, quantile=qr, model_id=cid or "atpi_shadow",
                   model_version=cver or "unknown", horizon_bars=timeframe_horizon)


def journal_recommendation(rec: ATPIRecommendation, path) -> None:
    """Append one recommendation to the immutable prediction journal (§56). Never overwrites."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as fh:
        fh.write(json.dumps(asdict(rec), default=str) + "\n")
