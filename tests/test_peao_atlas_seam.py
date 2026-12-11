"""PEAO-M5 ATLAS submission seam (directive §8).

ATLAS is a COMPUTATIONAL backend, never a trading decision-maker. The seam stays zero-cost and
fail-closed (``allow_physical=False``, ``$0``), independently re-verifies any returned solution
(never trusts ATLAS's claimed energy), and honestly falls back to the classical reference when
ATLAS is unreachable or returns an unverifiable solution. Nothing here places an order.
"""

from __future__ import annotations

import numpy as np
import pytest

from cengine.peao.allocation_qubo import build_diversification_qubo, qubo_energy, solve_exact
from cengine.peao.atlas_seam import AtlasConfig, PeaoAtlasSeam


def _problem():
    corr = np.array([[1.0, 0.9, 0.1], [0.9, 1.0, 0.2], [0.1, 0.2, 1.0]])
    Q, const = build_diversification_qubo(corr, cardinality=2, penalty=10.0)
    return Q, const


def test_unreachable_atlas_falls_back_to_classical_at_zero_cost() -> None:
    Q, const = _problem()
    seam = PeaoAtlasSeam(config=AtlasConfig(), atlas_submit=None)  # no service
    r = seam.submit(Q, const, cardinality=2)
    assert r.source == "cengine_local_fallback"
    assert r.cost_usd == 0.0
    assert r.verified is True
    xe, _ = solve_exact(Q, const)
    assert set(r.selected) == set(np.nonzero(xe)[0])


def test_reachable_atlas_solution_is_independently_verified() -> None:
    Q, const = _problem()
    xe, ee = solve_exact(Q, const)

    def atlas_submit(Q_, const_):
        # ATLAS returns the (correct) assignment + a claimed energy.
        return {"x": xe.copy(), "claimed_energy": qubo_energy(Q_, xe, const_)}

    seam = PeaoAtlasSeam(config=AtlasConfig(), atlas_submit=atlas_submit)
    r = seam.submit(Q, const, cardinality=2)
    assert r.source == "atlas"
    assert r.verified is True
    assert r.energy == pytest.approx(ee)
    assert r.cost_usd == 0.0


def test_atlas_wrong_claimed_energy_is_rejected_and_falls_back() -> None:
    Q, const = _problem()
    xe, _ = solve_exact(Q, const)

    def lying_atlas(Q_, const_):
        return {"x": xe.copy(), "claimed_energy": -999.0}  # fabricated energy

    seam = PeaoAtlasSeam(config=AtlasConfig(), atlas_submit=lying_atlas)
    r = seam.submit(Q, const, cardinality=2)
    # Verification recomputes energy from x and catches the lie -> never trusts ATLAS's number.
    assert r.source == "cengine_local_fallback"
    assert r.verified is True  # the fallback result is itself verified


def test_physical_execution_is_fail_closed() -> None:
    Q, const = _problem()
    with pytest.raises(ValueError):
        PeaoAtlasSeam(config=AtlasConfig(allow_physical=True), atlas_submit=None).submit(
            Q, const, cardinality=2
        )


def test_nonzero_budget_is_fail_closed() -> None:
    Q, const = _problem()
    with pytest.raises(ValueError):
        PeaoAtlasSeam(config=AtlasConfig(max_budget_usd=1.0), atlas_submit=None).submit(
            Q, const, cardinality=2
        )


# ---- live feature-selection round-trip (dependency-injected fake ATLAS) ----------------------

def test_live_feature_selection_roundtrip_with_injected_connector() -> None:
    import numpy as np
    from cengine.peao.atlas_seam import feature_selection_roundtrip

    corr = np.array([[1.0, 0.9, 0.1], [0.9, 1.0, 0.2], [0.1, 0.2, 1.0]])

    class _FakeConnector:
        def optimize(self, request):
            # ATLAS-shaped response selecting the least-correlated pair {0,2}.
            return {"run_id": "run-x", "result": {"cost_usd": 0.0, "evidence_hash": "abc",
                    "verification": {"verdict": "Verified"},
                    "observables": {"objective_value": -0.1, "selected_algorithm": "exact",
                                    "convergence": "optimal", "optimality_gap": 0.0,
                                    "constraints_satisfied": True,
                                    "solution": {"mask": [True, False, True],
                                                 "selected_features": [0, 2]}}}}

    def _fake_builder(**kw):
        return {"objective": kw}  # the request shape is irrelevant to the fake connector

    r = feature_selection_roundtrip(_FakeConnector(), corr, cardinality=2, penalty=10.0,
                                    request_builder=_fake_builder)
    assert r.source == "atlas"
    assert set(r.selected) == {0, 2}
    assert r.verified is True
    assert r.cost_usd == 0.0


def test_live_roundtrip_fail_closed_on_physical() -> None:
    import numpy as np
    from cengine.peao.atlas_seam import AtlasConfig, feature_selection_roundtrip
    corr = np.eye(3)
    with pytest.raises(ValueError):
        feature_selection_roundtrip(object(), corr, cardinality=2,
                                    config=AtlasConfig(allow_physical=True),
                                    request_builder=lambda **k: {})
