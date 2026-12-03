# M10 Persistence + Convergence — Acceptance Ledger

Status taxonomy (separate axes, per directive §12): **IMPL** = implementation, **OFFLINE** =
offline/mocked integration validated, **AUTH** = authenticated verification, **OPS** =
operational acceptance, **PROD** = production authorization. Legend: ✅ done · ◐ partial ·
☐ not started · ⛔ gated (needs authorization).

> Correction note: these cleanly-scoped values supersede any earlier impression that the DuckDB
> persistence stack was net-new on worktree-M10 — a near-equivalent stack already existed on
> account2; convergence reconciled them (see convergence_report.md).

| Item | IMPL | OFFLINE | AUTH | OPS | PROD | Notes |
|---|---|---|---|---|---|---|
| Account DB identity (`account_db.py`) | ✅ | ✅ | ⛔ | ☐ | ⛔ | identical both lineages; fail-closed bind |
| Account identity reconciliation (§5) | ✅ | ✅ | ⛔ | ☐ | ⛔ | account2 model authoritative; M10 raw path dropped |
| Canonical store (`TradingDatabase`) | ✅ | ✅ | ⛔ | ☐ | ⛔ | single-writer, versioned, idempotent, resource-limited |
| Journal replica + integrity/conflict/gap/watermark | ✅ | ✅ | n/a | ☐ | ⛔ | JSONL authoritative; DuckDB NOT promoted (§4 gates unmet) |
| Order-lifecycle recovery (`ExecutionOrderStore`) | ✅ | ✅ | ⛔ | ☐ | ⛔ | in_flight/ambiguous; broker-reconcile wiring needs creds |
| Resource governance (`resources.py`) | ✅ | ✅ | n/a | ☐ | ⛔ | memory/threads/temp; behavioral-enforcement test = partial |
| Convergence acceptance gate (§7) | ◐ | ◐ | ⛔ | ☐ | ⛔ | union suite green; mocked 13-step harness + schema-migration outstanding |
| Schema migration registry | ◐ | ☐ | — | — | — | account2 version-stamped schema retained; registry graft outstanding |
| Persistence worker (queue/backpressure) — Phase C | ☐ | ☐ | — | — | — | not started on converged base |
| MongoDB decommission verification — Phase D | ✅ | ✅ | n/a | ☐ | ⛔ | verified absent from required path; removal gated on regression |
| HDF5→Parquet converter — Phase D | ☐ | ☐ | — | — | — | not started |
| Parquet archival + manifests — Phase E | ☐ | ☐ | — | — | — | not started |
| Analytical + contention benchmarks — Phase E | ☐ | ☐ | — | — | — | not started |
| CAPOE persistence interfaces — Phase E/§6 | ◐ | ☐ | — | — | — | schema tables defined (portfolio_snapshots/optimization_proposals on M10 schema); interfaces not ported |
| Crypto/multi-asset persistence port | ☐ | ☐ | — | — | — | M10 modules not yet ported to converged base |
| Alpaca 24/5 addendum (feed registry/session/overnight/BOATS/Stage-7 re-audit) | ☐ | ☐ | ⛔ | ☐ | ⛔ | to build on converged base; extend execution_eligibility.py |
| Real-time BOATS connectivity (G12) | ☐ | — | ⛔ | — | — | BLOCKED: needs observed real-time BOATS (external) |
| Credentialed acceptance runbook | ☐ | — | — | — | — | not started |

## Convergence checkpoint evidence
- Branch `integration/m10-persistence-on-account2`, converged `7e6ed88`, tag `m10-account2-persistence-converged-local`.
- Union regression: **1346 passed / 19 skipped / 0 failed**; persistence package ruff-clean.
- New grafted tests: journal_integrity (7), order_store (6), resources (6).
- 19 inherited skips = optional-dependency/environment guards (to be itemized in Phase E acceptance).

## CASPI milestone namespace (separate from foundational M10)
| CASPI item | IMPL | OFFLINE | Notes |
|---|---|---|---|
| CASPI.0 intelligence inventory | ✅ | ✅ | `reports/m10/caspi/caspi0_intelligence_inventory.md` |
| CASPI.3 Gaussian HMM baseline | ✅ | ✅ | `learning/regime_models/gaussian_hmm.py` (9 tests; log-space; causal filter/predict; Viterbi; persistence) |
| CASPI.5 Monte Carlo scenario engine | ✅ | ✅ | `cengine/caspi/monte_carlo.py` (6 tests; GBM+bootstrap; VaR/CVaR/MAE/MFE); complements existing portfolio VaR |
| CASPI §8 integrated analytical vertical slice (sentiment-connected) | ✅ | ✅ | `cengine/caspi/pipeline.py` (13 tests): market+sentiment→causal PIT feature assembly (sentiment join; revisions can't leak; missing-flagged-not-neutral; contradictory→latest-wins)→causal HMM→Monte Carlo→persist/reconstruct; reproducible + failure-isolation + zero-execution. Functional connectivity only (no economic claim). Gates advanced inference. |
| CASPI.1 unified intelligence contracts | ✅ | ✅ | `cengine/caspi/contracts.py` (14 contracts + meta + QuantityKind/Availability + point_in_time/no-future-leakage + HMM/MC adapters; 10 tests) |
| CASPI.2 MSIE integration | ◐ | ◐ | sentiment subtree integrated (additive, advisory/DORMANT, 72 tests green); remaining: trade.py re-wire + account-scoping + FeedManager subordination + persistence-worker routing |
| CASPI.3 advanced regime / Bayesian / Kalman / particle | ☐ | ☐ | HSMM/GMM-HMM/MS-reg + Bayesian engine + state-space — greenfield |
| CASPI.4 probabilistic ATPI | ◐ | ☐ | frozen M9 ATPI present (no edge); probabilistic extensions not started |
| CASPI.6 continuous CAPOE optimization | ◐ | ☐ | compute primitives exist; continuous stochastic engine + persistence interfaces not assembled |
| CASPI.7 scheduler · .8 acceleration · .9 research · .10 attribution · .11 execution integration | ☐ | ☐ | not started |

## Foundational M10 remaining (non-CASPI)
Schema-migration registry ✅ (`schema_migrations.py`); persistence worker ✅ (`worker.py`);
HDF5→Parquet converter ◐; Parquet archival+manifests ☐; CAPOE account-DB persistence interfaces ☐;
benchmark harness ☐; mocked 13-step init harness ☐; Stage-7 re-audit vs official Alpaca docs ☐.

## Operational-safety invariants preserved
Native C++ RiskEngine authority; centralized OrderManager; independent protective exits; JSONL
authoritative; DuckDB default-OFF/replica; no cross-account aggregation; no push/merge/cutover;
no modification of either locked source worktree; no brokerage orders. No CASPI model promoted;
no profitability/edge claimed; negative findings preserved.
