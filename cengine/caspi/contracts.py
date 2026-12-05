"""CASPI.1 — unified intelligence contracts (directive §4).

Versioned, serializable, validated interface types shared across the CASPI engines. Every
contract carries an :class:`ObservationMeta` with full provenance / timing / version /
uncertainty metadata and explicit *quantity* and *availability* semantics so that missing,
unavailable, stale, estimated, and model-derived values are never silently treated as
neutral/observed zeros.

Causality: ``available_ts_ns`` (information-availability timestamp) is the causal anchor.
:func:`point_in_time` and :func:`assert_no_future_leakage` enforce that a decision at time
``as_of_ns`` only ever sees observations available at or before it.

This layer reuses existing repository types (instrument ids / asset classes from
``market_data.multi_asset``; provenance from ``cengine.decision_events``) as plain
serializable strings, and wraps — never re-implements — the Gaussian HMM and Monte Carlo
numerical engines via adapters.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from enum import Enum
from typing import Any, Optional

CONTRACT_SCHEMA_VERSION = "caspi-contracts-1.0.0"

# Fields that serialize as lists but should reconstruct as tuples.
_TUPLE_FIELDS = frozenset(
    {"symbols", "names", "values", "sources", "state_probabilities", "predicted_next"}
)


class QuantityKind(str, Enum):
    OBSERVED = "observed"              # directly observed market datum
    DETERMINISTIC = "deterministic"   # deterministic calculation from observations
    ESTIMATE = "estimate"             # statistical estimate
    MODEL_DERIVED = "model_derived"   # produced by a (probabilistic) model
    UNAVAILABLE = "unavailable"       # not available (NOT a neutral zero)


class Availability(str, Enum):
    AVAILABLE = "available"
    STALE = "stale"
    UNAVAILABLE = "unavailable"
    MISSING = "missing"


def _plainify(v: Any) -> Any:
    if isinstance(v, ObservationMeta):
        return v.to_dict()
    if isinstance(v, Enum):
        return v.value
    if isinstance(v, tuple):
        return list(v)
    return v


@dataclass(frozen=True)
class ObservationMeta:
    event_ts_ns: int
    available_ts_ns: int
    receipt_ts_ns: int = 0
    processing_ts_ns: int = 0
    instrument_id: Optional[str] = None
    asset_class: Optional[str] = None
    account_scope: Optional[str] = None     # None = shared market obs; set = account-specific
    feed: Optional[str] = None
    session: Optional[str] = None
    feature_version: Optional[str] = None
    model_version: Optional[str] = None
    schema_version: str = CONTRACT_SCHEMA_VERSION
    provenance: Optional[str] = None
    data_quality: Optional[str] = None
    availability: Availability = Availability.AVAILABLE
    confidence: Optional[float] = None
    predictive_uncertainty: Optional[float] = None

    def validate(self) -> None:
        if self.event_ts_ns <= 0:
            raise ValueError("event_ts_ns must be > 0")
        if self.available_ts_ns < self.event_ts_ns:
            raise ValueError("available_ts_ns must be >= event_ts_ns (no pre-event availability)")

    def to_dict(self) -> dict:
        d = asdict(self)
        d["availability"] = self.availability.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "ObservationMeta":
        d = dict(d)
        av = d.get("availability")
        if av is not None and not isinstance(av, Availability):
            d["availability"] = Availability(av)
        return cls(**d)


class _Serial:
    """Generic serialization/validation mixin for contracts carrying a ``meta`` field."""

    def to_dict(self) -> dict:
        return {f.name: _plainify(getattr(self, f.name)) for f in fields(self)}

    @classmethod
    def from_dict(cls, d: dict) -> Any:
        d = dict(d)
        kwargs: dict[str, Any] = {}
        for f in fields(cls):
            v = d.get(f.name)
            if f.name == "meta" and v is not None and not isinstance(v, ObservationMeta):
                v = ObservationMeta.from_dict(v)
            elif f.name == "kind" and v is not None and not isinstance(v, QuantityKind):
                v = QuantityKind(v)
            elif f.name in _TUPLE_FIELDS and isinstance(v, list):
                v = tuple(v)
            kwargs[f.name] = v
        return cls(**kwargs)

    def validate(self) -> None:
        meta: ObservationMeta = self.meta  # type: ignore[attr-defined]
        meta.validate()
        if meta.schema_version != CONTRACT_SCHEMA_VERSION:
            raise ValueError(
                f"contract schema {meta.schema_version!r} != {CONTRACT_SCHEMA_VERSION!r}"
            )


# -- the 14 canonical contracts -----------------------------------------------
@dataclass(frozen=True)
class MarketObservation(_Serial):
    meta: ObservationMeta
    price_ticks: Optional[int] = None
    size: Optional[int] = None
    kind: QuantityKind = QuantityKind.OBSERVED


@dataclass(frozen=True)
class NewsObservation(_Serial):
    meta: ObservationMeta
    article_id: str = ""
    headline: str = ""
    symbols: tuple[str, ...] = ()
    revision: int = 0
    kind: QuantityKind = QuantityKind.OBSERVED


@dataclass(frozen=True)
class OptionsObservation(_Serial):
    meta: ObservationMeta
    contract_symbol: str = ""
    bid_ticks: Optional[int] = None
    ask_ticks: Optional[int] = None
    last_ticks: Optional[int] = None
    kind: QuantityKind = QuantityKind.OBSERVED


@dataclass(frozen=True)
class SentimentObservation(_Serial):
    meta: ObservationMeta
    score: Optional[float] = None
    label: str = ""
    observation_id: str = ""     # stable id of the underlying observation; revisions share it
    source: str = ""             # provenance (distinct sources = independent evidence)
    revision: int = 0            # revision number of the same observation
    kind: QuantityKind = QuantityKind.MODEL_DERIVED


@dataclass(frozen=True)
class FeatureVector(_Serial):
    meta: ObservationMeta
    names: tuple[str, ...] = ()
    values: tuple[float, ...] = ()
    kind: QuantityKind = QuantityKind.DETERMINISTIC


@dataclass(frozen=True)
class RegimeObservation(_Serial):
    meta: ObservationMeta
    regime: str = ""
    kind: QuantityKind = QuantityKind.MODEL_DERIVED


@dataclass(frozen=True)
class RegimePosterior(_Serial):
    meta: ObservationMeta
    state_probabilities: tuple[float, ...] = ()
    predicted_next: tuple[float, ...] = ()
    kind: QuantityKind = QuantityKind.MODEL_DERIVED


@dataclass(frozen=True)
class ReturnDistribution(_Serial):
    meta: ObservationMeta
    mean: Optional[float] = None
    std: Optional[float] = None
    quantiles: dict = field(default_factory=dict)
    kind: QuantityKind = QuantityKind.MODEL_DERIVED


@dataclass(frozen=True)
class CovarianceEstimate(_Serial):
    meta: ObservationMeta
    symbols: tuple[str, ...] = ()
    matrix: list = field(default_factory=list)
    estimator: str = ""
    kind: QuantityKind = QuantityKind.ESTIMATE


@dataclass(frozen=True)
class SimulationResult(_Serial):
    meta: ObservationMeta
    n_paths: int = 0
    expected_return: Optional[float] = None
    var_95: Optional[float] = None
    cvar_95: Optional[float] = None
    quantiles: dict = field(default_factory=dict)
    kind: QuantityKind = QuantityKind.MODEL_DERIVED


@dataclass(frozen=True)
class PortfolioSnapshot(_Serial):
    meta: ObservationMeta
    equity_ticks: Optional[int] = None
    cash_ticks: Optional[int] = None
    weights: dict = field(default_factory=dict)
    kind: QuantityKind = QuantityKind.OBSERVED


@dataclass(frozen=True)
class OptimizationProposal(_Serial):
    meta: ObservationMeta
    objective: str = ""
    target_weights: dict = field(default_factory=dict)
    expected_sharpe: Optional[float] = None
    predicted_improvement: Optional[float] = None
    feasible: bool = True
    rationale: str = ""
    kind: QuantityKind = QuantityKind.MODEL_DERIVED


@dataclass(frozen=True)
class DecisionEvidence(_Serial):
    meta: ObservationMeta
    sources: tuple[str, ...] = ()
    summary: str = ""
    sufficient: bool = True
    kind: QuantityKind = QuantityKind.MODEL_DERIVED


@dataclass(frozen=True)
class ModelArtifact(_Serial):
    meta: ObservationMeta
    model_id: str = ""
    version: str = ""
    artifact_ref: str = ""
    kind: QuantityKind = QuantityKind.DETERMINISTIC


# -- causality / point-in-time helpers ----------------------------------------
def assert_no_future_leakage(meta: ObservationMeta, *, as_of_ns: int) -> None:
    """Raise if the observation's information-availability time is after the decision time."""
    if meta.available_ts_ns > as_of_ns:
        raise ValueError(
            f"future leakage: available_ts_ns {meta.available_ts_ns} > as_of_ns {as_of_ns}"
        )


def point_in_time(observations, as_of_ns: int) -> list:
    """Return only observations available at or before ``as_of_ns`` (no future leakage)."""
    return [o for o in observations if o.meta.available_ts_ns <= as_of_ns]


# -- adapters: wrap existing numerical engines into contracts -----------------
def regime_posterior_from_hmm(hmm, X, meta: ObservationMeta) -> RegimePosterior:
    """Wrap a GaussianHMM's CAUSAL filtered posterior + one-step prediction into a contract."""
    filtered_last = hmm.filter(X)[-1]
    predicted = hmm.predict_next_state(X)
    return RegimePosterior(
        meta=meta,
        state_probabilities=tuple(float(x) for x in filtered_last),
        predicted_next=tuple(float(x) for x in predicted),
        kind=QuantityKind.MODEL_DERIVED,
    )


def simulation_result_from_summary(summary, meta: ObservationMeta) -> SimulationResult:
    """Wrap a Monte Carlo ScenarioSummary into a SimulationResult contract."""
    return SimulationResult(
        meta=meta,
        n_paths=int(summary.n_paths),
        expected_return=float(summary.expected_return),
        var_95=float(summary.var_95),
        cvar_95=float(summary.cvar_95),
        quantiles=dict(summary.quantiles),
        kind=QuantityKind.MODEL_DERIVED,
    )
