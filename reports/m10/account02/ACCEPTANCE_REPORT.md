# M10 account02 — Consolidated Engineering Acceptance Report (interim)

**Scope:** second independently-governed C-Engine instance (`trade2.py`/account02) on one
canonical codebase + session-aware SIP/BOATS/IEX market data + DuckDB-canonical
persistence. **Honest status: substantial engineering delivered and fully green; NOT yet
full engineering completion** — the remaining independently-executable tranche is itemized
in §7. This is an *engineering* report; it is **not** operational acceptance (§8).

**Branch:** `worktree-account2` · **Base:** `7c1f0da` (tag `m10-acct02-baseline`) ·
**Pre-market-data checkpoint:** `e3d23e1` (tag `m10-pre-marketdata`).
**Regression (latest):** `1363 passed / 19 skipped / 0 failed`, ruff clean on all changed
files (only 4 pre-existing ATPI `E501`s remain, unrelated). Nothing pushed/merged; live
PIDs 17177 (account01) + 48850 (qq-trader) untouched; account01 byte-for-byte preserved.

Provider docs incorporated (retrieved 2026-12-02): Alpaca 24/5 trading, real-time stock
pricing data, streaming market data.

---

## 1. Commit ledger (this effort)
| Commit | Deliverable |
|---|---|
| `c0f04bd` | M10.1/M10.2 — 11 baseline/architecture/matrix docs |
| `b5c2dcf` | Stage 1 — credential isolation (`InstanceConfig`, fail-closed, explicit injection) |
| `7ee491f` | Stage 4 — functional `trade2.py` |
| `7b94f15` | Stage 2 — brokerage identity + account-number ownership (closes T3) |
| `dfa3fac` | §2 — credential-leakage audit + negative tests |
| `9976caa` | DuckDB A — account-DB identity (cherry-picked `a090c7d`) |
| `b00a112` | DuckDB B — 14-table schema + `TradingDatabase` + journal sink |
| `544f7e2` | §4 — account-namespaced generated-artifact ignores |
| `8d6a583` | DuckDB C — wired into runtime (additive; account01 off) |
| `39272f7` | Stage 6a — session→feed policy + classifier + controller |
| `e3d23e1` | Stage 7 — overnight + composable eligibility gates |
| `a38ebcc` | Addendum §A/§B — feed registry + policy update + persistence-overlap reconciliation |
| `6d66bcc` | Stage 6c — deterministic BOATS trade→bar aggregation |
| `4bd5f21` | Stage 6e — account-neutral market-data provenance contract |
| `df8566d` | Stage 9 — inert `com.cengine.account02` service + management scripts |

## 2. Recovery checkpoint manifest
- `m10-acct02-baseline` → `7c1f0da` (pre-implementation, on origin/main).
- `m10-pre-marketdata` → `e3d23e1` (pre-market-data-integration).
- All commits above recoverable on `worktree-account2`. Rollback: `git reset --hard <tag>`.

## 3. Reconciliation note (critical)
A parallel DuckDB persistence line exists on sibling branch `worktree-M10`
(`DuckDBJournalStore`/`runtime_identity`/`order_store`) overlapping this branch's Phase
B/C with a hard file conflict on `cengine/persistence/duckdb_journal.py` + the trade.py
wiring. Documented with a convergence plan in `persistence_overlap_and_integration.md`.
**Final unification is operator-owned at main-merge** — not blindly cherry-picked here.

---

## 4. G1–G20 gate classification (reassessed against the integrated system)
Partial gates itemize the completed vs. incomplete requirements (no unconditional PASS).

| Gate | Class | Evidence / remaining |
|---|---|---|
| G1 primary unaffected | **PASS** | account01 legacy paths/behavior byte-identical; live PIDs untouched; regression green |
| G2 functional trade2.py | **PASS** | `7ee491f`; pins account02; delegates to shared runtime; 4 tests |
| G3 distinct account identities | **PARTIAL** | DONE: `account_number` capture, distinctness/expected-pin gate, fail-closed, ownership keyed on account#. INCOMPLETE: live `/v2/account` verification — **operator-gated (§15)** |
| G4 exclusive secondary creds | **PASS** | S1 + 5 negative leakage tests; no primary fallback anywhere in the runtime |
| G5 independent RiskEngine ctx | **PASS** | two-process model; native engine already per-instance (verified) |
| G6 independent portfolio/exec state | **PASS** | per-process STATE/OrderManager + namespacing |
| G7 independent persistence/recovery | **PARTIAL** | DONE: per-account DuckDB identity+schema+sink, namespacing. INCOMPLETE: order-lifecycle recovery projection, restart reconcile, integrity-validation command, migration utility (Stage 5 remainder) |
| G8 SIP integration | **PARTIAL** | DONE: feed registry + session policy + selection. INCOMPLETE: live stream feed-swap wiring (6b/6f) |
| G9 BOATS integration | **PARTIAL** | DONE: registry (real-time vs derived, exact endpoints), routing policy, deterministic trade→bar aggregation, feasibility. INCOMPLETE: historical backfill (6d), live adapter wiring (6b/6f). **Real-time BLOCKED (entitlement)** |
| G10 IEX fallback | **PARTIAL** | DONE: fallback policy (SIP sessions only, never overnight). INCOMPLETE: live wiring (6b/6f) |
| G11 automated feed transitions | **PARTIAL** | DONE: controller + hysteresis + fail-closed select. INCOMPLETE: live transition state machine wiring (6f) |
| G12 actual BOATS ingestion | **BLOCKED** | real-time entitlement + live auth (operator) |
| G13 concurrent multi-account MD | **PARTIAL** | DONE: independent-connection design. INCOMPLETE: two-process concurrency test suite (Stage 8) |
| G14 provenance + indicator continuity | **PARTIAL** | DONE: account-neutral provenance contract + aggregation status. INCOMPLETE: wiring onto live events (6e wiring) + warm-up continuity (6d) |
| G15 HDF5 archival integrity | **NOT EXECUTED** | DuckDB made canonical (§3); HDF5 M10.7 validation pending. NOT PASS merely because disabled |
| G16 overnight eligibility enforcement | **PASS** | S7 + factories; BOATS≠auto-enable; native RiskEngine authoritative; re-audit vs 24/5 spec (§F) refines, not blocks |
| G17 independent launchd service | **PASS (inert)** | `df8566d`; template + confirm-guarded scripts; not installed/activated (by design) |
| G18 independent emergency controls | **PARTIAL** | DONE: per-account ownership + two-process kill isolation. INCOMPLETE: dedicated per-account emergency-disable command + test |
| G19 regression + concurrency | **PARTIAL** | DONE: 1363-test regression green. INCOMPLETE: concurrency/fault-injection/soak (Stage 8) |
| G20 acceptance report | **PARTIAL** | this report + matrices; finalized at full completion |

## 5. Evidence index (committed)
`reports/m10/account02/`: M10.1_BASELINE_AUDIT, M10.2_ARCHITECTURE, account_isolation_matrix,
credential_resolution_matrix, runtime_ownership_threat_model, feed_entitlement_connection_matrix,
boats_feasibility_assessment, staged_implementation_plan, regression_baseline,
recovery_checkpoint_manifest, outstanding_decision_register, persistence_overlap_and_integration,
this report. Tests: `tests/multi_account/` (credentials, ownership, identity, leakage, trade2,
duckdb-wiring, overnight-eligibility, service), `tests/market_data/` (feed registry, session feed,
trade aggregation, provenance), `tests/test_trading_db.py`, `tests/test_account_db_identity.py`.

## 6. 24/5 protocol conformance (addendum)
- §A feed registry: exact official endpoints; BOATS (real-time, execution-grade when entitled)
  vs OVERNIGHT (derived, non-execution-grade) distinct; delayed_sip delayed/non-exec; BOATS
  bar/status channels recorded UNVERIFIED (not assumed).
- §B selection: SIP day / BOATS night / IEX SIP-session-fallback-only; OVERNIGHT alternative =
  derived overnight feed (data-only); `FeedDecision.execution_grade` separates data from execution.
- §C: historical BOATS uses `feed=boats` (free-plan delayed); `feed=overnight` never used for history.
- §G: deterministic local trade→bar aggregation where native bars unverified.
- §I: provenance contract carries optional MIC/currency/price_scale (international future-proof).

## 7. Remaining independently-executable work (next tranche)
1. **Stage 6b** — live `AlpacaMarketDataStream` feed-swap: controlled reconnect-with-new-URL,
   connection-generation ids, stale-connection invalidation, duplicate suppression (no old+new
   contamination), backward-compatible config boundary (account01 unchanged).
2. **Stage 6d** — BOATS delayed-historical backfill (`feed=boats` REST): pagination, rate-limit,
   dedup, gap detection, historical/live reconciliation, per-account warm-up isolation, indicator
   readiness; never substitute IEX for missing overnight.
3. **Stage 6f** — connect the session controller to the runtime: fail-closed 7-step transition
   state machine; protective-order monitoring + reconciliation independent of MD readiness.
4. **§8** — feed-aware subscription capacity + prioritization (pinned/positions/working-orders/
   protective-exit before candidates; no eviction of risk-monitored symbols).
5. **Stage 5 remainder** — order/fill dedup + lifecycle recovery projection, restart reconcile,
   integrity-validation command, checkpoint restore; MongoDB→DuckDB migration utility (dry-run,
   counts, schema map, identity validation, manifests, rollback docs — not executed).
6. **§D** — overnight trade-date rollover attribution on the authoritative calendar.
7. **§E** — asset metadata `overnight_tradable`/`overnight_halted` + 19:55 ET refresh; fail-closed.
8. **§F** — Stage 7 re-audit vs 24/5 (limit-only, DAY/GTC TIF, extended_hours flag, fractional
   rules, no working-order cancel at overnight→pre-market boundary) — refine eligibility checks + doc.
9. **M10.7** — HDF5 archival integrity/provenance/replay validation (off by default).
10. **Stage 8** — two-process concurrency + fault-injection + soak tests (mocked).
11. **§J** — refresh feed matrix / BOATS feasibility / eligibility / this report at completion.

## 8. Operator-gated blockers (unchanged)
- Real-time BOATS + SIP entitlements (G9/G12).
- One-time read-only `/v2/account` identity check on both credential pairs (G3) — **no
  unauthorized authenticated requests performed**.
- Service activation (G17), overnight order submission, live endpoint, push/merge, subscriptions.

## 9. Operational activation checklist (for the operator, when authorized)
1. Confirm account02 market-data entitlements (SIP daytime; real-time BOATS for overnight exec).
2. Run the one-time distinctness check: authenticated read-only `/v2/account` on both pairs →
   confirm distinct `account_number`s; set `CENGINE_EXPECTED_ACCOUNT_NUMBER2`.
3. `scripts/account02_service.sh install --confirm` then `… activate --confirm` (paper first).
4. Verify `… status`; confirm DuckDB + ownership lock created under `state/account02/`.
5. Keep overnight execution DISABLED until account-specific overnight risk limits are approved and
   `overnight_authorized_fn` is explicitly enabled (BOATS connectivity never auto-enables it).
6. Rollback: `scripts/account02_service.sh rollback --confirm`; or `git reset --hard m10-acct02-baseline`.
