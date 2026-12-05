# Handoff — M11.4 fractional-quantity FOUNDATION + M10-C.2 convergence matrix (this cycle)

**Status: M11.4 FOUNDATION done + validated; full M11.4 integration + M11.6/7/8/9 + M10-C.2 merge
+ OPS gates remain. The accelerated-completion directive was executed as far as is SAFELY completable
in one cycle without breaking the 1811 baseline or weakening risk controls; the rest is honestly
scoped below and in reports/m11/M11_CONSOLIDATED_COMPLETION.md.**

Branch `m11-portfolio-accounting` (isolated worktree `m11`). HEAD `513ddd1` (docs). Code checkpoint
tag `m11-fractional-quantity-foundation-local` @ `fa0cfbc` (tree 75b6c41), built on
`m11-execution-durability-validated-local` @ `7e1617d` (UNMOVED). All prior M10/M11 tags preserved.
Full regression **1840 passed / 19 skipped / 0 failed** (1811 baseline + 29 new, purely additive).

## Done + validated this cycle
- **M11.4 canonical fixed-point Quantity (FOUNDATION)**, Python + native C++, isolated rebuild,
  Python↔C++ round-trip. Scale = **1e-9 nano-units (9 dp)** from authoritative Alpaca docs (fractional
  equity + crypto both 9 dp max; qty truncated toward zero; wire = decimal string).
  - `cengine/quantity.py`: int64 units, INT64_MIN excluded (neg/abs always safe), exact Decimal
    `parse` (rejects >9dp as UnsupportedQuantityPrecision + rejects binary float), checked arithmetic
    (QuantityOverflow), separate `quantize()` for order sizing (truncate toward zero, matches venue),
    `notional_ticks` via Python bigint round-half-up, int-compatible comparisons.
  - `quantity/quantity.hpp`: `trading::Quantity` native mirror (int64 units, `__int128` notional +
    checked `narrow()`); bound in `bindings/python_bindings.cpp` (QuantityError→ValueError).
  - Isolated build: `cmake -S . -B build-m11 -DCENGINE_COMPILE_METAL=OFF -DCENGINE_BUILD_PYTHON=ON
    -DPython_EXECUTABLE=.venv/bin/python -Dpybind11_DIR=$(.venv/bin/python -m pybind11 --cmakedir)
    && cmake --build build-m11 --target _cengine_native`. `build*/` gitignored; **venv .so NOT
    rebuilt** (installing the binding needs a native rebuild).
  - §8 STALE-BINARY HAZARD (real): the editable skbuild meta_path finder shadows sys.path for the
    top-level `_cengine_native`, so a naive import loads the STALE venv .so. `tests/test_quantity_
    native.py` loads the isolated `build-m11` .so in a CLEAN SUBPROCESS by explicit path and asserts
    `__file__` is that build. 29 tests (28 numerical/overflow/property seed=20261204 + 1 round-trip
    over 10k seeded cases).
  - Report: `reports/m11/M11_FRACTIONAL_QUANTITY_ACCOUNTING.md` (provider evidence, inventory,
    capacity analysis, interface contract, and the STAGED migration plan §7).
- **M10-C.2 convergence conflict matrix** (Workstream D, read-only, NO merge): 7-domain blob-hash +
  `git merge-tree` analysis. DECISIVE: the ONLY content conflict between main(8ff988b) and m11 across
  the whole tree is `cengine/portfolio.py` (parallel DIA fix); merge-tree main+m10 and m10+m11 CLEAN.
  m11 is the canonical SUPERSET base; m10's portfolio.py == baseline (still defective — never take).
  Reconcile = base on m11 + PRESERVE main's stricter fixed-baseline unexplained-drift guard (main
  rejects later unexplained unattributed drift; m11 absorbs it as residual) — deliberate ONE-FILE
  reviewed merge, NOT fast-forward. Report: `reports/m11/M11_CONSOLIDATED_COMPLETION.md`.

## Already engineered + tested on this lineage (M10/M11.3-B — NOT re-done)
Dual-account: `trade.py`/`trade2.py` share ONE canonical `trade.main` (trade2 pins
CENGINE_ACCOUNT=account02); per-account fail-closed credentials + verified identity
(CENGINE_EXPECTED_ACCOUNT_NUMBER2) + runtime-ownership exclusivity + per-account DuckDB identity +
durable quarantine. Tests: 22 broker-resilience, 23 read-only-observation-boundary, 10 concurrency
(test_stage8_concurrency), 6 subscription-capacity, account02 service template. launchd templates
`deploy/launchd/com.cengine.{runtime,account02}.plist.template` (inactive). Decision-attribution
foundation: `decision_events.py` decision_id/correlation_id.

## STAGED / NOT done (honest)
- **M11.4 full integration** (high blast radius — reports §7): int→Quantity across ~40 Python fields
  + **native RiskEngine limit rescaling in LOCKSTEP** (the dangerous step — mis-scaling silently
  weakens risk controls; gate behind a dedicated fractional-limit TDD pass) + DuckDB `_V4` data
  migration of PK cols (execution_acceptances/execution_projection_state cumulative_accepted) +
  SCHEMA_VERSION bump (ambiguity tripwire) + ~hundreds-of-tests migration + fractional crash recovery.
- **M11.6** collision-free attribution cert; **M11.7** dedicated exclusive-execution cert (components
  exist); **§19** full 30-scenario unified concurrent cert; **M11.8** cross-subsystem cert; **M11.9**
  unified release freeze; the **reviewed one-file M10-C.2 portfolio.py merge** (prohibited this cycle).
- **OPS / live (BLOCKED, owner-gated):** G18 concurrent authenticated provider connectivity, BOATS
  entitlement + overnight reception, G20 account02 real-money (read-only authorized ONLY), production
  deploy/DB-migration. None attempted. Do NOT create the m11-{fractional-accounting,decision-
  attribution,exclusive-execution,dual-account-runtime,unified-certification,canonical-release-frozen}
  -validated-local tags until their actual acceptance requirements pass.

## Boundaries honored
No production deploy/DB-migration, no brokerage mutation, no real-money, no account/service
activation, no protective-order change, no risk weakening, no lineage merge, no push/merge to main,
no destructive rollback. qq-trader + account01 runtime untouched.
