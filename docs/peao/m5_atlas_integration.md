# PEAO-M5 — ATLAS Computational Integration

**Status: IMPLEMENTATION COMPLETE + GENUINE ZERO-COST ROUND-TRIP VERIFIED against a live ATLAS
service. ATLAS matched the classical reference exactly; no quantum advantage claimed (ATLAS chose
classical exact at this scale).**

Modules: `cengine/peao/allocation_qubo.py`, `cengine/peao/atlas_seam.py`.
Tests: `tests/test_peao_allocation_qubo.py` (4), `tests/test_peao_atlas_seam.py` (7) — **11
passing**. Artifact: `reports/peao/m5_atlas_roundtrip.json`. Closes the mathematically-appropriate
part of directive §8.

## 1. The QUBO (`allocation_qubo.py`)

A **diversification selection** QUBO: choose `cardinality` assets minimizing summed pairwise
correlation under a quadratic cardinality penalty — using only an observed correlation matrix,
**no fabricated expected returns**. Classical reference solvers (`solve_exact` brute-force for
n ≤ 22; `solve_greedy`) are the baseline any ATLAS/quantum result is compared against.

## 2. The seam (`atlas_seam.py`)

- `PeaoAtlasSeam.submit` — general QUBO submission with **independent verification** (energy
  recomputed locally; ATLAS's claimed energy never trusted) and **classical fallback**; tests
  cover unreachable-ATLAS fallback, verified ATLAS acceptance, lying-ATLAS rejection, and
  fail-closed on `allow_physical`/`max_budget_usd`.
- `live_atlas_connector()` — lazily constructs the real `atlas_client.AtlasConnector`
  (`atlas_client` is a sibling checkout, **not** a repo dependency; absence → `None` → classical
  path). The repo never hard-imports it, so regression is unaffected where it is absent.
- `feature_selection_roundtrip(connector, correlation, cardinality)` — the genuine ATLAS workload
  (`feature_selection_request`: relevance=0, redundancy=correlation), fail-closed and zero-cost,
  re-scoring the returned selection locally.

## 3. Genuine round-trip (`reports/peao/m5_atlas_roundtrip.json`)

Live ATLAS at `127.0.0.1:8099`, health `{"zero_cost_policy":"fail_closed","external_cost_budget_usd":0.0}`.
Diversification pick-5 over 10 liquid symbols' genuine daily-return correlation (2025 H1, 123
trading days):

| | selection | summed pairwise corr |
|---|---|---|
| Classical exact (reference) | SPY, AAPL, TZA, MOS, PRU | −1.1540 |
| **ATLAS** (`exact`, `optimal`, gap 0.0, \$0, Verified) | **SPY, AAPL, TZA, MOS, PRU** | **−1.1540** |

**Agreement with the classical reference: exact.** ATLAS returned `cost_usd=0.0`, an
`evidence_hash`, and verdict `Verified`. The production code path (`live_atlas_connector` +
`feature_selection_roundtrip`) was also exercised live end-to-end (`source=atlas`, verified, \$0).

## 4. Honest findings

- **ATLAS integration is functional and zero-cost** — a genuine, verified round-trip, not a stub.
- **No quantum advantage** — ATLAS advertises quantum backends (`qaoa`, `qaoa_gradient`), but for
  this problem size it selected **classical exact** and matched the brute-force reference exactly.
  No speed/quality advantage is demonstrated or claimed; quantum stays experimental (directive §8).
- **Zero-cost policy preserved** — `allow_physical=False`, `$0` enforced fail-closed on both the
  PEAO side and the ATLAS service side.
- **Caveat (ATLAS's own):** ATLAS reports *numerical correctness only*; downstream predictive
  value is the caller's responsibility and is **not** claimed here. PEAO used relevance=0, so this
  is a pure diversification selection, not a return-maximizing allocation.

## 5. Boundary

The canonical PMTDE ATLAS bridge (`cengine/pmtde/m9/atlas_bridge.py`) lives on another branch;
PEAO's seam is self-contained on `main` and interoperates with the same external `atlas_client`
service. QAOA/quantum comparison on larger instances (where a quantum path might matter) is future
work and must beat the classical reference on measured quality/runtime before any claim is made.
