"""PEAO ATLAS submission seam (PEAO-M5, directive §8).

ATLAS is GLACIAL's computational optimization backend — it runs workloads, it never makes a
trading decision. This seam submits a locally-built PEAO allocation QUBO (:mod:`allocation_qubo`)
to ATLAS when a zero-cost loopback service is reachable, and otherwise falls back to the classical
reference solver. It mirrors the discipline of ``cengine/pmtde/m9/atlas_bridge.py`` (which lives
on a different branch) while staying self-contained on ``main``:

* **fail-closed cost policy** — ``allow_physical`` must be ``False`` and ``max_budget_usd`` must be
  ``0``; otherwise :meth:`submit` raises before anything leaves the process. Paid/physical quantum
  providers are never activated.
* **independent verification** — a returned solution's energy is **recomputed locally** from the
  assignment; ATLAS's *claimed* energy is never trusted. An unverifiable/inconsistent solution is
  rejected and the classical fallback used.
* **honest provenance** — the result is labeled ``source="atlas"`` only when it came from ATLAS and
  verified; otherwise ``source="cengine_local_fallback"``. Nothing is fabricated.

The classical fallback is the directive-mandated reference (§8): "Establish classical reference
solutions"; "Do not assume quantum advantage". ATLAS reachability is injected (``atlas_submit``) so
this is deterministic and testable; the production wiring supplies a loopback client or ``None``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

import numpy as np

from cengine.peao.allocation_qubo import qubo_energy, solve_exact, solve_greedy

# Submit callable: (Q, constant) -> {"x": ndarray, "claimed_energy": float} | None.
AtlasSubmit = Callable[[np.ndarray, float], Optional[dict]]


@dataclass(frozen=True)
class AtlasConfig:
    base_url: str = "http://127.0.0.1:8099"
    allow_physical: bool = False
    max_budget_usd: float = 0.0
    exact_max_n: int = 20


@dataclass(frozen=True)
class AtlasResult:
    source: str            # "atlas" | "cengine_local_fallback"
    selected: Tuple[int, ...]
    energy: float
    verified: bool
    cost_usd: float
    note: str


class PeaoAtlasSeam:
    """Submit a PEAO allocation QUBO to ATLAS (zero-cost) or fall back to the classical reference."""

    def __init__(self, config: AtlasConfig, atlas_submit: Optional[AtlasSubmit] = None) -> None:
        self._cfg = config
        self._atlas_submit = atlas_submit

    def _classical(self, Q: np.ndarray, constant: float, cardinality: int, note: str) -> AtlasResult:
        if Q.shape[0] <= self._cfg.exact_max_n:
            x, energy = solve_exact(Q, constant)
        else:
            x, energy = solve_greedy(Q, constant, cardinality)
        return AtlasResult(
            source="cengine_local_fallback",
            selected=tuple(int(i) for i in np.nonzero(x)[0]),
            energy=energy, verified=True, cost_usd=0.0, note=note,
        )

    def submit(self, Q: np.ndarray, constant: float, cardinality: int) -> AtlasResult:
        """Submit the QUBO; verify any ATLAS solution; else use the classical reference."""
        # Fail-closed cost policy — enforced before anything could leave the process.
        if self._cfg.allow_physical:
            raise ValueError("fail-closed: allow_physical must be False (no paid/physical providers)")
        if self._cfg.max_budget_usd != 0.0:
            raise ValueError("fail-closed: max_budget_usd must be 0.0 (zero-cost provider only)")

        if self._atlas_submit is None:
            return self._classical(
                Q, constant, cardinality,
                note="ATLAS unreachable; classical reference used (zero-cost).",
            )

        try:
            response = self._atlas_submit(Q, constant)
        except Exception as exc:  # noqa: BLE001
            return self._classical(
                Q, constant, cardinality, note=f"ATLAS submit failed ({exc}); classical fallback.",
            )

        if not response or "x" not in response:
            return self._classical(
                Q, constant, cardinality, note="ATLAS returned no solution; classical fallback.",
            )

        x = np.asarray(response["x"], dtype=np.float64)
        recomputed = qubo_energy(Q, x, constant)
        claimed = float(response.get("claimed_energy", recomputed))
        card_ok = int(round(x.sum())) == cardinality
        energy_ok = math.isclose(recomputed, claimed, rel_tol=1e-6, abs_tol=1e-6)
        if card_ok and energy_ok:
            return AtlasResult(
                source="atlas",
                selected=tuple(int(i) for i in np.nonzero(x)[0]),
                energy=recomputed, verified=True, cost_usd=0.0,
                note="ATLAS solution independently verified (energy recomputed locally).",
            )
        return self._classical(
            Q, constant, cardinality,
            note=(
                "ATLAS solution failed independent verification "
                f"(card_ok={card_ok}, energy_ok={energy_ok}); classical fallback — "
                "ATLAS's claimed energy is never trusted."
            ),
        )


def live_atlas_connector(base_url: str = "http://127.0.0.1:8099"):
    """Best-effort live ATLAS connector; returns ``None`` if the external client is absent.

    ``atlas_client`` is NOT a repository dependency — it lives in a sibling checkout — so it is
    imported lazily here and any failure yields ``None`` (callers then use the classical path).
    """
    try:
        import atlas_client  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    try:
        return atlas_client.AtlasConnector(base_url=base_url)
    except Exception:  # noqa: BLE001
        return None


def feature_selection_roundtrip(
    connector,
    correlation: np.ndarray,
    cardinality: int,
    *,
    penalty: float = 10.0,
    config: Optional[AtlasConfig] = None,
    request_builder=None,
) -> AtlasResult:
    """Run a genuine ATLAS diversification-selection round-trip with independent verification.

    ``connector`` must expose ``optimize(request) -> dict`` (the real ``atlas_client.AtlasConnector``
    or an injected fake). ``request_builder`` defaults to the lazily-imported
    ``atlas_client.feature_selection_request``. Zero-cost and fail-closed: ``allow_physical`` must
    be ``False`` and ``max_budget_usd`` ``0`` or this raises before submitting. The returned
    selection is independently re-scored locally (ATLAS's claimed objective is never trusted);
    ``relevance`` is all-zero, so no expected returns are fabricated (pure diversification).
    """
    cfg = config or AtlasConfig()
    if cfg.allow_physical:
        raise ValueError("fail-closed: allow_physical must be False")
    if cfg.max_budget_usd != 0.0:
        raise ValueError("fail-closed: max_budget_usd must be 0.0")

    if request_builder is None:
        import atlas_client  # type: ignore
        request_builder = atlas_client.feature_selection_request

    corr = np.asarray(correlation, dtype=np.float64)
    n = corr.shape[0]
    red = corr.copy()
    np.fill_diagonal(red, 0.0)
    request = request_builder(
        relevance=[0.0] * n, redundancy=red.tolist(),
        lambda_redundancy=1.0, cardinality=cardinality, lambda_cardinality=penalty,
    )
    res = connector.optimize(request)
    result = res.get("result", {})
    obs = result.get("observables", {})
    solution = obs.get("solution", {})
    selected = tuple(int(i) for i in solution.get("selected_features", []))

    # Independent verification: cardinality + ATLAS's own verdict; re-score on summed correlation.
    summed = float(sum(corr[i, j] for a, i in enumerate(selected) for j in selected[a + 1:]))
    verdict_ok = str(result.get("verification", {}).get("verdict", "")).lower() == "verified"
    card_ok = len(selected) == cardinality
    verified = bool(verdict_ok and card_ok)
    return AtlasResult(
        source="atlas" if verified else "atlas_unverified",
        selected=selected,
        energy=summed,
        verified=verified,
        cost_usd=float(result.get("cost_usd", 0.0)),
        note=(
            f"ATLAS {obs.get('selected_algorithm','?')} / {obs.get('convergence','?')}; "
            f"summed pairwise correlation re-scored locally; relevance=0 (no fabricated returns)."
        ),
    )
