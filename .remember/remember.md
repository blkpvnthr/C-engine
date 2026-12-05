# Handoff — M11 status (M11.4 native migration done; Python/V4/tests staged)

## Branches / worktrees
- **Baseline / canonical:** `m11-portfolio-accounting` @ `94a3b07` (worktree `.claude/worktrees/m11`).
  Full regression **1851 passed / 19 skipped / 0 failed**. All reports under `reports/m11/`.
- **Fractional migration (isolated):** `integration/m11-fractional-runtime` @ `a05d69a`
  (worktree `.claude/worktrees/m11-fractional`, branched from `5e28ea0`).
- `main` untouched. qq-trader + account01 runtime untouched.

## Recovery tags (all unmoved)
`m11-baseline-local` 311002c · `m11-accounting-remediation-local` 9155c29 ·
`m11-execution-acceptance-validated-local` 3e677af · `m11-execution-durability-validated-local` 7e1617d ·
`m11-fractional-quantity-foundation-local` fa0cfbc · `m11-decision-attribution-validated-local` 5f2409a ·
`m11-exclusive-execution-validated-local` 5f2409a.

## Completed + validated
- M11.0–M11.3/M11.3-B, M11.5 (prior). **M11.6** (account-scoped collision-free attribution) + **M11.7**
  (exclusive execution + quarantine cert) — tags above, 1851 tests.
- **M11.4 FOUNDATION:** canonical `Quantity` (Python `cengine/quantity.py` + C++ `quantity/quantity.hpp`
  + binding), scale 1e-9 nano-units/9dp, isolated rebuild + native round-trip (29 tests).
- **M11.4 NATIVE RISK MIGRATION (this cycle, on integration/m11-fractional-runtime @22fd983):** native
  RiskEngine consumes nano-units. `risk/risk_engine.cpp`: `scale_quantity_limit_u64/i64` (whole-share
  limits→nano, clamped); `safe_notional` forms qty*price in `__int128` + round-half-up descale by 1e9;
  `validate_order_limits`/`validate_open_order_limits` scale quantity limits (monetary tick limits
  UNCHANGED); `safe_project_position` unchanged. **Economic equivalence PROVEN** vs the pre-migration
  venv binary (`tests/test_native_risk_fractional.py`, 3 tests: identical accept/reject/reason/notional,
  projected×1e9; + fractional exactness/boundary/short/reversal). Isolated build `build-m11f`, loaded by
  explicit path in a clean subprocess (§8). `evaluate()` live path migrated; `evaluate_amendment`
  (unbound) deferred.

## REMAINING M11.4 (coordinated multi-cycle migration — exact plan in
## reports/m11/M11_4_MIGRATION_RESUME.md on the integration branch)
Resume in worktree `.claude/worktrees/m11-fractional` on `integration/m11-fractional-runtime`:
- **§6 Python runtime:** int→Quantity across `cengine/execution.py` (Alpaca parse/serialize — the
  critical fractional-fill gate), `order_manager.py`, `cengine/execution_acceptance.py`,
  `cengine/portfolio.py`, `cengine/strategy_state.py`, `native_adapters.py` (pass `.units`),
  `cengine/persistence/execution_acceptance_store.py`, sizing policies, `protective_exit.py`,
  metrics/portfolio_state. Use int-compatible Quantity (coerce in `__post_init__`, `__eq__`/`__lt__`
  with int-as-shares) to minimize test churn. Never pass an authoritative broker qty through binary float.
- **§7 DuckDB `_V4`:** ×1e9 the quantity BIGINT cols incl. PK cols
  (`execution_acceptances.cumulative_accepted` lockstep with `execution_projection_state`); bump
  `SCHEMA_VERSION`→`trading-1.1.0` (ambiguity tripwire); isolated DBs only.
- **§8 test migration:** ~hundreds of int-assuming tests; preserve every economic assertion; re-run
  29 foundation + 36 durability + 6 attribution + 5 exclusive + 23 read-only + 22 resilience + DIA.
- Only when all green + equivalence holds → create `m11-fractional-accounting-validated-local`
  (do NOT substitute the foundation tag).

## Also remaining
M10-C.2 one-file `portfolio.py` reviewed merge (matrix in M11_CONSOLIDATED_COMPLETION.md: only
portfolio.py conflicts main-vs-m11; m11 is canonical superset base; reconcile m11 + main's stricter
drift guard); §11 dual-account 30-scenario concurrent cert (`m11-dual-account-runtime-validated-local`);
M11.8 unified cert (`m11-unified-certification-local`); M11.9 freeze (`m11-canonical-release-frozen-local`)
— all gated; NOT created. §12 launchd templates exist (`com.cengine.runtime` + `com.cengine.account02`,
inactive). OPS/live gates BLOCKED (G18 concurrent authenticated connectivity, BOATS, G20 account02
real-money = read-only authorized only).

## Boundaries honored
Isolated worktree only; baseline branch + recovery tags + production + main untouched; no brokerage
mutation, no real-money, no account/service activation, no DB production migration, no push/merge to main.
