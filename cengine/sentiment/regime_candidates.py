"""Non-authoritative learned regime-classifier candidates (M9 §9).

The deterministic :class:`~cengine.sentiment.regime.SentimentRegimeEngine` is the
AUTHORITATIVE classifier. These are *candidate* probabilistic/nonlinear models
that may eventually be certified to refine the regime distribution -- but only
through the governed learning + certification path. Until certified they are
research-only and never drive execution.

Models (all optional, behind availability checks; degrade to unavailable):
  * :class:`HMMRegimeCandidate` -- Gaussian HMM (hmmlearn). CAUSAL FILTERING ONLY:
    the filtered posterior at time t uses observations up to t (prefix forward
    pass), never full-sequence smoothing (M9 §9 look-ahead prohibition).
  * :class:`GBMRegimeCandidate` -- gradient-boosted classifier (XGBoost preferred,
    LightGBM fallback, sklearn HistGradientBoosting as a final fallback) over
    sentiment/volatility feature vectors to a regime label.

All expose ``fit(X, y)`` + ``predict_proba(X) -> list[dict[label, p]]`` and an
``available`` flag. Inputs are plain numpy arrays / label lists; no engine
coupling.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from .regime import ALL_REGIMES, Regime

LOGGER = logging.getLogger(__name__)
_LABELS = [r.value for r in ALL_REGIMES]


@dataclass
class CandidateStatus:
    name: str
    available: bool
    fitted: bool
    backend: str = ""
    note: str = ""


class HMMRegimeCandidate:
    """Gaussian HMM regime candidate with causal (filtering) inference."""

    name = "hmm"

    def __init__(self, *, n_states: int = len(ALL_REGIMES), random_state: int = 7) -> None:
        self._n = n_states
        self._rs = random_state
        self._model = None
        self._state_to_label: dict[int, str] = {}
        self._available = self._probe()
        self._fitted = False

    @staticmethod
    def _probe() -> bool:
        # Use find_spec so construction never *executes* a native extension's
        # module-init (avoids OpenMP/libomp double-init crashes when torch is also
        # loaded). The real import happens lazily in fit()/predict_proba().
        import importlib.util

        return importlib.util.find_spec("hmmlearn") is not None

    @property
    def available(self) -> bool:
        return self._available

    def fit(self, X, y: list[str]) -> "HMMRegimeCandidate":
        if not self._available:
            return self
        import numpy as np
        from hmmlearn import hmm

        X = np.asarray(X, dtype=float)
        self._model = hmm.GaussianHMM(
            n_components=self._n, covariance_type="diag", n_iter=50,
            random_state=self._rs, init_params="stmc",
        )
        self._model.fit(X)
        # Map each hidden state to the majority observed label among its
        # (filtered) most-likely assignments, so predictions are human-labelled.
        states = self._filtered_states(X)
        counts: dict[int, dict[str, int]] = {}
        for s, lbl in zip(states, y, strict=False):
            counts.setdefault(s, {}).setdefault(lbl, 0)
            counts[s][lbl] += 1
        for s in range(self._n):
            if s in counts:
                self._state_to_label[s] = max(counts[s], key=counts[s].get)
            else:
                self._state_to_label[s] = Regime.UNCERTAIN.value
        self._fitted = True
        return self

    def _filtered_states(self, X) -> list[int]:
        """Most-likely hidden state at each t using ONLY observations up to t."""
        import numpy as np

        states: list[int] = []
        for t in range(1, len(X) + 1):
            post = self._model.predict_proba(np.asarray(X[:t], dtype=float))
            states.append(int(np.argmax(post[-1])))
        return states

    def predict_proba(self, X) -> list[dict[str, float]]:
        if not (self._available and self._fitted and self._model is not None):
            return [dict.fromkeys(_LABELS, 1.0 / len(_LABELS)) for _ in range(len(X))]
        import numpy as np

        X = np.asarray(X, dtype=float)
        out: list[dict[str, float]] = []
        for t in range(1, len(X) + 1):
            # Causal filtered posterior over hidden states at time t.
            post = self._model.predict_proba(X[:t])[-1]
            dist = dict.fromkeys(_LABELS, 0.0)
            for s in range(self._n):
                dist[self._state_to_label.get(s, Regime.UNCERTAIN.value)] += float(post[s])
            total = sum(dist.values()) or 1.0
            out.append({k: v / total for k, v in dist.items()})
        return out

    def status(self) -> CandidateStatus:
        return CandidateStatus(self.name, self._available, self._fitted, "hmmlearn",
                               "causal filtering (no smoothing)")


class GBMRegimeCandidate:
    """Gradient-boosted regime classifier (XGBoost > LightGBM > sklearn HGB)."""

    name = "gbm"

    def __init__(self, *, random_state: int = 7, backend: str | None = None) -> None:
        self._rs = random_state
        self._model = None
        self._classes: list[str] = []
        # Default backend is sklearn's HistGradientBoosting: it shares no external
        # OpenMP runtime, so it cannot collide with torch's libomp (xgboost/lightgbm
        # can segfault on macOS when imported alongside torch). xgboost/lightgbm are
        # opt-in via CENGINE_SENTIMENT_GBM_BACKEND or the constructor arg.
        import os

        requested = backend or os.environ.get("CENGINE_SENTIMENT_GBM_BACKEND", "sklearn")
        self._requested = requested.lower()
        self._backend = self._resolve_backend(self._requested)
        self._available = self._backend != ""
        self._fitted = False

    @staticmethod
    def _resolve_backend(requested: str) -> str:
        # Probe WITHOUT importing (find_spec) to avoid native module-init at
        # construction time; fall back to sklearn which is always present here.
        import importlib.util

        order = [requested, "sklearn"] if requested != "sklearn" else ["sklearn"]
        for backend in order:
            if backend == "sklearn":
                if importlib.util.find_spec("sklearn") is not None:
                    return "sklearn"
            elif importlib.util.find_spec(backend) is not None:
                return backend
        return ""

    @property
    def available(self) -> bool:
        return self._available

    @property
    def backend(self) -> str:
        return self._backend

    def _new_model(self, n_classes: int):
        if self._backend == "xgboost":
            import xgboost as xgb

            return xgb.XGBClassifier(
                n_estimators=120, max_depth=4, learning_rate=0.1,
                subsample=0.9, random_state=self._rs, num_class=n_classes,
                objective="multi:softprob", verbosity=0,
            )
        if self._backend == "lightgbm":
            import lightgbm as lgb

            return lgb.LGBMClassifier(
                n_estimators=120, max_depth=4, learning_rate=0.1,
                random_state=self._rs, verbose=-1,
            )
        from sklearn.ensemble import HistGradientBoostingClassifier

        return HistGradientBoostingClassifier(max_depth=4, random_state=self._rs)

    def fit(self, X, y: list[str]) -> "GBMRegimeCandidate":
        if not self._available:
            return self
        import numpy as np

        X = np.asarray(X, dtype=float)
        self._classes = sorted(set(y))
        idx = {c: i for i, c in enumerate(self._classes)}
        y_enc = np.asarray([idx[v] for v in y], dtype=int)
        try:
            self._model = self._new_model(len(self._classes))
            self._model.fit(X, y_enc)
            self._fitted = True
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("GBM candidate fit failed (%s): %s", self._backend, exc)
            self._fitted = False
        return self

    def predict_proba(self, X) -> list[dict[str, float]]:
        if not (self._available and self._fitted and self._model is not None):
            return [dict.fromkeys(_LABELS, 1.0 / len(_LABELS)) for _ in range(len(X))]
        import numpy as np

        probs = self._model.predict_proba(np.asarray(X, dtype=float))
        out: list[dict[str, float]] = []
        for row in probs:
            dist = dict.fromkeys(_LABELS, 0.0)
            for cls, p in zip(self._classes, row, strict=False):
                dist[cls] = float(p)
            total = sum(dist.values()) or 1.0
            out.append({k: v / total for k, v in dist.items()})
        return out

    def status(self) -> CandidateStatus:
        return CandidateStatus(self.name, self._available, self._fitted, self._backend,
                               "non-authoritative; certification required")


@dataclass
class RegimeCandidateEnsemble:
    """Holds the candidate models; all non-authoritative until certified."""

    hmm: HMMRegimeCandidate = field(default_factory=HMMRegimeCandidate)
    gbm: GBMRegimeCandidate = field(default_factory=GBMRegimeCandidate)

    def statuses(self) -> list[CandidateStatus]:
        return [self.hmm.status(), self.gbm.status()]
