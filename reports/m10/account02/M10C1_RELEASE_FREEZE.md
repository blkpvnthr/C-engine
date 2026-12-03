# M10-C.1 — Canonical Release Freeze

**Frozen canonical engineering release candidate.** account02 runtime (session-aware feed
orchestration + indicator continuity + G11/G14 runtime closure) ∪ reconciled DuckDB-persistence +
CASPI/sentiment/crypto-multi-asset integration lineage, synchronized to the latest integration tip,
adversarially safety-audited and hardened. **Engineering acceptance only — NOT operational
deployment.** Nothing pushed/merged to main; account01 byte-identical.

## 1. Identity (§8)
- **Frozen HEAD:** see the release-freeze commit (this doc's commit) — code synchronized at
  **`d635cf6ada7c6d736b7e217eac823149354b044d`** (tree `2a0e299093b2705ee97c1a59ce524018ee77e0a6`).
- **Freeze tag:** `m10-canonical-release-frozen-local` (created after all validation passed).
- **Preserved (unmoved):** `m10-canonical-integration-local` (`4acf157`),
  `m10-canonical-presync-local` (`4acf157`), and every M10 account02 tag
  (`...engineering` 6c6372c, `...engineering-complete-local` 50b70bd,
  `...indicator-hardened-local` 0d8296e, `...runtime-closed-local` 5c7e1d7).

### Merge history
```
d635cf6  M10-C.1 sync (parents 4acf157 + 5b1cd4f)      <- integration tip 5b1cd4f (CASPI §2 refinement)
4acf157  M10-C safety hardening (audit findings)
f37b8db  M10-C canonical convergence (parents 2c09175 + 5c7e1d7)
  2c09175 ... integration lineage (DuckDB persistence + CASPI)
  5c7e1d7 ... account02 lineage (runtime-loop closed)
6c6372c  merge-base
```
- **Source branch tips:** account02 `5c7e1d7`; integration `5b1cd4f` (verified latest tip at sync).
- **Merge-base:** `6c6372c`.

## 2. Remaining integration commits incorporated (§4)
One commit since the convergence base `2c09175`: **`5b1cd4f` — "CASPI §2 refinement: revisions vs
independent contradictions (TDD)"**. Scope: `cengine/caspi/contracts.py` (+3),
`cengine/caspi/pipeline.py` (+99/−37), `tests/test_caspi_pipeline.py` (+3 tests). CASPI-analytical
only; touches no runtime/order/eligibility/persistence-writer/feed file.

## 3. Conflict-resolution decisions (§4)
**Zero merge conflicts** at every stage — the account02 runtime lineage and the integration
persistence/CASPI lineage changed strictly disjoint files, so no `ours/theirs` resolution was ever
applied and no cherry-pick was used. The semantic risk (account02 `trade.py` wiring vs integration's
reconciled persistence modules) was verified by running the full suite, not by blind resolution. No
third persistence implementation and no duplicate composition root introduced.

## 4. Preserved safety invariants (§5) — confirmed on the frozen tree
Single authoritative DuckDB writer per account (`TradingDatabase.open` + `DuckDBJournalSink` once in
`trade.py`); account-scoped DB identity; independent credentials + brokerage ownership; per-process
native RiskEngine; canonical order-lifecycle recovery; **CASPI advisory-only** (grep-confirmed: not
in `trade.py`/`execution_eligibility`/`order_manager`); clock-driven feed transitions; feed-specific
indicator reconstruction; account-neutral provenance; non-execution-grade data rejection; protective
monitoring through transitions; account01 backward compatibility. **Three M10-C hardening mechanisms
preserved:** (1) failed reseed cannot mark reconstruction complete (`_feed_indicators_ready`
fail-closed); (2) non-execution-grade feed blocks elective entries (session-aware eligibility
extra-check); (3) `_on_feed_suspended` drains buffered pre-transition observations.

## 5. Adversarial runtime verification (§6)
The 10 §6 async-delivery scenarios are covered by the existing passing suites (the CASPI-only sync
does not alter the runtime path):

| §6 scenario | Covering test |
|---|---|
| Old-feed obs queued before a transition | `test_m10c_convergence_hardening::test_suspend_drains_buffered_events` |
| Old-feed callbacks after connection replacement | `test_marketengine_run_loop_integration::test_old_connection_cannot_publish_after_replacement` |
| Observations queued during reseeding | suspend queue-drain (hardening) |
| Target-feed obs during VERIFYING | `..run_loop..::test_fresh_observations_restore_eligibility` |
| Feed replacement under persistence backpressure | audit SAFE + `test_persistence_backpressure` |
| Provenance after a feed change | `..run_loop..::test_provenance_survives_ingestion_and_persistence` (+ manual sync-path proof) |
| Repeated transitions | `test_marketengine_feed_transition_runtime::test_full_cycle_reseeds_each_leg` |
| Failed reseed then recovery | `test_m10c..::test_feed_indicators_ready_fail_closed_on_reseed_failure` + `..run_loop..::test_interrupted_transition_recovers_safely` |
| Concurrent account runtimes | `..run_loop..::test_concurrent_account_runtimes_isolated` |
| Protective monitoring in all transition states | `..run_loop..::test_protective_monitoring_available_through_transition` |

Provenance reflects the originating feed/generation (synchronous per-event capture at ingestion, no
`await` before the bronze-row build). Queue drain discards only strategy-evaluation market events —
it does NOT touch brokerage reconciliation, order-lifecycle or protective-exit tasks (those run on
independent tasks, confirmed SAFE by the audit's recovery/protective dimension).

## 6. Regression (§7)
**Combined: 1710 passed / 19 skipped / 0 failed** (full suite, ~46s). Ruff clean (only the 4
pre-existing ATPI `E501`s in `trade.py`, commit `83688a6d`). Credential/artifact scan clean (dummy
`PKTEST`/`sTEST` only). Clean-install test present (`tests/multi_account/test_clean_install.py`).

### Test-count ledger
| Lineage/source | Tests | Notes |
|---|---|---|
| Shared baseline @ `6c6372c` | ~1428 | common ancestor |
| account02 runtime/indicator | 69 | 17 run()-loop + 20 feed-transition-runtime + 4 g11-wiring + indicator/atr/vwap/orchestrator |
| integration persistence/CASPI/sentiment/crypto | 209 | CASPI 45 (was 42 + **3 from `5b1cd4f`**) · sentiment 63 · persistence/crypto/multi-asset/sessions 101 |
| M10-C hardening | 4 | fail-closed readiness, feed-quality gate, suspend drain |
| **Combined frozen** | **1710 passed / 19 skipped** | 17 run-loop + M10-F indicator tests preserved |

**Change from prior freeze (1707 → 1710):** +3, all from `test_caspi_pipeline.py` via `5b1cd4f`.
No duplicate, replaced or removed tests. **19 skips** (unchanged) = 7 `test_universe_to_execution`
(no membership cache → `tools/build_membership.py`) + 2 `test_optimization_exits` (no genuine 1m
lakehouse bars) + 1 `test_certification_spine` (no populated lakehouse) + 9 ATPI
(`tests/atpi/*`, no local `market_bars` corpus) — all data-absent self-skips; each requires a local
lakehouse corpus / membership cache absent from the worktree. None are functional failures.

## 7. Environment / build (§8)
- Python 3.11.8 · DuckDB 2.0.1 · NumPy 2.4.6.
- Native: `_cengine_native` (pybind11 ≥2.12, scikit-build-core ≥0.10, CMake ≥3.24); optional Metal
  (`pyobjc-framework-Metal ≥10.3`, Darwin). Extension present + importable.
- DB schema: `trading-1.0.0` (`cengine/persistence/schema.py`); migration registry
  `schema-migrations-1.0.0`. On-disk/runtime schema-version mismatch fails closed (`trading_db.py`).
- Runtime config defaults (account01 byte-identical): `CENGINE_SESSION_AWARE_FEED=0`,
  `CENGINE_DUCKDB_PERSISTENCE` off for account01, feed default IEX (execution-grade), overnight
  execution off, `CENGINE_RUNTIME_OWNERSHIP=1`.

## 8. G1–G20 acceptance matrix (§8)
Unchanged from `reports/m10/account02/ACCEPTANCE_REPORT.md` (carried into this tree) — the sync adds
only CASPI analytical tests and regresses no gate:
- **PASS:** G1, G2, G4, G5, G6, G16, G17, G18, G20.
- **Engineering-PASS / operator-gated operational sub-req:** G3, G7, G8, G9, G10, G11, G13, G14, G15,
  G19.
- **BLOCKED:** **G12** (actual real-time BOATS ingestion — not observed; remains blocked).

## 9. Remaining authorization / operational blockers (§10)
Adopting this frozen candidate onto `integration/m10-persistence-on-account2` (operator re-merge —
its ref may advance again); real-time BOATS + SIP entitlements/connectivity (G12/G8/G9); read-only
`/v2/account` distinctness; account01→DuckDB production cutover; service activation; overnight orders;
live endpoint; push/merge to main; subscription purchase. Operational steps are staged in
`M10O_OPERATIONAL_VERIFICATION_PACKAGE.md`.
