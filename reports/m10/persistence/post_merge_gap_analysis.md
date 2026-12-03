# Post-Merge Gap Analysis — Integration Branch vs Full Directive Scope

**Branch:** `integration/m10-persistence-on-account2` (sole canonical lineage).
**Checkpoints:** `m10-account2-persistence-converged-local` → account2 merge (`26a6928`) →
`m10-integration-reconciled-local` (`ffb7a05`) → crypto port (`e68a0cb`) → persistence worker.
**Regression:** 1517 passed / 19 skipped / 0 failed. Evidence-based (grep/ls verified).

## Key reality: account2 had already implemented most of M10-C/D/E/24-5
Merging account2 (`e3d23e1`→`6c6372c`) brought: `feed_registry`, `feed_transition`,
`overnight`, `subscription_capacity`, `trade_aggregation` (BOATS), `historical_backfill`,
`market_provenance`, `session_feed`, Stage-7 `execution_eligibility`, `emergency_controls`,
`hdf5_validation`, `persistence/migration` (Mongo→DuckDB), `persistence/order_recovery`,
Stage-8 concurrency/fault-injection, §14 clean-install, §15 acceptance report. So most of the
24/5 + legacy + recovery scope is **already DONE** and must not be re-implemented (§9).

## Status by directive milestone
| Milestone | Status | Evidence / gap |
|---|---|---|
| Convergence (identity + persistence consolidation) | ✅ DONE | account2 identity authoritative; one canonical journal sink + recovery store; grafts folded; dedup'd |
| M10-C schema migration registry (versioned transactional migrations + checksums) | ◐ PARTIAL | account2 has version-stamp + fail-closed + Mongo-data migration; a schema-*version* migration registry (evolving the 14 tables) is **not** present — GAP |
| M10-C persistence worker (queue/backpressure/graceful) | ✅ DONE | `cengine/persistence/worker.py` (this session) |
| M10-C resource governance | ✅ DONE | `resources.py` wired into `TradingDatabase.open` |
| M10-C single-writer ownership | ✅ DONE | `TradingDatabase` + `RuntimeOwnershipGuard` |
| M10-D crypto/multi-asset integration | ✅ DONE | ported `cengine/m10/*`, `market_data/crypto_*`, `multi_asset.py` |
| M10-D MongoDB decommission verification | ✅ DONE | `mongodb_decommission_verification.md` + `migration.py` |
| M10-D HDF5→Parquet converter | ◐ PARTIAL | `hdf5_validation.py` (validation) present; a restartable HDF5→Parquet **converter** with manifests/reconciliation — verify/complete — GAP |
| M10-E Parquet archival + manifests + reconstruction | ☐ GAP | not present (only research `m10/snapshot.py`) |
| M10-E analytical + concurrent benchmarks | ◐ PARTIAL | Stage-8 concurrency results present; formal benchmark harness w/ latency distributions — GAP |
| M10-E CAPOE persistence interfaces | ◐ PARTIAL | portfolio compute exists (`portfolio_optimizer/state/capital_reservation`); account-DB CAPOE persistence tables/interfaces (portfolio_snapshots/optimization_proposals + PIT) — GAP |
| M10-24/5 (feed registry/session/overnight/BOATS/Stage-7 re-audit) | ✅ MOSTLY DONE (account2) | re-audit vs official Alpaca docs + feed-registry metadata refresh — verify |
| M10-24/5 crypto continuous ingestion | ✅ DONE | crypto modules ported |
| M10-INIT mocked 13-step init harness (trade.py + trade2.py) | ☐ GAP | not present as an explicit harness |
| **CASPI — MSIE (sentiment/news/options NLP)** | ☐ GAP (greenfield) | absent on this branch (a sentiment engine exists on `feature/sentiment-intelligence-regime-engine`, not here) |
| **CASPI — SIRIE (HMM/HSMM/Bayesian/Kalman/particle/prob-ATPI/Monte-Carlo)** | ☐ GAP (greenfield) | absent on this branch |
| **CASPI — CAPOE optimization (max-Sharpe/stochastic/opportunity-cost/rebalancing)** | ◐ PARTIAL | compute primitives exist; the continuous stochastic optimization engine + persistence not assembled here |
| CASPI research validation (walk-forward/ablation/calibration/…) | ☐ GAP | pending CASPI implementation; preserve prior negative findings |

## Genuine remaining work (non-duplicative), in dependency order
1. Schema-migration registry (wrap account2 `TABLES`; add `runtime_audit_conflicts` as a v2 migration).
2. HDF5→Parquet converter completion + reconciliation manifest.
3. Parquet archival + versioned manifests + reconstruction validation (M10-E).
4. CAPOE account-DB persistence interfaces + PIT (M10-E / §6).
5. Analytical + concurrent-contention benchmark harness (actual latency distributions).
6. Mocked 13-step runtime-init harness (both entrypoints, failure injection).
7. Stage-7 overnight-execution-gate re-audit vs official Alpaca 24/5 docs (feed registry metadata).
8. **CASPI program (large, mostly greenfield):** MSIE → SIRIE → probabilistic ATPI → Monte-Carlo → continuous CAPOE optimization → research validation. Multi-session effort.

## Honesty / integrity
No CASPI intelligence is fabricated. Crypto/overnight remain intelligence-only (never
GENUINE_LIVE; no profitability claim; no crypto/options execution). JSONL authoritative;
DuckDB replica (not promoted). All gated actions (push/merge-to-main/cutover/prod-migration/
authenticated verification/subscriptions) remain unauthorized and untouched. Both locked source
worktrees unmodified.
