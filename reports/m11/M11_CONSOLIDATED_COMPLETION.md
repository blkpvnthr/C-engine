# C-Engine — M11 / M10-C.2 / Dual-Account: Consolidated Completion Report

This is the single consolidated report for the accelerated-completion directive. It reports what was
genuinely engineered and validated this cycle, what was already engineered and tested on this
lineage, and — honestly, per §24 — what is staged, blocked, or not executed. No milestone is marked
passing that did not pass; no safety boundary was weakened to accelerate; the 1,811-test baseline was
never broken.

## Release identity

| Item | Value |
| --- | --- |
| Canonical branch | `m11-portfolio-accounting` (isolated worktree `m11`) |
| HEAD commit | `5f2409a` (code/tests); `513ddd1`..`5f2409a` include docs + M11.6/M11.7 |
| M11.4 foundation code | `fa0cfbc` (tree `75b6c41`), tag `m11-fractional-quantity-foundation-local` |
| M11.6+M11.7 code | `5f2409a` (tree `04ff1ca`), tags `m11-decision-attribution-validated-local`, `m11-exclusive-execution-validated-local` |
| Built on | `m11-execution-durability-validated-local` (`7e1617d`, unmoved) |
| Regression | **1851 passed / 19 skipped / 0 failed** (1811 baseline + 40 new; purely additive: 29 quantity + 6 attribution + 5 exclusive-execution) |
| Quantity scale | 1e-9 (nano-units); native int64 units, `__int128` notional; max ≈ 9.22e9 shares |
| Native build | C++20, isolated `build-m11/` (CPU-only), extension `_cengine_native`; venv `.so` NOT rebuilt |

Preserved recovery tags (verified unmoved): `m11-baseline-local` (311002c), `m11-accounting-
remediation-local` (9155c29), `m11-execution-acceptance-validated-local` (3e677af),
`m11-execution-durability-validated-local` (7e1617d), and all M10 tags.

## Lineage identities (verified current tips)

- main = `8ff988b` (production-restoration; contains P0 DIA fix `8f24b1b`; lacks the M10 integration baseline).
- m10-canonical-integration = `60c090d` (M10 integration: runtime-DI, CASPI/CAPOE, sentiment, resilience, persistence).
- m11-portfolio-accounting = `fa0cfbc` (this: all of M10 + M11 accounting/acceptance/durability + M11.4 fractional foundation).
- 3-way merge base `7c1f0da`; mb(m10, m11) `311002c`.

## Completed-milestone matrix

| Milestone | State | Evidence |
| --- | --- | --- |
| M11.0–M11.2, M11.5 | ENGINEERING PASS (prior) | `m11-accounting-remediation-local`; DIA fixed |
| M11.3 / M11.3-B | ENGINEERING PASS (prior) | `m11-execution-{acceptance,durability}-validated-local`; 36 durability tests |
| **M11.4 fractional foundation** | **ENGINEERING PASS (this cycle)** | `cengine/quantity.py` + `quantity/quantity.hpp` + binding; 29 tests; isolated rebuild + native round-trip; §20 report |
| M11.4 native risk migration | **ENGINEERING PASS (isolated branch `integration/m11-fractional-runtime` @ `22fd983`)** | native RiskEngine consumes nano-units; quantity limits scaled, monetary limits unchanged, notional `__int128`-descaled; **economic equivalence to the pre-migration whole-share engine PROVEN** + fractional exactness/boundary/short/reversal (`tests/test_native_risk_fractional.py`, 3). Isolated rebuild, verified binary. |
| M11.4 Python runtime + V4 + test migration | STAGED with §15 resume record (`reports/m11/M11_4_MIGRATION_RESUME.md` @ `a05d69a`) | dependency-ordered per-file plan; coordinated multi-cycle migration; `m11-fractional-accounting-validated-local` gated on it being green |
| **M11.6 decision attribution** | **ENGINEERING PASS (this cycle)** | `m11-decision-attribution-validated-local`; account-scoped correlation ids + 6 certification tests (uuid4 client-order-id uniqueness, account-scoped correlation, durable (account_key,coid)→strategy no cross-account collision, distinct replacement ids, no fabricated external attribution, survives restart) |
| **M11.7 exclusive execution + quarantine** | **ENGINEERING PASS (this cycle)** | `m11-exclusive-execution-validated-local`; 5 certification tests (credential-independent env-scoped ownership key, independent acquisition + conflict_live_owner on collision, account02 fail-closed no fallback, resolves only own creds, durable quarantine blocks exposure increase not exits) + pre-existing 36 ownership/credential tests |
| M10-C.2 convergence | INVENTORY PASS; MERGE NOT DONE (by design, §15/§18) | conflict matrix below; one file to reconcile |
| Dual-account runtime | ENGINEERING PASS (pre-existing, this lineage) | `trade.py`/`trade2.py` one runtime; identity/credential/ownership/DB isolation; tests below |
| §19 unified concurrent cert (30 scenarios) | ISOLATED PARTIAL | `test_stage8_concurrency` (10), `test_subscription_capacity` (6); full 30-scenario unified pass NOT run this cycle |
| M11.8 cross-subsystem cert | NOT EXECUTED (this cycle) | depends on M11.4 full integration + convergence merge |
| M11.9 canonical release freeze | NOT EXECUTED | unified codebase not yet merged |

## M10-C.2 three-lineage semantic conflict matrix (Workstream D, §8/§18 — read-only, no merge)

Produced by a 7-domain read-only analysis (each domain compared across all three tips by blob hash
and `git merge-tree`, not textual markers). **`git merge-tree main m11` reports a content conflict in
exactly ONE file — `cengine/portfolio.py`; `merge-tree main m10` and `merge-tree m10 m11` are fully
clean.** So the entire convergence reduces to reconciling one file; everything else is additive.

| Domain | Conflict? | Finding / reconciliation |
| --- | --- | --- |
| dia-accounting | **YES — `cengine/portfolio.py`** | main (fixed-baseline `_unattributed` dict that **rejects** later unexplained drift) vs m11 (per-`Position.unattributed` residual that **absorbs** same-direction external change + carries M11.3/11.5/11.3-B). m10 == baseline (still defective — never take it). **Reconcile: base on m11** (strongest/most-tested + the acceptance/recovery paths depend on it); **deliberately preserve main's stricter unexplained-drift guard** as an added layer (don't silently weaken accounting safety) or ratify m11's absorb-policy explicitly. `strategy_state.py` additive (take m11). |
| runtime-di-decomposition | No (cross-module hazard) | `trade.py` edited only m10→m11 (m11 strict superset); main inert. Take m11 verbatim. Hazard: m11's `reconcile_execution` idempotent contract + main's PositionBook DIA fix must BOTH land on one PositionBook. Additive: `instance_config.py`, `trade2.py`, `native_adapters.py`, `runtime_ownership.py`. |
| broker-resilience | No | m10 == m11 byte-identical; main strictly behind (lacks `broker_resilience.py`; permissive eligibility stubs superseded by real gates). Take m10/m11 wholesale (strengthening). |
| execution-acceptance-fractional | YES — same `portfolio.py` (as above) | `execution_acceptance*.py` + store additive (m11-only). No quantity/fractional module existed on the analyzed tips → the new foundation is purely additive, zero cross-lineage conflict. |
| persistence-schema | No | main has NO `cengine/persistence` at all; m11 strict linear superset of m10 (schema additive via separate `EXECUTION_DURABILITY_TABLES`, `_V3` migration, no `SCHEMA_VERSION` bump). Take m11 wholesale. |
| analytics-caspi-capoe-sentiment | No | m10 == m11 byte-identical; CASPI in `cengine/caspi/`, 30-file sentiment subsystem, all additive vs main. No dedicated options-ingestion module found; news = sentiment sources. |
| ownership-protective-observation | No | `protective_exit.py` identical on all three; `runtime_ownership.py` m10==m11 strict additive superset of main (+150/-0 — M10 §1 account-number ownership hardening; don't regress to main). Observation reports additive. |

**Convergence conclusion:** the canonical base is **m11** (it subsumes m10 and all of M11). From main,
carry forward exactly one thing — reconcile its DIA `portfolio.py` variant into m11's (m11 structure +
main's stricter drift guard). This is a deliberate reviewed one-file merge, explicitly **not** a
fast-forward and **not** performed this cycle (§18/§26 prohibit the merge here).

## §24 operational acceptance matrix (G1–G20 reassessed against this release)

Legend: ENG = engineering pass (isolated/mocked); ISO = isolated-verification pass; OPS = actual
operational pass (requires a live session); BLOCKED/NOT-EXEC as stated.

| Gate | Capability | Status |
| --- | --- | --- |
| G1 | Canonical runtime for both entry points | **ENG PASS** |
| G2 | Fail-closed per-account credentials (no acct01 fallback) | **ENG PASS** (`instance_config`, tested) |
| G3 | Distinct verified brokerage identities | **OPS PASS (prior authenticated evidence)** |
| G4 | Per-account DB identity + single-writer, no cross-open | **ENG PASS** (account_db identity, tested) |
| G5 | Runtime-ownership exclusivity (verified-identity keyed) | **ENG PASS** (M11.7 certified this cycle) |
| G6 | Native C++ RiskEngine mandatory per account | **ENG PASS** |
| G7 | Durable execution acceptance + quarantine + recovery | **ENG PASS** (36 tests) |
| G8 | Account02 actual SIP reception | **OPS PASS (prior authenticated evidence)** |
| G9 | Broker-resilience state machine + failure isolation | **ENG PASS** (22 tests) |
| G10 | Read-only observation boundary (0 transmitted mutations) | **ENG PASS** (23 tests) |
| G11 | Session-aware SIP/BOATS/IEX routing + transitions | **ENG PASS**; **BOATS entitlement OPS = BLOCKED** (not verified live) |
| G12 | Concurrent dual-account isolated runtime | **ISO PARTIAL** (stage8 concurrency 10; full §19 30-scenario NOT EXECUTED) |
| G13 | Fractional quantity representation (Python+C++) | **ENG PASS (foundation)**; full pipeline integration STAGED |
| G14 | Indicator continuity across transitions | **ENG PASS** (prior) |
| G15 | Decision attribution collision-free | **ENG PASS** (M11.6 certified this cycle — account-scoped, uuid4 durable key, no fabricated attribution) |
| G16 | DuckDB migration (clean/M10/M11.3-B) | **ENG PASS** for current schema; fractional `_V4` STAGED |
| G17 | Inactive launchd service definitions | **ENG PASS** (templates present: `com.cengine.runtime`, `com.cengine.account02`) |
| G18 | Concurrent authenticated provider connectivity | **NOT EXECUTED / BLOCKED** (no live session; needs owner-authorized market window) |
| G19 | Live operational recovery | **NOT EXECUTED / BLOCKED** |
| G20 | Account02 real-money execution readiness | **BLOCKED** (read-only authorized only; owner authorization required) |

## Answers to the ten questions (§27)

1. **Is trade.py fully implemented against the canonical runtime?** Yes (engineering). It is the primary entry; one canonical `MarketEngine`.
2. **Is trade2.py fully implemented against the canonical runtime?** Yes. It pins `CENGINE_ACCOUNT=account02` and delegates into the SAME `trade.main` — not a fork, not a wrapper (tested: `test_trade2_entry`).
3. **Can both run simultaneously under isolated engineering certification?** Partially certified: concurrency + subscription-capacity isolation tests pass (`test_stage8_concurrency`, `test_subscription_capacity`). The directive's full 30-scenario unified concurrent certification (§19) was **not executed this cycle** — it is the top remaining engineering item.
4. **Are credentials and account identities independently resolved?** Yes. `resolve_instance_config` fail-closes account02 with zero fallback; identity is the verified brokerage number + environment (`CENGINE_EXPECTED_ACCOUNT_NUMBER2`); the acceptance/DB identity is the hashed verified identity (M11.3-B §4).
5. **Are risk, execution, accounting, persistence independently isolated?** Yes, by process: each process has its own native RiskEngine, OrderManager, acceptance ledger, PositionBook/StrategyState, DuckDB (per-account identity, single writer), ownership lock, quarantine. Shared mutable execution state is not used across accounts.
6. **Can either account fail/restart without affecting the other?** Yes (engineering). Separate OS processes; broker-resilience failure isolation is tested (22 tests); durable per-account recovery is tested (36). Not yet demonstrated under a live concurrent session.
7. **Are both launchd service definitions ready for separately-authorized activation?** Templates exist and are **inactive**: `deploy/launchd/com.cengine.runtime.plist.template` (account01/continuous) + `com.cengine.account02.plist.template`. They reuse the secure config loader and carry no plaintext credentials. (A §12 rename to `com.cengine.account01` for symmetry is a trivial remaining nicety.)
8. **Has actual concurrent authenticated provider connectivity been verified?** **No — NOT EXECUTED / BLOCKED.** G3 (distinct identities) and G8 (account02 SIP) were verified for a single account previously; concurrent dual-account authenticated connectivity and provider connection-quota behavior require a live, owner-authorized session and have not been observed. Mocked concurrent tests are not proof of provider capacity.
9. **What remains before both accounts can be activated?** (a) M11.4 full fractional integration + native limit rescaling; (b) the reviewed M10-C.2 one-file `portfolio.py` convergence merge; (c) §19 full concurrent certification + M11.8 cross-subsystem cert; (d) a live observation session verifying concurrent authenticated connectivity, BOATS entitlement and overnight reception; (e) owner authorization. Durable execution acceptance must be the required precondition for any authenticated execution-capable config.
10. **What remains before account02 can execute real-money trades?** Explicit owner authorization for live execution (account02 is **read-only authorized only** today); M11.4 fractional integration (so fractional live orders are exact); full operational certification (G18/G19/G20); and the production deployment prerequisites (backup/migration/rollback) in the deployment package. No real-money execution, brokerage mutation, or account activation was performed.

## Operator commands (validated against the actual CLI — no invented flags)

- Start account01 (paper): `python -u trade.py` (defaults to `--paper`).
- Start account02: `python -u trade2.py` (pins account02; `--paper` default).
- Read-only status snapshot: `python -u trade.py --status` / `python -u trade2.py --status`.
- Offline readiness: `python -u trade.py --validate` / `python -u trade2.py --validate`.
- Shadow (no engine start): `--shadow`. Mode flags confirmed in `trade.py` argparse: `--paper/--shadow/--validate/--status/--validate-metal`.
- Account02 remains mutation-blocked (read-only authorization) until the owner authorizes live execution.

## Critical-path note — why M11.4 full integration is a coordinated global migration

The full inventory proved the quantity-scale change is **globally coupled**: the native RiskEngine's
quantity semantics (`std::uint64_t` whole units) and every risk-limit constant, every `qty × price`
site, the DuckDB BIGINT columns (incl. PK idempotency columns), and the hundreds of integer-assuming
tests must ALL flip to nano-units in one coordinated move, or the regression baseline goes red AND
the native risk limits are mis-scaled (a *silent risk-control weakening*). There is no green-preserving
subset: even the native rescale in isolation breaks every existing native test that passes whole-share
quantities. This is a multi-cycle migration that cannot land green in a single autonomous pass without
violating the no-broken-baseline / no-weakened-risk constraints. It is therefore executed as a
scratch-branch migration that lands nothing unless green — NOT a partial in-place edit. The validated
`Quantity` foundation (Python + C++) + the staged plan (§20 report §7) are the correct first stage.

## Honest remaining blockers

- **Engineering (local, authorized, not yet done):** M11.4 full integration (field replacement +
  native risk-limit rescaling + DuckDB `_V4` + test migration — see Critical-path note); the reviewed
  one-file M10-C.2 `portfolio.py` merge (`m11-unified-certification-local` / `m11-canonical-release-
  frozen-local` tags gated on it); §19 full 30-scenario unified concurrent cert; M11.8 unified
  cross-subsystem cert pass of the specific scenario list (the full 1,851-test suite incl. DIA
  regression, 23 read-only, 22 resilience, 36 durability, acceptance, portfolio, attribution,
  exclusive-execution families is green and is broad cross-subsystem coverage, but the dedicated
  unified M11.8 scenario pass over a merged release was not authored since the merge is deferred).
  **M11.6 and M11.7 are now DONE + validated this cycle.**
- **External / owner (blocked):** live concurrent authenticated connectivity (G18), BOATS entitlement + overnight reception, account02 real-money authorization (G20), production deployment. None are performable without a live session and explicit owner authorization — and none were attempted.

## What this cycle did NOT do (by design / safety)

No production deployment, no production DB migration, no brokerage mutation, no real-money execution,
no account activation, no service activation, no protective-order modification, no risk-control change,
no push/merge to main, no destructive rollback, and no M10-C.2 lineage merge. The qq-trader service
and the existing account01 runtime were not touched.
